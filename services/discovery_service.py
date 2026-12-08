"""Small, snapshot-based recommendation ranker."""

from collections import Counter
import gzip
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import threading
import time

import numpy as np

import database
from services.snapshot_index import (
    get_snapshot_index,
    normalize_director,
    normalize_rating,
    normalize_tokens,
)

logger = logging.getLogger(__name__)
_snapshot_cache = {"checked": 0, "path": None, "snapshot": None}
_local_snapshot = Path(__file__).resolve().parents[1] / "instance" / "recommendation_snapshot.json"
_snapshot_lock = threading.Lock()


def _validate_snapshot(snapshot):
    if (
        not isinstance(snapshot, dict)
        or not isinstance(snapshot.get("items"), list)
        or not snapshot.get("version")
        or snapshot.get("dimensions") not in (256, 384)
        or len(snapshot["items"]) > 3000
        or any(not isinstance(item, dict) for item in snapshot["items"])
    ):
        raise ValueError("Invalid recommendation snapshot")
    return snapshot


def identity(item):
    tv_value = item.get("tv_show")
    if tv_value is None:
        tv_value = item.get("is_tv", 0)
    is_tv = str(tv_value).lower() in ("1", "true")
    media = "tv" if is_tv else "movie"
    tmdb = item.get("tmdb_id")
    if tmdb:
        return f"{media}:{tmdb}"
    title = item.get("series_title") or item.get("title") or item.get("movie") or ""
    title = re.sub(r"[,\s-]+(?:season|stagione)\s*\d+.*$", "", title, flags=re.I)
    title = "".join(c for c in title.casefold() if c.isalnum())
    year = str(item.get("year") or item.get("p_year") or "")[:4]
    return f"{media}:{title}:{year}"


def match_catalog(row, by_id, aliases, media_agnostic_aliases=None):
    """Prefer TMDB IDs, with a unique title and year match for records without one.

    When `media_agnostic_aliases` is provided (for watchlist entries that lack
    `tv_show`/`is_tv`), falls back to a unique (title, year) match across media types.
    """
    tmdb_id = row.get("tmdb_id")
    if tmdb_id and (match := by_id.get(identity(row))) is not None:
        return match
    alias = identity(dict(row, tmdb_id=None))
    parts = alias.split(":")
    if len(parts) < 3 or not parts[1] or not parts[2]:
        return None
    matches = aliases.get(alias, [])
    if len(matches) == 1 and (not tmdb_id or not matches[0].get("tmdb_id")):
        return matches[0]
    if (
        media_agnostic_aliases is not None
        and not tmdb_id
        and row.get("tv_show") is None
        and row.get("is_tv") is None
    ):
        broad = media_agnostic_aliases.get(f"{parts[1]}:{parts[2]}", [])
        if len(broad) == 1:
            return broad[0]
    return None


def load_snapshot():
    with _snapshot_lock:
        return _load_snapshot_locked()


def _load_snapshot_locked():
    now = time.monotonic()
    # Retry sooner after a transient startup failure when no snapshot is loaded yet.
    ttl = 60.0 if _snapshot_cache["snapshot"] is not None else 10.0
    if _snapshot_cache["checked"] and now - _snapshot_cache["checked"] < ttl:
        return _snapshot_cache["snapshot"]
    _snapshot_cache["checked"] = now
    try:
        state = database.get_recommendation_state()
        path = state.get("active_path") if state else None
        if path and path != _snapshot_cache["path"]:
            raw = database.download_recommendation_snapshot(path)
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            snapshot = _validate_snapshot(json.loads(raw))
            _snapshot_cache.update(path=path, snapshot=snapshot)
    except Exception:
        logger.warning("Unable to load private recommendation snapshot")

    using_local = str(_snapshot_cache["path"]).startswith("local:")
    if (
        (_snapshot_cache["snapshot"] is None or using_local)
        and not (os.environ.get("RENDER") or os.environ.get("RENDER_EXTERNAL_URL"))
        and _local_snapshot.exists()
    ):
        try:
            local_version = f"local:{_local_snapshot.stat().st_mtime_ns}"
            if _snapshot_cache["path"] != local_version:
                snapshot = _validate_snapshot(json.loads(_local_snapshot.read_text(encoding="utf-8")))
                _snapshot_cache.update(path=local_version, snapshot=snapshot)
        except (ValueError, OSError):
            logger.exception("Unable to load local recommendation snapshot")
    return _snapshot_cache["snapshot"]


def _vector(item, dim):
    try:
        v = np.asarray(item.get("embedding"), dtype=np.float32)
        if v.shape != (dim,) or not np.isfinite(v).all():
            return None
        norm = float(np.linalg.norm(v))
        return v / norm if norm > 1e-8 else None
    except (ValueError, TypeError):
        return None


def _is_rewatch(row):
    val = row.get("rewatch")
    if isinstance(val, bool):
        return val
    return str(val or "").strip().lower() in ("1", "true", "yes")


def _build_multi_interest_centroids(anchors):
    """Discover coherent multi-interest taste centroids in embedding space.

    Replaces alphabetical primary-genre grouping with deterministic farthest-first
    seeded spherical K-means over weighted positive embeddings.
    """
    if not anchors:
        return []
    vecs = np.stack([a[3] for a in anchors]).astype(np.float64)
    weights = np.array(
        [(a[0] - 3.0) + (0.35 if a[2].get("_rewatch") else 0.0) for a in anchors],
        dtype=np.float64,
    )
    m = len(anchors)
    if m <= 3:
        c = vecs.T @ weights
        norm = float(np.linalg.norm(c))
        return [c / norm] if norm > 1e-8 else []

    k = min(6, max(2, round(math.sqrt(m / 2.0))))
    k = min(k, m)

    # Deterministic farthest-first seeding starting from the highest-priority anchor (index 0)
    seed_indices = [0]
    min_sim_to_seeds = vecs @ vecs[0]
    for _ in range(1, k):
        # Pick the anchor least similar to the closest already-selected seed
        candidates = min_sim_to_seeds.copy()
        for s_idx in seed_indices:
            candidates[s_idx] = 2.0
        next_seed = int(np.argmin(candidates))
        if candidates[next_seed] >= 0.9999:
            break
        seed_indices.append(next_seed)
        min_sim_to_seeds = np.maximum(min_sim_to_seeds, vecs @ vecs[next_seed])

    centroids = vecs[seed_indices].copy()
    for _ in range(5):
        sims = vecs @ centroids.T
        assignments = np.argmax(sims, axis=1)
        new_centroids = []
        for c_idx in range(len(centroids)):
            mask = assignments == c_idx
            if not np.any(mask):
                continue
            mean_vec = vecs[mask].T @ weights[mask]
            norm = float(np.linalg.norm(mean_vec))
            if norm > 1e-8:
                new_centroids.append(mean_vec / norm)
        if not new_centroids:
            break
        stacked = np.stack(new_centroids)
        if stacked.shape == centroids.shape and np.allclose(stacked, centroids, atol=1e-5):
            centroids = stacked
            break
        centroids = stacked

    return [centroids[i].astype(np.float32) for i in range(len(centroids))]


def prepare_user_profile(index, history, *, max_anchors=100, max_negatives=30):
    """Deduplicate history (including unmatched rewatches) and build multi-interest anchors."""
    by_id = index.by_id
    id_to_index = index.id_to_index
    aliases = index.aliases
    vectors = index.vectors
    valid = index.valid_mask
    dim = index.dim

    latest = {}
    rewatched_keys = set()
    for row in history or []:
        match = match_catalog(row, by_id, aliases)
        key = identity(match) if match else identity(row)
        if _is_rewatch(row):
            rewatched_keys.add(key)
        if key not in latest or str(row.get("v_date") or "") > str(
            latest[key].get("v_date") or ""
        ):
            latest[key] = row

    # Propagate rewatch flag if any watch entry for that title was a rewatch
    for key in rewatched_keys:
        if key in latest and not _is_rewatch(latest[key]):
            latest[key] = dict(latest[key], rewatch=1)

    anchors, negatives = [], []
    for key, row in latest.items():
        rating = normalize_rating(row.get("rating"))
        if rating is None:
            continue
        item_idx = id_to_index.get(key)
        if item_idx is None or dim <= 0 or not valid[item_idx]:
            continue
        vec = vectors[item_idx]
        item = by_id[key]
        v_date = str(row.get("v_date") or "")
        if rating >= 4:
            item_ref = dict(item, _rewatch=True) if _is_rewatch(row) else item
            anchors.append((rating, v_date, item_ref, vec))
        elif 0 < rating <= 2.5:
            negatives.append((rating, v_date, vec, key))

    anchors.sort(
        key=lambda a: (a[0], 1 if a[2].get("_rewatch") else 0, a[1], identity(a[2])),
        reverse=True,
    )
    anchors = anchors[:max_anchors]

    negatives.sort(key=lambda n: n[1], reverse=True)
    negatives.sort(key=lambda n: n[0])
    negatives = negatives[:max_negatives]

    profiles = _build_multi_interest_centroids(anchors)
    return latest, anchors, negatives, profiles


def _franchise_key(title):
    """Extract normalized leading title prefix to suppress back-to-back sequel clustering."""
    raw = str(title or "").strip().casefold()
    if not raw:
        return ""
    base = re.split(r"[:\-–—]|(?:\s+(?:part|vol|chapter|episode)\s+)", raw, maxsplit=1)[0]
    base = re.sub(r"\s+(?:ii|iii|iv|v|vi|[2-9])$", "", base.strip())
    cleaned = "".join(c for c in base if c.isalnum())
    return cleaned if len(cleaned) >= 4 else ""


def _mmr_diversify(ranked_entries, index, *, top_k=200):
    """Re-rank candidates with windowed Maximal Marginal Relevance (MMR) & director cap.

    Precomputes a bounded (M, M) float32 similarity matrix over the candidate window so
    diversification runs in ~3-5 ms instead of thousands of Python dot products.
    """
    n_total = len(ranked_entries)
    if n_total <= 1:
        return list(ranked_entries)

    # Only the top (top_k + 60) scored items can ever enter the top_k MMR window.
    active_n = min(n_total, top_k + 60)
    active = ranked_entries[:active_n]
    tail = ranked_entries[active_n:]

    id_to_index = index.id_to_index
    vectors = index.vectors
    valid = index.valid_mask
    genres_list = index.genres
    has_vectors = index.dim > 0 and bool(np.any(valid))

    cand_scores = np.array([e[0] for e in active], dtype=np.float64)
    full_top = float(cand_scores.max()) if active_n else 0.0
    full_scale = max(0.35, full_top - float(cand_scores.min())) if active_n else 1.0
    cand_norm_rel = np.clip(1.0 - (full_top - cand_scores) / full_scale, 0.0, 1.0)
    cand_dirs = [normalize_director(e[1].get("director")) for e in active]
    cand_fkeys = [_franchise_key(e[1].get("title") or e[1].get("movie")) for e in active]
    cand_cat_idx = [id_to_index.get(identity(e[1])) for e in active]

    # Single BLAS float32 pairwise similarity matrix over active_n <= 260 candidates (~0.4 ms)
    if has_vectors:
        sub_vecs = np.zeros((active_n, index.dim), dtype=np.float32)
        for pos, c_idx in enumerate(cand_cat_idx):
            if c_idx is not None and valid[c_idx]:
                sub_vecs[pos] = vectors[c_idx]
        sim_matrix = np.clip(sub_vecs @ sub_vecs.T, 0.0, 1.0)
    else:
        cand_genres = [
            genres_list[c_idx]
            if c_idx is not None
            else normalize_tokens(active[pos][1].get("genres") or active[pos][1].get("genre"))
            for pos, c_idx in enumerate(cand_cat_idx)
        ]
        all_g = sorted(set().union(*cand_genres)) if cand_genres else []
        if all_g:
            g_map = {g: j for j, g in enumerate(all_g)}
            g_mat = np.zeros((active_n, len(all_g)), dtype=np.float32)
            for pos, g_set in enumerate(cand_genres):
                for g in g_set:
                    g_mat[pos, g_map[g]] = 1.0
            inter = g_mat @ g_mat.T
            sizes = g_mat.sum(axis=1)
            union = sizes[:, None] + sizes[None, :] - inter
            sim_matrix = np.divide(inter, union, out=np.zeros_like(inter), where=union > 0)
        else:
            sim_matrix = np.zeros((active_n, active_n), dtype=np.float32)

    remaining = list(range(active_n))
    result = []
    directors = Counter()
    recent_pos = []
    recent_fkeys = []

    while remaining and len(result) < top_k:
        if not result:
            pick_idx = 0
        else:
            exploratory_slot = len(result) % 5 == 4
            lam = 0.72 if exploratory_slot else 0.88
            win_len = min(len(remaining), 60)
            window = remaining[:win_len]

            eligible_offsets = [
                off for off, pos in enumerate(window) if not cand_dirs[pos] or directors[cand_dirs[pos]] < 2
            ]
            if not eligible_offsets:
                eligible_offsets = list(range(win_len))

            elig_pos = [window[off] for off in eligible_offsets]
            norm_rel = cand_norm_rel[elig_pos]

            max_sims = sim_matrix[np.ix_(elig_pos, recent_pos)].max(axis=1)
            recent_fk_set = set(recent_fkeys)
            f_pens = np.array(
                [0.12 if (cand_fkeys[p] and cand_fkeys[p] in recent_fk_set) else 0.0 for p in elig_pos],
                dtype=np.float64,
            )
            mmr_vals = lam * norm_rel - (1.0 - lam) * max_sims - f_pens
            pick_idx = eligible_offsets[int(np.argmax(mmr_vals))]

        chosen_pos = remaining.pop(pick_idx)
        result.append(active[chosen_pos])

        d_name = cand_dirs[chosen_pos]
        if d_name:
            directors[d_name] += 1
        if len(result) % 20 == 0:
            directors.clear()

        recent_pos.append(chosen_pos)
        if len(recent_pos) > 12:
            recent_pos.pop(0)
        fk = cand_fkeys[chosen_pos]
        recent_fkeys.append(fk)
        if len(recent_fkeys) > 8:
            recent_fkeys.pop(0)

    if remaining:
        result.extend(active[p] for p in remaining)
    if tail:
        result.extend(tail)
    return result


def rank_items(snapshot, history, watchlist=(), media_type="all", genre="", strategy="semantic"):
    return _rank_items(snapshot, history, watchlist, media_type, genre, strategy)


def _rank_items(
    snapshot,
    history,
    watchlist=(),
    media_type="all",
    genre="",
    strategy="semantic",
    score_provider=None,
):
    if strategy not in ("semantic", "hybrid", "weight_space"):
        raise ValueError("Unknown recommendation strategy")

    index = get_snapshot_index(snapshot)
    items = index.items
    dim = index.dim
    by_id = index.by_id
    aliases = index.aliases

    latest, anchors, negatives, profiles = prepare_user_profile(index, history)
    watched = set(latest)
    watch_keys = {
        identity(match)
        for row in (watchlist or ())
        if (match := match_catalog(row, by_id, aliases, index.media_agnostic_aliases))
    }

    genre_counts = Counter()
    director_counts = Counter()
    for key, row in latest.items():
        rating = normalize_rating(row.get("rating"))
        if rating is not None and rating >= 4:
            row_w = 1.35 if _is_rewatch(row) else 1.0
            meta = by_id.get(key) or {}
            g_str = row.get("genre") or meta.get("genres") or meta.get("genre") or ""
            for g in normalize_tokens(g_str):
                genre_counts[g] += row_w
            director = normalize_director(row.get("director") or meta.get("director"))
            if director:
                director_counts[director] += row_w

    # Only build similarity matrices for strategies that actually consume them (skip for weight_space!)
    pos_sim_matrix = None
    neg_sim_max = None
    prof_sim_max = None
    if strategy != "weight_space" and dim > 0 and np.any(index.valid_mask):
        hub_pen = 0.35 * index.hub_excess.astype(np.float64)
        if anchors:
            anchor_mat = np.stack([a[3] for a in anchors]).astype(np.float32, copy=False)
            pos_sim_matrix = (index.vectors @ anchor_mat.T).astype(np.float64) - hub_pen[:, None]
            pos_sim_matrix = np.clip(pos_sim_matrix, 0.0, 1.0)
            pos_sim_matrix[~index.valid_mask] = 0.0
        if negatives:
            neg_mat = np.stack([n[2] for n in negatives]).astype(np.float32, copy=False)
            neg_all = (index.vectors @ neg_mat.T).astype(np.float64) - hub_pen[:, None]
            neg_sim_max = np.clip(neg_all.max(axis=1), 0.0, 1.0)
            neg_sim_max[~index.valid_mask] = 0.0
        if profiles and strategy == "hybrid":
            prof_mat = np.stack(profiles).astype(np.float32, copy=False)
            prof_all = (index.vectors @ prof_mat.T).astype(np.float64) - hub_pen[:, None]
            prof_sim_max = np.clip(prof_all.max(axis=1), 0.0, 1.0)
            prof_sim_max[~index.valid_mask] = 0.0

    neural_scores = {}
    if strategy == "weight_space":
        from services.weight_space_ranker import score_items

        if score_provider is not None:
            neural_scores = score_provider(items, latest, dim, anchors, negatives, profiles)
        else:
            neural_scores = score_items(items, latest, dim, anchors, negatives, profiles, index=index)

    genre_total = float(sum(genre_counts.values()))
    genre_filter = genre.casefold() if genre else ""
    ranked = []

    for i, item in enumerate(items):
        key = index.ids[i]
        if key in watched:
            continue
        kind = "tv" if index.is_tv[i] else "movie"
        if media_type != "all" and media_type != kind:
            continue
        g_set = index.genres[i]
        if genre_filter and genre_filter not in g_set:
            continue

        reason = "Explore this title"
        has_vec = bool(index.valid_mask[i])
        if strategy == "weight_space":
            score, reason, has_evidence = neural_scores[key]
        elif strategy == "hybrid":
            g_overlap = sum(genre_counts.get(g, 0.0) for g in g_set)
            g_denom = math.sqrt(max(1, len(g_set))) * max(1.0, genre_total)
            genre_score = min(1.0, g_overlap / g_denom) if genre_total > 0 else 0.0
            director = index.directors[i]
            director_score = min(1.0, director_counts.get(director, 0.0) / 2.0) if director else 0.0
            quality_score = float(index.quality[i])
            components = [(0.30, genre_score), (0.15, director_score), (0.10, quality_score)]
            if has_vec and prof_sim_max is not None:
                components.append((0.45, float(prof_sim_max[i])))
            score = sum(w * v for w, v in components) / sum(w for w, _ in components)
            if has_vec and neg_sim_max is not None:
                score -= 0.06 * max(0.0, (float(neg_sim_max[i]) - 0.68) / 0.32)
            if director_score:
                reason = "From a director you liked"
            elif genre_score:
                reason = "Matches your favorite genres"
            elif has_vec and prof_sim_max is not None:
                reason = "Similar to movies and shows you liked"
            has_evidence = True
        elif has_vec and pos_sim_matrix is not None:
            row_sims = pos_sim_matrix[i]
            k = min(3, len(anchors))
            top_idx = np.argsort(-row_sims, kind="stable")[:k]
            weights = [
                (anchors[idx][0] - 3.0) + (0.35 if anchors[idx][2].get("_rewatch") else 0.0)
                for idx in top_idx
            ]
            score = sum(float(row_sims[idx]) * w for idx, w in zip(top_idx, weights)) / sum(weights)
            if neg_sim_max is not None:
                score -= 0.1 * float(neg_sim_max[i])
            reason = f"Similar to {anchors[int(top_idx[0])][2].get('title', 'a favorite')}"
            has_evidence = True
        else:
            g_overlap = sum(genre_counts.get(g, 0.0) for g in g_set)
            g_denom = math.sqrt(max(1, len(g_set))) * max(1.0, genre_total)
            score = 0.3 * min(1.0, g_overlap / g_denom) if genre_total > 0 else 0.0
            reason = "Matches your favorite genres" if score else "Explore this title"
            has_evidence = False

        on_list = key in watch_keys
        ranked.append((float(score), item, reason, on_list, bool(has_evidence), float(index.quality[i])))

    favorite_directors = {normalize_director(a[2].get("director")) for a in anchors} - {""}

    def sort_key(entry):
        item = entry[1]
        director = normalize_director(item.get("director"))
        return (
            -entry[0],
            -(bool(director) and director in favorite_directors),
            -entry[5],
            str(item.get("title", "")),
        )

    ranked.sort(key=sort_key)
    semantic = [entry for entry in ranked if entry[4]]
    exploration = [entry for entry in ranked if not entry[4]]

    if semantic and not exploration:
        result = _mmr_diversify(semantic, index, top_k=200)
    elif exploration and not semantic:
        result = _mmr_diversify(exploration, index, top_k=200)
    else:
        # Interleave semantic MMR with exploration items on every 5th slot
        sem_div = _mmr_diversify(semantic, index, top_k=200)
        exp_div = _mmr_diversify(exploration, index, top_k=60)
        result = []
        s_i = e_i = 0
        while s_i < len(sem_div) or e_i < len(exp_div):
            if e_i < len(exp_div) and (len(result) % 5 == 4 or s_i >= len(sem_div)):
                result.append(exp_div[e_i])
                e_i += 1
            else:
                result.append(sem_div[s_i])
                s_i += 1

    return [
        dict(
            {k: v for k, v in item.items() if k != "embedding"},
            reason=reason,
            is_watchlist=on_list,
            model_score=round(float(score), 4),
        )
        for score, item, reason, on_list, _, _ in result
    ]


def fingerprint(history, watchlist, snapshot):
    value = json.dumps([history, watchlist, snapshot], sort_keys=True, default=str)
    return hashlib.sha256(value.encode()).hexdigest()

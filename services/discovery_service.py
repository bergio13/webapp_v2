"""Small, snapshot-based recommendation ranker."""

import gzip
import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import Counter
from pathlib import Path

import numpy as np

import database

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


def match_catalog(row, by_id, aliases):
    """Prefer TMDB IDs, with a unique title and year match for records without one."""
    tmdb_id = row.get("tmdb_id")
    if tmdb_id and (match := by_id.get(identity(row))) is not None:
        return match
    alias = identity(dict(row, tmdb_id=None))
    if not alias.rsplit(":", 1)[-1] or not alias.split(":")[1]:
        return None
    matches = aliases.get(alias, [])
    if len(matches) == 1 and (not tmdb_id or not matches[0].get("tmdb_id")):
        return matches[0]
    return None


def load_snapshot():
    with _snapshot_lock:
        return _load_snapshot_locked()


def _load_snapshot_locked():
    now = time.monotonic()
    if now - _snapshot_cache["checked"] < 60:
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
    items = snapshot.get("items", [])
    dim = int(snapshot.get("dimensions") or 0)
    by_id = {identity(item): item for item in items}
    # Match old records without TMDB IDs by title, year and media type.
    aliases = {}
    for item in items:
        alias = identity(dict(item, tmdb_id=None))
        aliases.setdefault(alias, []).append(item)
    latest = {}
    for row_number, row in enumerate(history):
        match = match_catalog(row, by_id, aliases)
        key = identity(match) if match else f"unmatched:{row_number}"
        if key not in latest or str(row.get("v_date") or "") > str(latest[key].get("v_date") or ""):
            latest[key] = row
    watched = set(latest)
    watch_keys = {
        identity(match) for row in watchlist if (match := match_catalog(row, by_id, aliases))
    }
    anchors, negatives = [], []
    for key, row in latest.items():
        item = by_id.get(key)
        vec = _vector(item, dim) if item else None
        try:
            rating = float(row.get("rating") or 0)
        except (TypeError, ValueError):
            continue
        if strategy == "weight_space" and (not np.isfinite(rating) or not 0 < rating <= 5):
            continue
        if vec is not None and rating >= 4:
            anchors.append((rating, str(row.get("v_date") or ""), item, vec))
        elif vec is not None and 0 < rating <= 2.5:
            negatives.append((rating, str(row.get("v_date") or ""), vec))
    anchors.sort(key=lambda a: (a[0], a[1]), reverse=True)
    buckets = {}
    for anchor in anchors:
        genre_name = (
            str(anchor[2].get("genres") or anchor[2].get("genre") or "")
            .split(",")[0]
            .strip()
            .casefold()
        )
        buckets.setdefault(genre_name, []).append(anchor)
    anchors = []
    while buckets and len(anchors) < 20:
        for name in list(buckets):
            anchors.append(buckets[name].pop(0))
            if not buckets[name]:
                del buckets[name]
            if len(anchors) == 20:
                break
    negatives.sort(key=lambda a: a[1], reverse=True)
    negatives.sort(key=lambda a: a[0])
    negatives = negatives[:10]

    def is_positive(row):
        try:
            return float(row.get("rating") or 0) >= 4
        except (TypeError, ValueError):
            return False

    genre_counts = Counter(
        g.strip().casefold()
        for row in latest.values()
        if is_positive(row)
        for g in str(row.get("genre") or "").split(",")
        if g.strip()
    )
    director_counts = Counter()
    for key, row in latest.items():
        if is_positive(row):
            director = str(row.get("director") or (by_id.get(key) or {}).get("director") or "")
            director = director.strip().casefold()
            if director and director != "unknown":
                director_counts[director] += 1

    # Group favorites by their primary genre to represent several interests,
    # rather than averaging every favorite into a single taste vector.
    profile_groups = {}
    for anchor in anchors:
        primary = str(anchor[2].get("genres") or anchor[2].get("genre") or "").split(",")[0]
        profile_groups.setdefault(primary.strip().casefold(), []).append(anchor)
    profiles = []
    for group in profile_groups.values():
        centroid = sum(a[3] * (a[0] - 3) for a in group)
        norm = np.linalg.norm(centroid)
        if norm > 1e-8:
            profiles.append(centroid / norm)
    valid_vectors = [(identity(item), _vector(item, dim)) for item in items] if dim else []
    valid_vectors = [(key, vec) for key, vec in valid_vectors if vec is not None]
    similarities = {}
    if valid_vectors and anchors:
        matrix = np.stack([vec for _, vec in valid_vectors])
        positive_matrix = matrix @ np.stack([a[3] for a in anchors]).T
        negative_matrix = matrix @ np.stack([n[2] for n in negatives]).T if negatives else None
        for index, (key, _) in enumerate(valid_vectors):
            similarities[key] = (
                positive_matrix[index],
                negative_matrix[index] if negatives else None,
            )
    neural_scores = {}
    if strategy == "weight_space":
        from services.weight_space_ranker import score_items

        scorer = score_provider or score_items
        neural_scores = scorer(items, latest, dim, anchors, negatives, profiles)
    ranked = []
    for item in items:
        key = identity(item)
        if key in watched:
            continue
        kind = "tv" if key.startswith("tv:") else "movie"
        if media_type != "all" and media_type != kind:
            continue
        genres = str(item.get("genres") or item.get("genre") or "")
        if genre and genre.casefold() not in {g.strip().casefold() for g in genres.split(",")}:
            continue
        reason = "Explore this title"
        if strategy == "weight_space":
            score, reason, _ = neural_scores[key]
        elif strategy == "hybrid":
            genre_score = min(
                1.0,
                sum(genre_counts.get(g.strip().casefold(), 0) for g in genres.split(","))
                / max(1, sum(genre_counts.values())),
            )
            director = str(item.get("director") or "").strip().casefold()
            director_score = min(1.0, director_counts.get(director, 0) / 2)
            try:
                votes = max(0, int(item.get("vote_count") or 0))
                rating = float(item.get("vote_average") or 0)
                quality = (votes * rating + 250 * 6.9) / (votes + 250) if rating > 0 else 6.9
                quality_score = max(0.0, min(1.0, quality / 10))
            except (ValueError, TypeError):
                quality_score = 0.69
            components = [(0.30, genre_score), (0.15, director_score), (0.10, quality_score)]
            vector = _vector(item, dim) if profiles else None
            if vector is not None:
                semantic_score = max(float(np.dot(vector, profile)) for profile in profiles)
                components.append((0.45, max(0.0, min(1.0, semantic_score))))
            score = sum(weight * value for weight, value in components) / sum(
                weight for weight, _ in components
            )
            if key in similarities and similarities[key][1] is not None:
                # Penalize only extremely close matches, and only modestly.
                score -= 0.04 * max(0.0, (float(np.max(similarities[key][1])) - 0.8) / 0.2)
            if director_score:
                reason = "From a director you liked"
            elif genre_score:
                reason = "Matches your favorite genres"
            elif vector is not None:
                reason = "Similar to movies and shows you liked"
        elif key in similarities:
            positive, negative = similarities[key]
            sims = sorted(
                ((float(positive[i]), a) for i, a in enumerate(anchors)),
                key=lambda v: v[0],
                reverse=True,
            )[:3]
            weights = [a[0] - 3 for _, a in sims]
            score = sum(sim * weight for (sim, _), weight in zip(sims, weights)) / sum(weights)
            if negative is not None:
                score -= 0.1 * max(0.0, float(np.max(negative)))
            reason = f"Similar to {sims[0][1][2].get('title', 'a favorite')}"
        else:
            score = 0.3 * min(
                1.0,
                sum(genre_counts.get(g.strip().casefold(), 0) for g in genres.split(","))
                / max(1, sum(genre_counts.values())),
            )
            reason = "Matches your favorite genres" if score else "Explore this title"
        on_list = key in watch_keys
        has_evidence = (
            neural_scores[key][2]
            if strategy == "weight_space"
            else strategy == "hybrid" or key in similarities
        )
        ranked.append((score, item, reason, on_list, has_evidence))
    favorite_directors = {str(a[2].get("director") or "").casefold() for a in anchors}

    def sort_key(entry):
        item = entry[1]
        director = str(item.get("director") or "").casefold()
        try:
            votes = int(item.get("vote_count") or 0)
            rating = float(item.get("vote_average") or 0)
            quality = (
                (votes * rating + 250 * 6.9) / (votes + 250) if votes > 0 and rating > 0 else 6.9
            )
        except (TypeError, ValueError):
            quality = 6.9
        return (
            -entry[0],
            -(bool(director) and director in favorite_directors),
            -quality,
            str(item.get("title", "")),
        )

    ranked.sort(key=sort_key)
    semantic = [entry for entry in ranked if entry[4]]
    exploration = [entry for entry in ranked if not entry[4]]
    result, directors = [], Counter()
    while semantic or exploration:
        exploratory_slot = len(result) % 5 == 4
        queue = exploration if exploration and (exploratory_slot or not semantic) else semantic
        start = min(9, len(queue) - 1) if exploratory_slot and queue is semantic else 0
        order = list(range(start, len(queue))) + list(range(start))
        index = next(
            (
                i
                for i in order
                if not queue[i][1].get("director")
                or directors[str(queue[i][1]["director"]).casefold()] < 2
            ),
            0,
        )
        entry = queue.pop(index)
        result.append(entry)
        director = str(entry[1].get("director") or "").strip().casefold()
        if director and director != "unknown":
            directors[director] += 1
        if len(result) % 20 == 0:
            directors.clear()
    return [
        dict(
            {k: v for k, v in item.items() if k != "embedding"}, reason=reason, is_watchlist=on_list
        )
        for _, item, reason, on_list, _ in result
    ]


def fingerprint(history, watchlist, snapshot):
    value = json.dumps([history, watchlist, snapshot], sort_keys=True, default=str)
    return hashlib.sha256(value.encode()).hexdigest()

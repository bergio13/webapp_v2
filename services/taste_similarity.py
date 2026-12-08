"""Multi-signal, bias-aware taste similarity engine for Kineto Compare Taste.

Combines three interpretable signals with adaptive confidence weighting:
1. Shared-Title Rating Alignment: conviction-weighted polarity proximity +
   mean-centered correlation and closeness (corrects harsh vs. generous bias).
2. Latent Aesthetic Affinity: catalog-mean-centered 384-d embedding comparison
   across global signed taste centroids and multi-interest positive clusters.
3. Taste Profile Affinity: genre watch-share cosine, shrinkage-adjusted genre
   rating-lift alignment, director overlap/affinity, and release-era profile.

Also ranks cross-library blindspot recommendations by predicted affinity.
"""

from collections import Counter, defaultdict
import math
import re

import numpy as np

from services.discovery_service import identity, match_catalog
from services.snapshot_index import (
    get_snapshot_index,
    normalize_director,
    normalize_rating,
)
from utils import format_display_title

_SEASON_SUFFIX_RE = re.compile(
    r"(?:\s*,\s*|\s*[-\u2013\u2014]\s*|\s*\(\s*|\s+)(?:season\s*|stagione\s*|s)\d+\)?\s*$",
    re.IGNORECASE,
)

_DECADE_BUCKETS = (
    ("Pre-1970", None, 1969),
    ("1970s", 1970, 1979),
    ("1980s", 1980, 1989),
    ("1990s", 1990, 1999),
    ("2000s", 2000, 2009),
    ("2010s", 2010, 2019),
    ("2020s", 2020, None),
)


def _is_truthy(val) -> bool:
    if isinstance(val, bool):
        return val
    return str(val or "").strip().lower() in ("1", "true", "yes")


def _safe_year(val):
    if val is None or val == "":
        return None
    try:
        year = int(str(val).strip()[:4])
        return year if 1880 <= year <= 2100 else None
    except (TypeError, ValueError):
        return None


def _safe_genres(g_str) -> list[str]:
    if not g_str or not isinstance(g_str, str):
        return []
    out = []
    seen = set()
    for part in re.split(r"[,;|]", g_str):
        cleaned = part.strip()
        if not cleaned or cleaned.lower() in ("unknown", "n/a", "none"):
            continue
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            out.append(cleaned)
    return out


def _strip_season_title(title: str) -> str:
    cleaned = (title or "").strip()
    if not cleaned:
        return ""
    stripped = _SEASON_SUFFIX_RE.sub("", cleaned).strip()
    return stripped or cleaned


def _norm_title(title: str, *, strip_season: bool = False) -> str:
    base = _strip_season_title(title) if strip_season else (title or "")
    return "".join(c for c in base.casefold() if c.isalnum() or c.isspace()).strip()


def _clean_rating(raw) -> float:
    norm = normalize_rating(raw)
    if norm is None:
        return 3.0
    return float(max(1.0, min(5.0, norm)))


def _date_sort_key(row) -> str:
    v = row.get("v_date")
    if v is None:
        return ""
    return str(v)[:10]


def _decade_label(year) -> str | None:
    y = _safe_year(year)
    if y is None:
        return None
    for label, low, high in _DECADE_BUCKETS:
        if (low is None or y >= low) and (high is None or y <= high):
            return label
    return None


def _normalize_library(movies, index=None) -> dict[str, dict]:
    """Deduplicate rewatches (latest v_date) and collapse multi-season TV entries."""
    # Group rows by canonical key, keeping season sub-buckets for TV shows.
    grouped = defaultdict(list)

    for row in movies or []:
        if not isinstance(row, dict):
            continue
        is_tv = _is_truthy(row.get("tv_show")) or _is_truthy(row.get("is_tv"))
        media = "tv" if is_tv else "movie"

        catalog_item = None
        catalog_idx = None
        if index is not None:
            catalog_item = match_catalog(row, index.by_id, index.aliases)
            if catalog_item is not None:
                cat_key = identity(catalog_item)
                catalog_idx = index.id_to_index.get(cat_key)

        tmdb_id = row.get("tmdb_id") or (catalog_item.get("tmdb_id") if catalog_item else None)
        year = _safe_year(row.get("p_year") or row.get("year") or (catalog_item.get("year") if catalog_item else None))
        raw_title = str(row.get("movie") or row.get("title") or "").strip()
        series_title = _strip_season_title(raw_title) if is_tv else raw_title
        norm_t = _norm_title(series_title, strip_season=is_tv)
        norm_dir = normalize_director(row.get("director") or (catalog_item.get("director") if catalog_item else ""))

        if tmdb_id:
            canon_key = f"{media}:tmdb:{tmdb_id}"
        elif catalog_item is not None:
            canon_key = f"cat:{identity(catalog_item)}"
        elif norm_t and year:
            canon_key = f"{media}:{norm_t}:{year}"
        elif norm_t and norm_dir:
            canon_key = f"{media}:{norm_t}:dir:{norm_dir}"
        else:
            canon_key = f"{media}:{norm_t}:raw:{row.get('id', '')}"

        # Track distinct season bucket for TV shows so multi-season averages work cleanly.
        season_bucket = ""
        if is_tv:
            if row.get("season") not in (None, ""):
                season_bucket = f"s:{row.get('season')}"
            else:
                m_season = _SEASON_SUFFIX_RE.search(raw_title)
                season_bucket = m_season.group(0).strip().casefold() if m_season else "base"

        grouped[canon_key].append((row, catalog_item, catalog_idx, season_bucket, series_title, norm_t, year, is_tv, tmdb_id))

    entries = {}
    for canon_key, items in grouped.items():
        # Within each season bucket (or movie), retain the latest watch date.
        by_bucket = {}
        any_rewatch = False
        for tup in items:
            row, catalog_item, catalog_idx, bucket, series_title, norm_t, year, is_tv, tmdb_id = tup
            if _is_truthy(row.get("rewatch")):
                any_rewatch = True
            prev = by_bucket.get(bucket)
            if prev is None or _date_sort_key(row) >= _date_sort_key(prev[0]):
                by_bucket[bucket] = tup

        latest_tups = sorted(by_bucket.values(), key=lambda t: _date_sort_key(t[0]))
        rep = latest_tups[-1]
        rep_row, catalog_item, catalog_idx, _, series_title, norm_t, year, is_tv, tmdb_id = rep

        ratings = [_clean_rating(t[0].get("rating")) for t in latest_tups]
        avg_rating = sum(ratings) / len(ratings)
        display_rating = int(max(1, min(5, round(avg_rating))))

        # Prefer clean series title if multiple seasons collapsed; otherwise format_display_title.
        if is_tv and len(latest_tups) > 1:
            display_title = format_display_title(series_title)
        else:
            display_title = format_display_title(rep_row.get("movie") or series_title)

        poster = rep_row.get("poster") or ""
        if not poster and catalog_item:
            poster = catalog_item.get("poster") or ""
            if not poster and str(catalog_item.get("poster_path") or "").startswith("/"):
                poster = f"https://image.tmdb.org/t/p/w500{catalog_item['poster_path']}"

        director = rep_row.get("director") or (catalog_item.get("director") if catalog_item else "") or ""
        genre_str = rep_row.get("genre") or (catalog_item.get("genres") or catalog_item.get("genre") if catalog_item else "") or ""

        entries[canon_key] = {
            "key": canon_key,
            "movie": display_title,
            "norm_title": norm_t,
            "director": director,
            "norm_director": normalize_director(director),
            "genre": genre_str,
            "genres": _safe_genres(genre_str),
            "p_year": year,
            "poster": poster,
            "tv_show": 1 if is_tv else 0,
            "tmdb_id": tmdb_id,
            "rating_float": avg_rating,
            "rating": display_rating,
            "rewatch": any_rewatch,
            "season_count": len(latest_tups) if is_tv else 1,
            "catalog_idx": catalog_idx,
            "v_date": _date_sort_key(rep_row),
        }

    return entries


def _match_libraries(u_entries: dict[str, dict], f_entries: dict[str, dict]):
    """Match entries across two users via canonical key, title+year, catalog_idx, or TMDB poster."""
    pairs = []
    u_matched = set()
    f_matched = set()

    # Pass 1: Exact canonical key match
    for uk, um in u_entries.items():
        if uk in f_entries:
            u_matched.add(uk)
            f_matched.add(uk)
            pairs.append((um, f_entries[uk]))

    # Index remaining friend entries for fast Pass 2 matching
    f_by_cat = {}
    f_by_ty = {}
    f_by_poster = {}
    f_by_td = {}
    for fk, fm in f_entries.items():
        if fk in f_matched:
            continue
        if fm["catalog_idx"] is not None:
            f_by_cat.setdefault(fm["catalog_idx"], []).append(fk)
        if fm["norm_title"] and fm["p_year"]:
            f_by_ty.setdefault((fm["tv_show"], fm["norm_title"], fm["p_year"]), []).append(fk)
        if fm["poster"] and "tmdb.org" in fm["poster"]:
            f_by_poster.setdefault(fm["poster"], []).append(fk)
        if fm["norm_title"] and fm["norm_director"]:
            f_by_td.setdefault((fm["tv_show"], fm["norm_title"], fm["norm_director"]), []).append(fk)

    def _pop_unmatched(candidates):
        for fk in candidates or ():
            if fk not in f_matched:
                return fk
        return None

    # Pass 2: Catalog index, (media, title, year), exact TMDB poster, or (media, title, director)
    for uk, um in u_entries.items():
        if uk in u_matched:
            continue
        fk = None
        if um["catalog_idx"] is not None:
            fk = _pop_unmatched(f_by_cat.get(um["catalog_idx"]))
        if fk is None and um["norm_title"] and um["p_year"]:
            fk = _pop_unmatched(f_by_ty.get((um["tv_show"], um["norm_title"], um["p_year"])))
        if fk is None and um["poster"] and "tmdb.org" in um["poster"]:
            fk = _pop_unmatched(f_by_poster.get(um["poster"]))
        if fk is None and um["norm_title"] and um["norm_director"]:
            fk = _pop_unmatched(f_by_td.get((um["tv_show"], um["norm_title"], um["norm_director"])))

        if fk is not None:
            u_matched.add(uk)
            f_matched.add(fk)
            pairs.append((um, f_entries[fk]))

    return pairs, u_matched, f_matched


def _shrinkage_baseline(entries: dict[str, dict], prior_mean: float = 3.5, prior_strength: float = 3.0) -> float:
    if not entries:
        return prior_mean
    total = sum(e["rating_float"] for e in entries.values())
    return (total + prior_strength * prior_mean) / (len(entries) + prior_strength)


def _shrinkage_std(
    entries: dict[str, dict],
    baseline: float,
    prior_std: float = 0.65,
    prior_strength: float = 3.0,
) -> float:
    if not entries:
        return prior_std
    ss = sum((e["rating_float"] - baseline) ** 2 for e in entries.values())
    return max(0.45, math.sqrt((ss + prior_strength * (prior_std ** 2)) / (len(entries) + prior_strength)))


def _sentiment_proximity(u_r: float, f_r: float) -> float:
    """Polarity-aware rating closeness on Kineto's 1..5 sentiment scale."""
    d = abs(u_r - f_r)
    if d >= 3.0:
        return 0.0
    if d == 0.0:
        return 1.0
    crosses_polarity = (u_r >= 3.5 and f_r <= 2.5) or (f_r >= 3.5 and u_r <= 2.5)
    same_polarity = (u_r >= 3.5 and f_r >= 3.5) or (u_r <= 2.5 and f_r <= 2.5)
    if d <= 1.0:
        target = 0.85 if same_polarity else 0.68
        return 1.0 - (1.0 - target) * d
    if d <= 2.0:
        start = 0.85 if same_polarity else 0.68
        end = 0.18 if crosses_polarity else 0.30
        return start - (start - end) * (d - 1.0)
    start = 0.18 if crosses_polarity else 0.30
    return start * (3.0 - d)


def _compute_shared_signal(pairs, u_baseline: float, f_baseline: float, u_std: float, f_std: float):
    """Compute variance-normalized shared-title alignment, exact agreement, and proximity."""
    n = len(pairs)
    if n == 0:
        return None, 0, 0

    weights = []
    prox_vals = []
    zclose_vals = []
    z_u_list = []
    z_f_list = []

    for um, fm in pairs:
        ur = um["rating_float"]
        fr = fm["rating_float"]
        if max(ur, fr) >= 4.75 or min(ur, fr) <= 1.25 or um["rewatch"] or fm["rewatch"]:
            w = 1.25
        elif 2.75 <= ur <= 3.25 and 2.75 <= fr <= 3.25:
            w = 0.85
        else:
            w = 1.0
        weights.append(w)
        prox_vals.append(_sentiment_proximity(ur, fr))

        zu = (ur - u_baseline) / u_std
        zf = (fr - f_baseline) / f_std
        z_u_list.append(zu)
        z_f_list.append(zf)
        zclose_vals.append(math.exp(-abs(zu - zf) / 1.4))

    w_sum = sum(weights)
    s_prox = 100.0 * sum(w * p for w, p in zip(weights, prox_vals)) / w_sum
    s_zclose = 100.0 * sum(w * c for w, c in zip(weights, zclose_vals)) / w_sum

    # Weighted Pearson correlation on standardized shared ratings when variance is meaningful.
    s_corr = None
    if n >= 3:
        mean_zu = sum(w * z for w, z in zip(weights, z_u_list)) / w_sum
        mean_zf = sum(w * z for w, z in zip(weights, z_f_list)) / w_sum
        var_u = sum(w * (z - mean_zu) ** 2 for w, z in zip(weights, z_u_list)) / w_sum
        var_f = sum(w * (z - mean_zf) ** 2 for w, z in zip(weights, z_f_list)) / w_sum
        if math.sqrt(var_u) > 0.2 and math.sqrt(var_f) > 0.2:
            cov = sum(
                w * (zu - mean_zu) * (zf - mean_zf)
                for w, zu, zf in zip(weights, z_u_list, z_f_list)
            ) / w_sum
            r_w = max(-1.0, min(1.0, cov / math.sqrt(var_u * var_f)))
            s_corr = 100.0 * (((r_w + 1.0) / 2.0) ** 1.15)

    if s_corr is not None and n >= 4:
        shared_alignment = 0.45 * s_corr + 0.35 * s_zclose + 0.20 * s_prox
    elif s_corr is not None:
        shared_alignment = 0.30 * s_corr + 0.35 * s_zclose + 0.35 * s_prox
    else:
        shared_alignment = 0.50 * s_zclose + 0.50 * s_prox

    exact_rate = round((sum(1 for um, fm in pairs if um["rating"] == fm["rating"]) / n) * 100)
    close_rate = round((sum(1 for um, fm in pairs if abs(um["rating"] - fm["rating"]) <= 1) / n) * 100)
    return max(0.0, min(100.0, shared_alignment)), exact_rate, close_rate


def _centered_unit_vector(index, item_idx: int):
    raw = index.vectors[item_idx].astype(np.float64)
    mean = index.catalog_mean
    if mean is not None and index.n >= 8:
        centered = raw - mean.astype(np.float64)
        norm = float(np.linalg.norm(centered))
        if norm > 1e-4:
            return centered / norm
    norm = float(np.linalg.norm(raw))
    return raw / norm if norm > 1e-8 else None


def _build_taste_clusters(vecs: np.ndarray, weights: np.ndarray, max_k: int = 4) -> np.ndarray:
    """Deterministic farthest-first spherical K-means over positive centered embeddings."""
    m = len(vecs)
    if m == 0:
        return np.zeros((0, 0), dtype=np.float64)
    if m <= 2:
        c = vecs.T @ weights
        norm = float(np.linalg.norm(c))
        return (c / norm)[None, :] if norm > 1e-8 else vecs[:1]

    k = min(max_k, max(1, round(math.sqrt(m / 2.0))))
    k = min(k, m)
    if k == 1:
        c = vecs.T @ weights
        norm = float(np.linalg.norm(c))
        return (c / norm)[None, :] if norm > 1e-8 else vecs[:1]

    # Seed from highest-weighted film first for deterministic clusters.
    start = int(np.argmax(weights))
    seeds = [start]
    max_sim = vecs @ vecs[start]
    for _ in range(1, k):
        candidates = max_sim.copy()
        for s_idx in seeds:
            candidates[s_idx] = 2.0
        nxt = int(np.argmin(candidates))
        if candidates[nxt] >= 0.9999:
            break
        seeds.append(nxt)
        max_sim = np.maximum(max_sim, vecs @ vecs[nxt])

    centroids = vecs[seeds].copy()
    for _ in range(5):
        sims = vecs @ centroids.T
        assign = np.argmax(sims, axis=1)
        next_centroids = []
        for c_idx in range(len(centroids)):
            mask = assign == c_idx
            if not np.any(mask):
                continue
            mean_v = vecs[mask].T @ weights[mask]
            norm = float(np.linalg.norm(mean_v))
            if norm > 1e-8:
                next_centroids.append(mean_v / norm)
        if not next_centroids:
            break
        stacked = np.stack(next_centroids)
        if stacked.shape == centroids.shape and np.allclose(stacked, centroids, atol=1e-5):
            centroids = stacked
            break
        centroids = stacked
    return centroids


def _build_user_latent_state(entries: dict[str, dict], index):
    """Build multi-interest positive clusters, negative vectors, and sentiment-anchored centroid."""
    if index is None or index.dim <= 0 or not np.any(index.valid_mask):
        return None

    matched = []
    for e in entries.values():
        idx = e["catalog_idx"]
        if idx is None or not index.valid_mask[idx]:
            continue
        vec = _centered_unit_vector(index, idx)
        if vec is not None:
            matched.append((e, vec))

    if len(matched) < 2:
        return None

    signed_sum = np.zeros(index.dim, dtype=np.float64)
    pos_vecs = []
    pos_weights = []
    neg_vecs = []
    neg_weights = []

    for e, vec in matched:
        r = e["rating_float"]
        if r >= 3.5:
            w = (r - 3.0) + (0.35 if e["rewatch"] else 0.0)
            signed_sum += w * vec
            pos_vecs.append(vec)
            pos_weights.append(w)
        elif r <= 2.5:
            w = 3.0 - r
            signed_sum -= w * vec
            neg_vecs.append(vec)
            neg_weights.append(w)

    norm = float(np.linalg.norm(signed_sum))
    if norm <= 1e-8:
        fallback = np.mean(np.stack([v for _, v in matched]), axis=0)
        f_norm = float(np.linalg.norm(fallback))
        if f_norm <= 1e-8:
            return None
        taste_vec = fallback / f_norm
    else:
        taste_vec = signed_sum / norm

    clusters = (
        _build_taste_clusters(np.stack(pos_vecs), np.asarray(pos_weights, dtype=np.float64))
        if pos_vecs
        else None
    )
    return {
        "taste_vec": taste_vec,
        "clusters": clusters,
        "neg_vecs": np.stack(neg_vecs) if neg_vecs else None,
        "neg_weights": np.asarray(neg_weights, dtype=np.float64) if neg_weights else None,
        "matched_count": len(matched),
    }


def _calibrate_latent(s: float) -> float:
    """Monotonic mapping of centered cluster similarity [-1, 1] -> [0, 100]."""
    s = max(-1.0, min(1.0, float(s)))

    def _sig(x: float) -> float:
        return 1.0 / (1.0 + math.exp(-5.0 * (x - 0.18)))

    lo, hi = _sig(-1.0), _sig(1.0)
    return max(0.0, min(100.0, ((_sig(s) - lo) / (hi - lo)) * 100.0))


def _compute_latent_signal(u_state, f_state):
    if u_state is None or f_state is None:
        return None

    u_clusters = u_state["clusters"]
    f_clusters = f_state["clusters"]
    if (
        u_clusters is not None
        and f_clusters is not None
        and len(u_clusters) > 0
        and len(f_clusters) > 0
    ):
        sim_mat = u_clusters @ f_clusters.T
        chamfer = 0.5 * (float(sim_mat.max(axis=1).mean()) + float(sim_mat.max(axis=0).mean()))

        # Cross-dislike clash penalty: penalize when one user's disliked titles sit
        # inside the other user's loved taste clusters.
        clashes = []
        for neg_state, pos_clusters in ((u_state, f_clusters), (f_state, u_clusters)):
            nv = neg_state["neg_vecs"]
            nw = neg_state["neg_weights"]
            if nv is not None and len(nv) > 0:
                hits = np.clip((nv @ pos_clusters.T).max(axis=1), 0.0, 1.0)
                avg_hit = float((hits * nw).sum() / nw.sum())
                conf = len(nv) / (len(nv) + 3.0)
                clashes.append(avg_hit * conf)
        clash = (sum(clashes) / len(clashes)) if clashes else 0.0
        raw = max(-1.0, min(1.0, chamfer - 0.65 * clash))
    else:
        raw = float(np.clip(np.dot(u_state["taste_vec"], f_state["taste_vec"]), -1.0, 1.0))

    return _calibrate_latent(raw)


def _centered_deviation_pct(counts_a: dict[str, float], counts_b: dict[str, float], baseline: dict[str, float]) -> float | None:
    tot_a = sum(counts_a.values())
    tot_b = sum(counts_b.values())
    if tot_a <= 0 or tot_b <= 0:
        return None
    keys = set(counts_a) | set(counts_b) | set(baseline)
    da = {k: (counts_a.get(k, 0.0) / tot_a) - baseline.get(k, 0.0) for k in keys}
    db = {k: (counts_b.get(k, 0.0) / tot_b) - baseline.get(k, 0.0) for k in keys}
    na = math.sqrt(sum(v * v for v in da.values()))
    nb = math.sqrt(sum(v * v for v in db.values()))
    if na <= 1e-9 or nb <= 1e-9:
        return 50.0
    cos = max(-1.0, min(1.0, sum(da[k] * db[k] for k in keys) / (na * nb)))
    return ((cos + 1.0) / 2.0) * 100.0


def _cosine_dict(a: dict[str, float], b: dict[str, float]) -> float | None:
    if not a or not b:
        return None
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    if norm_a <= 1e-12 or norm_b <= 1e-12:
        return None
    dot = sum(a[k] * b[k] for k in a.keys() & b.keys())
    return max(0.0, min(1.0, dot / (norm_a * norm_b)))


def _compute_profile_signal(
    u_entries: dict[str, dict],
    f_entries: dict[str, dict],
    u_baseline: float,
    f_baseline: float,
    u_std: float,
    f_std: float,
    index=None,
):
    """Compute baseline-centered genre/era distinctiveness, z-normalized genre lift, and director affinity."""
    # 1. Genres
    u_genre_ratings = defaultdict(list)
    f_genre_ratings = defaultdict(list)
    u_genre_display = {}
    f_genre_display = {}

    u_genre_counts = defaultdict(float)
    f_genre_counts = defaultdict(float)
    for e in u_entries.values():
        enjoy_w = max(0.15, e["rating_float"] - 2.0)
        for g in e["genres"]:
            gk = g.casefold()
            u_genre_display.setdefault(gk, g)
            u_genre_ratings[gk].append(e["rating_float"])
            u_genre_counts[gk] += enjoy_w

    for e in f_entries.values():
        enjoy_w = max(0.15, e["rating_float"] - 2.0)
        for g in e["genres"]:
            gk = g.casefold()
            f_genre_display.setdefault(gk, g)
            f_genre_ratings[gk].append(e["rating_float"])
            f_genre_counts[gk] += enjoy_w

    if index is not None and index.n >= 8 and index.catalog_genre_shares:
        genre_share_score = _centered_deviation_pct(
            u_genre_counts, f_genre_counts, index.catalog_genre_shares
        )
    else:
        genre_share_cos = _cosine_dict(u_genre_counts, f_genre_counts)
        genre_share_score = genre_share_cos * 100.0 if genre_share_cos is not None else None

    # Genre lift & comparison matrix (raw lift for display, z-normalized lift for scoring)
    shared_genres = set(u_genre_ratings.keys()) & set(f_genre_ratings.keys())
    genre_comparison = []
    lift_w_sum = 0.0
    lift_val_sum = 0.0
    u_genre_lifts = {}
    f_genre_lifts = {}

    for gk, vals in u_genre_ratings.items():
        n_g = len(vals)
        u_genre_lifts[gk] = (n_g * ((sum(vals) / n_g) - u_baseline)) / (n_g + 3.0)
    for gk, vals in f_genre_ratings.items():
        n_g = len(vals)
        f_genre_lifts[gk] = (n_g * ((sum(vals) / n_g) - f_baseline)) / (n_g + 3.0)

    for gk in shared_genres:
        u_vals = u_genre_ratings[gk]
        f_vals = f_genre_ratings[gk]
        u_g_avg = sum(u_vals) / len(u_vals)
        f_g_avg = sum(f_vals) / len(f_vals)
        u_lift = u_genre_lifts[gk]
        f_lift = f_genre_lifts[gk]
        u_zlift = u_lift / u_std
        f_zlift = f_lift / f_std
        w_g = math.sqrt(min(len(u_vals), len(f_vals)))
        lift_w_sum += w_g
        lift_val_sum += w_g * math.exp(-abs(u_zlift - f_zlift) / 0.55)

        genre_comparison.append({
            "genre": u_genre_display.get(gk) or f_genre_display.get(gk) or gk.title(),
            "u_avg": round(u_g_avg, 1),
            "f_avg": round(f_g_avg, 1),
            "u_lift": 0.0 if abs(u_lift) < 0.05 else round(u_lift, 1),
            "f_lift": 0.0 if abs(f_lift) < 0.05 else round(f_lift, 1),
            "u_count": len(u_vals),
            "f_count": len(f_vals),
            "total_count": len(u_vals) + len(f_vals),
        })

    genre_comparison.sort(key=lambda x: (-min(x["u_count"], x["f_count"]), -x["total_count"], x["genre"]))
    genre_lift_score = (100.0 * lift_val_sum / lift_w_sum) if lift_w_sum > 0 else None

    # 2. Directors (un-inflated cosine scaled by shared-director depth)
    u_dir_ratings = defaultdict(list)
    f_dir_ratings = defaultdict(list)
    u_dir_display = {}
    f_dir_display = {}
    u_dir_weights = defaultdict(float)
    f_dir_weights = defaultdict(float)

    for e in u_entries.values():
        dk = e["norm_director"]
        if not dk:
            continue
        u_dir_display.setdefault(dk, e["director"])
        u_dir_ratings[dk].append(e["rating_float"])
        u_dir_weights[dk] += max(0.15, e["rating_float"] - 2.0)

    for e in f_entries.values():
        dk = e["norm_director"]
        if not dk:
            continue
        f_dir_display.setdefault(dk, e["director"])
        f_dir_ratings[dk].append(e["rating_float"])
        f_dir_weights[dk] += max(0.15, e["rating_float"] - 2.0)

    dir_cos = _cosine_dict(u_dir_weights, f_dir_weights)
    shared_dir_keys = set(u_dir_ratings.keys()) & set(f_dir_ratings.keys())
    shared_directors = []

    for dk in shared_dir_keys:
        u_vals = u_dir_ratings[dk]
        f_vals = f_dir_ratings[dk]
        u_d_avg = sum(u_vals) / len(u_vals)
        f_d_avg = sum(f_vals) / len(f_vals)
        shared_directors.append({
            "director": u_dir_display.get(dk) or f_dir_display.get(dk) or dk.title(),
            "u_count": len(u_vals),
            "f_count": len(f_vals),
            "total_count": len(u_vals) + len(f_vals),
            "u_avg": round(u_d_avg, 1),
            "f_avg": round(f_d_avg, 1),
        })

    shared_directors.sort(
        key=lambda x: (-min(x["u_count"], x["f_count"]), -(x["u_avg"] + x["f_avg"]), -x["total_count"], x["director"])
    )

    director_score = None
    if dir_cos is not None:
        dir_conf = len(shared_dir_keys) / (len(shared_dir_keys) + 4.0)
        director_score = 100.0 * min(1.0, dir_cos * (1.0 + 1.5 * dir_conf))

    # 3. Release Eras (Decades)
    u_decades = Counter()
    f_decades = Counter()
    u_decade_weights = defaultdict(float)
    f_decade_weights = defaultdict(float)
    for e in u_entries.values():
        lbl = _decade_label(e["p_year"])
        if lbl:
            u_decades[lbl] += 1
            u_decade_weights[lbl] += max(0.15, e["rating_float"] - 2.0)
    for e in f_entries.values():
        lbl = _decade_label(e["p_year"])
        if lbl:
            f_decades[lbl] += 1
            f_decade_weights[lbl] += max(0.15, e["rating_float"] - 2.0)

    u_dec_total = sum(u_decades.values())
    f_dec_total = sum(f_decades.values())
    if index is not None and index.n >= 8 and index.catalog_decade_shares:
        era_score = _centered_deviation_pct(
            u_decade_weights, f_decade_weights, index.catalog_decade_shares
        )
    else:
        era_cos = _cosine_dict(u_decade_weights, f_decade_weights)
        era_score = era_cos * 100.0 if era_cos is not None else None

    era_comparison = []
    for label, _, _ in _DECADE_BUCKETS:
        uc = u_decades.get(label, 0)
        fc = f_decades.get(label, 0)
        if uc == 0 and fc == 0:
            continue
        era_comparison.append({
            "decade": label,
            "u_count": uc,
            "f_count": fc,
            "u_pct": round((uc / u_dec_total) * 100) if u_dec_total else 0,
            "f_pct": round((fc / f_dec_total) * 100) if f_dec_total else 0,
        })

    # Weighted blend of available profile sub-components
    parts = [
        (0.40, genre_share_score),
        (0.25, genre_lift_score),
        (0.20, director_score),
        (0.15, era_score),
    ]
    active = [(w, val) for w, val in parts if val is not None]
    if active:
        w_tot = sum(w for w, _ in active)
        profile_score = sum(w * val for w, val in active) / w_tot
    else:
        profile_score = 50.0

    return {
        "profile_score": max(0.0, min(100.0, profile_score)),
        "genre_share_score": round(genre_share_score) if genre_share_score is not None else None,
        "genre_lift_score": round(genre_lift_score) if genre_lift_score is not None else None,
        "director_score": round(director_score) if director_score is not None else None,
        "era_score": round(era_score) if era_score is not None else None,
        "genre_comparison": genre_comparison,
        "shared_directors": shared_directors,
        "era_comparison": era_comparison,
        "u_genre_lifts": u_genre_lifts,
        "f_genre_lifts": f_genre_lifts,
        "u_dir_ratings": u_dir_ratings,
        "f_dir_ratings": f_dir_ratings,
    }


def _rank_blindspots(
    source_entries: dict[str, dict],
    source_matched_keys: set[str],
    target_latent,
    target_genre_lifts: dict[str, float],
    target_dir_ratings: dict[str, list[float]],
    index,
    *,
    source_label: str,
    limit: int = 12,
) -> list[dict]:
    """Rank source's 4-5 star films unseen by target using predicted target affinity."""
    candidates = []
    for key, e in source_entries.items():
        if key in source_matched_keys or e["rating_float"] < 3.75:
            continue

        # Endorsement component [0, 1]
        endorsement = min(1.0, ((e["rating_float"] - 3.0) / 2.0) + (0.12 if e["rewatch"] else 0.0))

        # Latent component (if embedding matched & target has latent profile)
        latent_sim = None
        if target_latent is not None and index is not None and e["catalog_idx"] is not None:
            idx = e["catalog_idx"]
            if index.valid_mask[idx]:
                vec = _centered_unit_vector(index, idx)
                if vec is not None:
                    global_s = float(np.clip(np.dot(vec, target_latent["taste_vec"]), -1.0, 1.0))
                    clusters = target_latent["clusters"]
                    if clusters is not None and len(clusters) > 0:
                        cluster_s = float(np.clip((clusters @ vec).max(), -1.0, 1.0))
                        latent_sim = 0.55 * global_s + 0.45 * cluster_s
                    else:
                        latent_sim = global_s

        # Genre lift component
        matched_lifts = [
            (g, target_genre_lifts[g.casefold()])
            for g in e["genres"]
            if g.casefold() in target_genre_lifts
        ]
        avg_lift = (sum(v for _, v in matched_lifts) / len(matched_lifts)) if matched_lifts else 0.0
        genre_signal = max(0.0, min(1.0, 0.5 + avg_lift * 0.45))

        # Director affinity bonus
        dir_vals = target_dir_ratings.get(e["norm_director"], []) if e["norm_director"] else []
        dir_avg = (sum(dir_vals) / len(dir_vals)) if dir_vals else 0.0
        loves_director = len(dir_vals) > 0 and dir_avg >= 4.0
        dir_bonus = 0.14 if loves_director else (0.05 if dir_vals and dir_avg >= 3.5 else 0.0)

        if latent_sim is not None:
            latent_norm = _calibrate_latent(latent_sim) / 100.0
            score = 0.48 * latent_norm + 0.28 * endorsement + 0.24 * genre_signal + dir_bonus
        else:
            score = 0.50 * endorsement + 0.50 * genre_signal + dir_bonus

        affinity_pct = int(max(25, min(99, round(score * 100))))

        # Craft concise, truthful match reason
        if loves_director:
            reason = f"Director match · {e['director']}"
        elif latent_sim is not None and latent_sim >= 0.25:
            top_g = max(matched_lifts, key=lambda x: x[1])[0] if matched_lifts else None
            reason = f"Strong vibe match · {top_g}" if top_g else "Strong aesthetic match"
        elif matched_lifts and max(v for _, v in matched_lifts) >= 0.15:
            top_g = max(matched_lifts, key=lambda x: x[1])[0]
            reason = f"Fits your {top_g} taste"
        elif e["rating"] == 5 and e["rewatch"]:
            reason = f"Rewatched masterpiece · {source_label}"
        elif e["rating"] == 5:
            reason = f"Masterpiece pick · {source_label}"
        else:
            reason = f"Rated Great · {source_label}"

        candidates.append({
            "movie": e["movie"],
            "director": e["director"],
            "genre": e["genre"],
            "p_year": e["p_year"],
            "year": e["p_year"],
            "poster": e["poster"],
            "tv_show": e["tv_show"],
            "tmdb_id": e["tmdb_id"],
            "rating": e["rating"],
            "rewatch": e["rewatch"],
            "affinity_score": affinity_pct,
            "match_reason": reason,
            "_sort_score": score,
        })

    candidates.sort(key=lambda x: (-x["_sort_score"], -x["rating"], -(x["p_year"] or 0), x["movie"]))
    for c in candidates:
        c.pop("_sort_score", None)
    return candidates[:limit]


def default_taste_match(harsher_critic: str = "Equal") -> dict:
    return {
        "match_percent": 0,
        "shared_count": 0,
        "user_total": 0,
        "friend_total": 0,
        "overlap_min_total": 0,
        "u_avg": 0.0,
        "f_avg": 0.0,
        "u_shared_avg": 0.0,
        "f_shared_avg": 0.0,
        "critic_delta": 0.0,
        "shared_movies": [],
        "mutual_favorites": [],
        "biggest_debates": [],
        "top_mutual_favorite": None,
        "top_debate": None,
        "recommendations_for_you": [],
        "recommendations_for_friend": [],
        "genre_comparison": [],
        "shared_directors": [],
        "era_comparison": [],
        "library_overlap": 0,
        "jaccard_overlap": 0,
        "rating_similarity": 0,
        "agreement_rate": 0,
        "close_rate": 0,
        "exact_count": 0,
        "close_count": 0,
        "debate_count": 0,
        "harsher_critic": harsher_critic,
        "latent_affinity": None,
        "profile_affinity": 0,
        "signals": [],
        "confidence_tier": "early",
        "confidence_note": "Log films to compare taste",
        "cover_poster": "",
    }


def compute_taste_match(user_movies, friend_movies, *, snapshot=None) -> dict:
    """Compute comprehensive taste similarity between two watch-history lists."""
    index = None
    if snapshot and isinstance(snapshot, dict) and snapshot.get("items"):
        try:
            index = get_snapshot_index(snapshot)
        except Exception:
            index = None

    u_entries = _normalize_library(user_movies, index=index)
    f_entries = _normalize_library(friend_movies, index=index)

    user_total = len(u_entries)
    friend_total = len(f_entries)
    if user_total == 0 or friend_total == 0:
        out = default_taste_match()
        out["user_total"] = user_total
        out["friend_total"] = friend_total
        out["u_avg"] = round(sum(e["rating_float"] for e in u_entries.values()) / user_total, 2) if user_total else 0.0
        out["f_avg"] = round(sum(e["rating_float"] for e in f_entries.values()) / friend_total, 2) if friend_total else 0.0
        return out

    shared_pairs, u_matched, f_matched = _match_libraries(u_entries, f_entries)
    shared_count = len(shared_pairs)
    min_total = min(user_total, friend_total)
    total_unique = user_total + friend_total - shared_count

    u_avg = round(sum(e["rating_float"] for e in u_entries.values()) / user_total, 2)
    f_avg = round(sum(e["rating_float"] for e in f_entries.values()) / friend_total, 2)
    u_baseline = _shrinkage_baseline(u_entries)
    f_baseline = _shrinkage_baseline(f_entries)
    u_std = _shrinkage_std(u_entries, u_baseline)
    f_std = _shrinkage_std(f_entries, f_baseline)

    # Signal A: Shared-title alignment
    shared_alignment, agreement_rate, close_rate = _compute_shared_signal(
        shared_pairs, u_baseline, f_baseline, u_std, f_std
    )

    # Signal B: Latent embedding affinity
    u_latent = _build_user_latent_state(u_entries, index)
    f_latent = _build_user_latent_state(f_entries, index)
    latent_affinity = _compute_latent_signal(u_latent, f_latent)

    # Signal C: Genre / Auteur / Era profile affinity
    profile = _compute_profile_signal(
        u_entries, f_entries, u_baseline, f_baseline, u_std, f_std, index=index
    )
    profile_affinity = profile["profile_score"]

    # Adaptive confidence-weighted blending
    max_shared_w = 0.65 if latent_affinity is not None else 0.72
    w_shared = max_shared_w * (shared_count / (shared_count + 4.0)) if shared_count > 0 else 0.0
    w_rest = 1.0 - w_shared
    if latent_affinity is not None:
        w_latent = 0.60 * w_rest
        w_profile = 0.40 * w_rest
    else:
        w_latent = 0.0
        w_profile = w_rest

    raw_match = (
        (w_shared * (shared_alignment or 0.0))
        + (w_latent * (latent_affinity or 0.0))
        + (w_profile * profile_affinity)
    )

    # Gentle shrinkage toward 50 only when the smaller library is very small (< 5 titles)
    if min_total < 5:
        prior_m = float(4 - min_total) if min_total < 4 else 0.5
        final_float = (min_total * raw_match + prior_m * 50.0) / (min_total + prior_m)
    else:
        final_float = raw_match

    final_match = int(max(1, min(100, round(final_float))))

    # Overlap metrics
    library_overlap = round((shared_count / min_total) * 100) if min_total else 0
    jaccard_overlap = round((shared_count / total_unique) * 100) if total_unique else 0

    # Confidence tier & explanation
    has_embeddings = latent_affinity is not None
    if shared_count >= 12 or (shared_count >= 6 and min_total >= 20 and has_embeddings):
        confidence_tier = "high"
        confidence_note = f"High confidence · {shared_count} shared titles + full catalog"
    elif shared_count >= 4 or (min_total >= 10 and has_embeddings):
        confidence_tier = "moderate"
        confidence_note = (
            f"Moderate signal · {shared_count} shared + aesthetic profile"
            if shared_count > 0
            else "Moderate signal · inferred from full catalog & embeddings"
        )
    else:
        confidence_tier = "early"
        confidence_note = (
            f"Early read · {shared_count} shared title{'s' if shared_count != 1 else ''}"
            if shared_count > 0
            else "Early read · inferred from catalog genres & eras"
        )

    # Transparent signal breakdown for UI (largest-remainder rounding so active weights sum to 100%)
    raw_weights = [w_shared * 100.0, w_latent * 100.0, w_profile * 100.0]
    weight_ints = [int(math.floor(w)) for w in raw_weights]
    remainder = 100 - sum(weight_ints)
    for idx in sorted(range(3), key=lambda i: raw_weights[i] - weight_ints[i], reverse=True)[:remainder]:
        if raw_weights[idx] > 0:
            weight_ints[idx] += 1

    signals = [
        {
            "key": "shared",
            "label": "Shared ratings",
            "score": round(shared_alignment) if shared_alignment is not None else None,
            "weight_pct": weight_ints[0],
            "available": shared_alignment is not None,
            "detail": (
                f"{shared_count} common title{'s' if shared_count != 1 else ''} · bias-adjusted"
                if shared_count > 0
                else "No shared titles yet"
            ),
        },
        {
            "key": "latent",
            "label": "Aesthetic affinity",
            "score": round(latent_affinity) if latent_affinity is not None else None,
            "weight_pct": weight_ints[1],
            "available": latent_affinity is not None,
            "detail": (
                f"384-d taste vectors ({u_latent['matched_count']} & {f_latent['matched_count']} catalog matches)"
                if has_embeddings
                else "Needs 2+ catalog-matched titles each"
            ),
        },
        {
            "key": "profile",
            "label": "Genres, directors & eras",
            "score": round(profile_affinity),
            "weight_pct": weight_ints[2],
            "available": True,
            "detail": f"{len(profile['genre_comparison'])} shared genres · {len(profile['shared_directors'])} shared directors",
        },
    ]

    # Build shared_movies, mutual_favorites, biggest_debates
    shared_movies = []
    mutual_favorites = []
    biggest_debates = []
    exact_count = 0
    close_count = 0
    debate_count = 0

    for um, fm in shared_pairs:
        u_r = um["rating"]
        f_r = fm["rating"]
        diff = abs(u_r - f_r)
        if diff == 0:
            exact_count += 1
        elif diff == 1:
            close_count += 1
        else:
            debate_count += 1

        item = {
            "movie": fm["movie"] or um["movie"],
            "poster": fm["poster"] or um["poster"],
            "year": fm["p_year"] or um["p_year"],
            "director": fm["director"] or um["director"],
            "genre": fm["genre"] or um["genre"],
            "tv_show": fm["tv_show"] or um["tv_show"],
            "tmdb_id": fm["tmdb_id"] or um["tmdb_id"],
            "u_rating": u_r,
            "f_rating": f_r,
            "diff": diff,
        }
        shared_movies.append(item)
        if u_r >= 4 and f_r >= 4:
            mutual_favorites.append(item)
        if diff >= 2:
            biggest_debates.append(item)

    shared_movies.sort(key=lambda x: (x["diff"], -(x["u_rating"] + x["f_rating"]), x["movie"]))
    mutual_favorites.sort(key=lambda x: (-(x["u_rating"] + x["f_rating"]), x["diff"], x["movie"]))
    biggest_debates.sort(key=lambda x: (-x["diff"], -(max(x["u_rating"], x["f_rating"])), x["movie"]))

    # Cover poster: prefer top mutual favorite with valid poster, else top shared film, else friend's favorite
    cover_poster = ""
    for pool in (mutual_favorites, shared_movies):
        for m in pool:
            if m.get("poster") and "placeholder" not in m["poster"] and "placehold.co" not in m["poster"]:
                cover_poster = m["poster"]
                break
        if cover_poster:
            break

    # Critic harshness
    if shared_count > 0:
        u_shared_avg = round(sum(um["rating_float"] for um, _ in shared_pairs) / shared_count, 2)
        f_shared_avg = round(sum(fm["rating_float"] for _, fm in shared_pairs) / shared_count, 2)
        critic_delta = round(abs(u_shared_avg - f_shared_avg), 2)
        if critic_delta < 0.05:
            harsher_critic = "Equal"
            critic_delta = 0.0
        elif u_shared_avg < f_shared_avg:
            harsher_critic = "You"
        else:
            harsher_critic = "Friend"
    else:
        u_shared_avg = u_avg
        f_shared_avg = f_avg
        critic_delta = round(abs(u_avg - f_avg), 2)
        if critic_delta < 0.05:
            harsher_critic = "Equal"
            critic_delta = 0.0
        elif u_avg < f_avg:
            harsher_critic = "You"
        else:
            harsher_critic = "Friend"

    # Affinity-ranked Blindspots
    recs_for_you = _rank_blindspots(
        f_entries,
        f_matched,
        u_latent,
        profile["u_genre_lifts"],
        profile["u_dir_ratings"],
        index,
        source_label="their pick",
        limit=12,
    )
    recs_for_friend = _rank_blindspots(
        u_entries,
        u_matched,
        f_latent,
        profile["f_genre_lifts"],
        profile["f_dir_ratings"],
        index,
        source_label="your pick",
        limit=12,
    )

    if not cover_poster:
        for pool in (recs_for_you, recs_for_friend):
            for m in pool:
                if m.get("poster") and "placeholder" not in m["poster"] and "placehold.co" not in m["poster"]:
                    cover_poster = m["poster"]
                    break
            if cover_poster:
                break

    return {
        "match_percent": final_match,
        "shared_count": shared_count,
        "user_total": user_total,
        "friend_total": friend_total,
        "overlap_min_total": min_total,
        "u_avg": u_avg,
        "f_avg": f_avg,
        "u_shared_avg": u_shared_avg,
        "f_shared_avg": f_shared_avg,
        "critic_delta": critic_delta,
        "shared_movies": shared_movies,
        "mutual_favorites": mutual_favorites,
        "biggest_debates": biggest_debates,
        "top_mutual_favorite": mutual_favorites[0] if mutual_favorites else None,
        "top_debate": biggest_debates[0] if biggest_debates else None,
        "recommendations_for_you": recs_for_you,
        "recommendations_for_friend": recs_for_friend,
        "genre_comparison": profile["genre_comparison"][:8],
        "shared_directors": profile["shared_directors"][:8],
        "era_comparison": profile["era_comparison"],
        "library_overlap": int(library_overlap),
        "jaccard_overlap": int(jaccard_overlap),
        "rating_similarity": int(round(shared_alignment)) if shared_alignment is not None else 0,
        "agreement_rate": int(agreement_rate),
        "close_rate": int(close_rate),
        "exact_count": exact_count,
        "close_count": close_count,
        "debate_count": debate_count,
        "harsher_critic": harsher_critic,
        "latent_affinity": round(latent_affinity) if latent_affinity is not None else None,
        "profile_affinity": round(profile_affinity),
        "signals": signals,
        "confidence_tier": confidence_tier,
        "confidence_note": confidence_note,
        "cover_poster": cover_poster,
    }

"""A directly authored 12 -> 24 ReLU -> 1 network; no fitting or optimization."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import threading

import numpy as np

from services.snapshot_index import (
    SnapshotIndex,
    normalize_director,
    normalize_rating,
    normalize_tokens,
)

FEATURES = (
    "favorite_max",
    "favorite_top3",
    "taste_centroid",
    "dislike_max",
    "positive_genre",
    "negative_genre",
    "positive_director",
    "negative_director",
    "quality",
    "semantic_available",
    "positive_confidence",
    "negative_confidence",
)

# Units 0-11 carry individual features. Units 12-23 implement the named circuits below.
INPUT_WEIGHTS = np.array(
    [
        [1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
        [0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
        [0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0],
        [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0],
        [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1],
        [1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],  # Strong favorite match.
        [0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],  # Several similar favorites.
        [0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0],  # Coherent taste cluster.
        [0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0],  # Very close disliked title.
        [0, 0, 0, 0, 1, 0, 1, 0, 0, 0, 0, 0],  # Genre and director corroborate.
        [1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0],  # Similarity and genre corroborate.
        [1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0],  # Similarity and director corroborate.
        [-1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0],  # Dislike dominates favorite evidence.
        [0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0],  # Similarity backed by enough favorites.
        [0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1],  # Dislike backed by enough dislikes.
        [0, 0, 0, 0, 1, 0, 0, 0, 0, -1, 0, 0],  # Metadata recovery without semantics.
        [0, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0],  # Director recovery without semantics.
    ],
    dtype=np.float64,
)
HIDDEN_BIAS = np.array(
    [0] * 12 + [-0.65, -0.50, -0.60, -0.80, -0.80, -0.85, -1.0, -0.05, -1.0, -1.1, 0, 0],
    dtype=np.float64,
)
OUTPUT_WEIGHTS = np.array(
    [
        0.20,
        0.35,
        0.10,
        -0.12,
        0.12,
        -0.08,
        0.10,
        -0.07,
        0.12,
        0,
        0,
        0,
        0.20,
        0.25,
        0.12,
        -0.30,
        0.20,
        0.30,
        0.25,
        -0.20,
        0.15,
        -0.15,
        0.18,
        0.15,
    ],
    dtype=np.float64,
)
OUTPUT_BIAS = 0.0
for _array in (INPUT_WEIGHTS, HIDDEN_BIAS, OUTPUT_WEIGHTS):
    _array.setflags(write=False)

_MODEL_LOCK = threading.Lock()
_MODEL_CACHE = {"key": None, "model": None, "version": None}


def _is_rewatch(row):
    val = row.get("rewatch")
    if isinstance(val, bool):
        return val
    return str(val or "").strip().lower() in ("1", "true", "yes")


def model_version():
    """Content hash invalidates caches even when an editor forgets a version bump."""
    model = load_model()
    with _MODEL_LOCK:
        if _MODEL_CACHE["model"] is model and _MODEL_CACHE["version"] is not None:
            return _MODEL_CACHE["version"]

    digest = hashlib.sha256("features-v2:".encode() + ",".join(FEATURES).encode())
    for array in (INPUT_WEIGHTS, HIDDEN_BIAS, OUTPUT_WEIGHTS):
        digest.update(array.astype("<f8").tobytes())
    digest.update(str(OUTPUT_BIAS).encode())
    if model is not None:
        from services.weight_space_features import model_hash

        digest.update(model_hash(model).encode())
        ver = "weight-space-v3-" + digest.hexdigest()[:16]
    else:
        ver = "weight-space-v1-" + digest.hexdigest()[:16]

    with _MODEL_LOCK:
        if _MODEL_CACHE["model"] is model:
            _MODEL_CACHE["version"] = ver
    return ver


def load_model():
    path = Path(__file__).with_name("weight_space_model.json")
    if not path.exists():
        return None
    stat = path.stat()
    cache_key = (str(path), stat.st_mtime_ns, stat.st_size)
    with _MODEL_LOCK:
        if _MODEL_CACHE["key"] == cache_key and _MODEL_CACHE["model"] is not None:
            return _MODEL_CACHE["model"]
    from services.weight_space_features import validate_model

    model = validate_model(json.loads(path.read_text(encoding="utf-8")))
    with _MODEL_LOCK:
        _MODEL_CACHE.update(key=cache_key, model=model, version=None)
    return model


def forward(features):
    """Return ranking scores and signed per-unit contributions (not probabilities)."""
    values = np.asarray(features, dtype=np.float64)
    if values.ndim != 2 or values.shape[1] != len(FEATURES):
        raise ValueError("Expected a candidate matrix with twelve features")
    if not np.isfinite(values).all() or np.any((values < 0) | (values > 1)):
        raise ValueError("Network features must be finite and bounded in [0, 1]")
    contributions = np.maximum(values @ INPUT_WEIGHTS.T + HIDDEN_BIAS, 0) * OUTPUT_WEIGHTS
    return contributions.sum(axis=1) + OUTPUT_BIAS, contributions


def _genres(item):
    return normalize_tokens(item.get("genres") or item.get("genre"))


def _director(item):
    return normalize_director(item.get("director"))


def build_features(
    items,
    latest,
    dim,
    anchors,
    negatives,
    profiles,
    *,
    index=None,
    exclude_self=False,
):
    """Build shared-history features using vectorized matrix ops and optional LOO masking."""
    from services.discovery_service import identity

    if index is None:
        index = SnapshotIndex({"items": items, "dimensions": dim})

    n = index.n
    by_id = index.by_id
    id_to_index = index.id_to_index

    genre_counts = [Counter(), Counter()]
    director_counts = [Counter(), Counter()]
    counts = [0.0, 0.0]
    self_group_info = {}  # item_idx -> (group, weight, genres_set, director_str)

    for key, row in latest.items():
        rating = normalize_rating(row.get("rating"))
        if rating is None:
            continue
        group = 0 if rating >= 4 else 1 if rating <= 2.5 else None
        if group is None:
            continue
        rewatch_boost = 0.35 if (group == 0 and _is_rewatch(row)) else 0.0
        row_weight = 1.0 + rewatch_boost
        counts[group] += row_weight
        metadata = dict(by_id.get(key) or {})
        metadata.update({k: v for k, v in row.items() if v not in (None, "")})
        g_set = _genres(metadata)
        for g in g_set:
            genre_counts[group][g] += row_weight
        director = _director(metadata)
        if director:
            director_counts[group][director] += row_weight
        if exclude_self and key in id_to_index:
            self_group_info[id_to_index[key]] = (group, row_weight, g_set, director)

    features = np.zeros((n, len(FEATURES)), dtype=np.float64)
    closest = {}
    if n == 0:
        return features, closest

    vectors = index.vectors
    valid = index.valid_mask
    hub_penalty = 0.35 * index.hub_excess.astype(np.float64) if index.hub_excess.size == n else 0.0

    # Vectorized anchor, profile, and dislike similarities
    if dim > 0 and np.any(valid):
        if anchors:
            anchor_vecs = np.stack([a[3] for a in anchors]).astype(np.float32, copy=False)
            anchor_weights = np.array(
                [(a[0] - 3.0) + (0.35 if a[2].get("_rewatch") else 0.0) for a in anchors],
                dtype=np.float64,
            )
            anchor_ids = [identity(a[2]) for a in anchors]
            anchor_titles = [a[2].get("title") or a[2].get("movie") or "a favorite" for a in anchors]

            raw_sims = (vectors @ anchor_vecs.T).astype(np.float64)
            if isinstance(hub_penalty, np.ndarray):
                raw_sims -= hub_penalty[:, None]
            raw_sims = np.clip(raw_sims, 0.0, 1.0)
            raw_sims[~valid] = 0.0

            if exclude_self:
                for col, aid in enumerate(anchor_ids):
                    item_idx = id_to_index.get(aid)
                    if item_idx is not None:
                        raw_sims[item_idx, col] = -1.0

            k = min(3, raw_sims.shape[1])
            order = np.argsort(-raw_sims, axis=1, kind="stable")[:, :k]
            top_sims = np.take_along_axis(raw_sims, order, axis=1)
            top_valid = top_sims >= 0.0
            top_sims_clamped = np.where(top_valid, top_sims, 0.0)
            top_w = np.where(top_valid, anchor_weights[order], 0.0)
            w_sum = top_w.sum(axis=1)

            has_pos = valid & (w_sum > 0)
            features[:, 0] = np.where(has_pos, top_sims_clamped[:, 0], 0.0)
            features[:, 1] = np.divide(
                (top_sims_clamped * top_w).sum(axis=1),
                w_sum,
                out=np.zeros(n, dtype=np.float64),
                where=has_pos,
            )
            features[:, 9] = has_pos.astype(np.float64)
            for idx in np.flatnonzero(has_pos):
                closest[int(idx)] = anchor_titles[int(order[idx, 0])]

        if profiles:
            prof_mat = np.stack(profiles).astype(np.float32, copy=False)
            prof_sims = (vectors @ prof_mat.T).astype(np.float64)
            if isinstance(hub_penalty, np.ndarray):
                prof_sims -= hub_penalty[:, None]
            features[:, 2] = np.where(valid, np.clip(prof_sims.max(axis=1), 0.0, 1.0), 0.0)

        if negatives:
            neg_vecs = np.stack([n_row[2] for n_row in negatives]).astype(np.float32, copy=False)
            neg_sims = (vectors @ neg_vecs.T).astype(np.float64)
            if isinstance(hub_penalty, np.ndarray):
                neg_sims -= hub_penalty[:, None]
            neg_sims = np.clip(neg_sims, 0.0, 1.0)
            neg_sims[~valid] = 0.0
            if exclude_self:
                for col, n_row in enumerate(negatives):
                    if len(n_row) >= 4 and n_row[3] is not None:
                        item_idx = id_to_index.get(n_row[3])
                        if item_idx is not None:
                            neg_sims[item_idx, col] = 0.0
            features[:, 3] = neg_sims.max(axis=1)

    # Length-normalized genre overlap & director affinity (fixes multi-genre sum inflation)
    for group in (0, 1):
        g_total = float(sum(genre_counts[group].values()))
        if g_total > 0:
            # Inverted index accumulation for genre counts
            g_sum = np.zeros(n, dtype=np.float64)
            for g_name, g_cnt in genre_counts[group].items():
                idxs = index.genre_inv.get(g_name)
                if idxs is not None:
                    g_sum[idxs] += g_cnt
            g_lens = np.maximum(1.0, index.genre_plain_sums)
            # Divide by sqrt(len) to prevent 5-genre blockbusters from getting 5x inflation
            # while still rewarding strong multi-genre matches over single weak matches.
            norm_denom = np.sqrt(g_lens) * g_total
            if exclude_self and self_group_info:
                totals_arr = np.full(n, g_total, dtype=np.float64)
                for item_idx, (grp, rw, g_set, _) in self_group_info.items():
                    if grp == group and g_set:
                        overlap = len(g_set & index.genres[item_idx])
                        g_sum[item_idx] = max(0.0, g_sum[item_idx] - rw * overlap)
                        totals_arr[item_idx] = max(0.0, totals_arr[item_idx] - rw * len(g_set))
                norm_denom = np.sqrt(g_lens) * totals_arr
            np.divide(g_sum, norm_denom, out=features[:, 4 + group], where=norm_denom > 0)

        if director_counts[group]:
            d_cnt_arr = np.zeros(n, dtype=np.float64)
            for d_name, d_cnt in director_counts[group].items():
                idxs = index.director_inv.get(d_name)
                if idxs is not None:
                    d_cnt_arr[idxs] = d_cnt
            if exclude_self and self_group_info:
                for item_idx, (grp, rw, _, d_name) in self_group_info.items():
                    if grp == group and d_name and d_name == index.directors[item_idx]:
                        d_cnt_arr[item_idx] = max(0.0, d_cnt_arr[item_idx] - rw)
            features[:, 6 + group] = d_cnt_arr / (d_cnt_arr + 2.0)

    features[:, 8] = index.quality

    # Confidence scores (with LOO decrement for watched items when exclude_self=True)
    for group in (0, 1):
        c_arr = np.full(n, counts[group], dtype=np.float64)
        if exclude_self and self_group_info:
            for item_idx, (grp, rw, _, _) in self_group_info.items():
                if grp == group:
                    c_arr[item_idx] = max(0.0, c_arr[item_idx] - rw)
        features[:, 10 + group] = c_arr / (c_arr + 3.0)

    features = np.clip(features, 0.0, 1.0)
    return features, closest


def results_from_scores(items, features, closest, scores, contributions):
    from services.discovery_service import identity

    results = {}
    for index, item in enumerate(items):
        c = contributions[index]
        reasons = [
            (
                sum(c[i] for i in (0, 1, 2, 12, 13, 14, 20)),
                f"Similar to {closest.get(index, 'movies and shows you liked')}",
            ),
            (sum(c[i] for i in (4, 17, 22)), "Matches your favorite genres"),
            (sum(c[i] for i in (6, 16, 18, 23)), "From a director you liked"),
            (c[8], "Explore this title"),
        ]
        reason = max(reasons, key=lambda pair: pair[0])[1]
        results[identity(item)] = (float(scores[index]), reason, bool(features[index, 9]))
    return results


def score_items(items, latest, dim, anchors, negatives, profiles, *, index=None):
    if index is None:
        index = SnapshotIndex({"items": items, "dimensions": dim})
    features, closest = build_features(
        items, latest, dim, anchors, negatives, profiles, index=index
    )
    model = load_model()
    if model is not None:
        from services import weight_space_features as rich

        full = rich.enrich_features(
            items, latest, dim, features, model["normalization"], index=index
        )
        scores, contributions = rich.forward(model, rich.selected_features(model, full))
        return rich.results_from_scores(items, full, closest, model, scores, contributions)
    scores, contributions = forward(features)
    return results_from_scores(items, features, closest, scores, contributions)

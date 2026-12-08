"""History-only features and explicit dense-network inference for authored rankers."""

from collections import Counter
from datetime import date
import hashlib
import json

import numpy as np

from services.snapshot_index import (
    SnapshotIndex,
    normalize_director,
    normalize_rating,
    normalize_tokens,
    numeric,
)
from services.weight_space_ranker import FEATURES as LEGACY_FEATURES

FEATURE_SCHEMA = "rich-history-v1"
EXTRA_FEATURES = (
    "all_favorite_max",
    "all_favorite_top3",
    "positive_kernel",
    "negative_kernel",
    "recent_favorite_top3",
    "recent_dislike_max",
    "positive_genre_lift",
    "negative_genre_lift",
    "positive_keywords",
    "negative_keywords",
    "era_affinity",
    "media_affinity",
    "rating_contrast",
    "positive_cast",
    "positive_crew",
    "cast_available",
    "crew_available",
    "keywords_available",
    "vector_available",
    "vote_confidence",
    "recent_genre",
    "recent_director",
    "all_dislike_max",
    "all_centroid",
    "recent_centroid",
)
FEATURES = LEGACY_FEATURES + EXTRA_FEATURES
_FEATURE_INDEX = {name: idx for idx, name in enumerate(FEATURES)}
NORMALIZATION = {
    "half_life_days": 365,
    "kernel_power": 8,
    "era_years": 15,
    "evidence_prior": 3,
    "vote_ceiling": 100000,
}


def tokens(value):
    return set(normalize_tokens(value))


def date_value(value):
    try:
        return date.fromisoformat(str(value)[:10]).toordinal()
    except (ValueError, TypeError):
        return None


def _is_rewatch(row):
    val = row.get("rewatch")
    if isinstance(val, bool):
        return val
    return str(val or "").strip().lower() in ("1", "true", "yes")


def _is_tv_row(row):
    tv_value = row.get("tv_show")
    if tv_value is None:
        tv_value = row.get("is_tv", 0)
    return str(tv_value).lower() in ("1", "true")


def enrich_features(items, latest, dim, base, config=None, *, index=None, exclude_self=False):
    """Build all 37 rich-history features using vectorized SnapshotIndex lookups.

    Includes unmatched watch-history metadata for genre/director/era/media
    affinities, and supports exact leave-one-out self-masking when `exclude_self=True`.
    """
    if index is None:
        index = SnapshotIndex({"items": items, "dimensions": dim})

    config = config or NORMALIZATION
    n = index.n
    x = np.zeros((n, len(FEATURES)), dtype=np.float64)
    if n == 0:
        return x
    x[:, : len(LEGACY_FEATURES)] = base

    id_to_index = index.id_to_index
    vectors = index.vectors
    valid = index.valid_mask
    hub_penalty = 0.35 * index.hub_excess.astype(np.float64) if index.hub_excess.size == n else 0.0

    cutoff = max((date_value(row.get("v_date")) or 0 for row in latest.values()), default=0)

    # Separate matched-catalog rated rows (for vectors/cast/crew/keywords) and
    # all rated rows including off-catalog history (for genre/director/era/media).
    rated_catalog = []  # (item_idx, rating, recency, rewatch_boost)
    rated_all = []  # (item_idx_or_None, rating, recency, rewatch_boost, row)
    for key, row in latest.items():
        rating = normalize_rating(row.get("rating"))
        if rating is None:
            continue
        age = max(0, cutoff - (date_value(row.get("v_date")) or cutoff))
        recent = float(2.0 ** (-age / config["half_life_days"]))
        rewatch_boost = 0.35 if (rating >= 4 and _is_rewatch(row)) else 0.0
        item_idx = id_to_index.get(key)
        rated_all.append((item_idx, rating, recent, rewatch_boost, row))
        if item_idx is not None:
            rated_catalog.append((item_idx, rating, recent, rewatch_boost))

    pos_cat = [(i, (r - 3.0) + rb, rec) for i, r, rec, rb in rated_catalog if r >= 4]
    neg_cat = [(i, 3.0 - r, rec) for i, r, rec, _ in rated_catalog if r <= 2.5]

    pos_all = [(i, (r - 3.0) + rb, rec, row) for i, r, rec, rb, row in rated_all if r >= 4]
    neg_all = [(i, 3.0 - r, rec, row) for i, r, rec, _, row in rated_all if r <= 2.5]

    def put(name, values):
        x[:, _FEATURE_INDEX[name]] = values

    # 1. Vector similarity features (positive & negative kernels, max, top3, centroids)
    positive_has_vectors = False
    for label, rows in (("positive", pos_cat), ("negative", neg_cat)):
        usable = [(i, w, rec) for i, w, rec in rows if valid[i]]
        if not usable or dim <= 0:
            continue
        u_idx = np.array([i for i, _, _ in usable], dtype=np.int32)
        weights = np.array([w for _, w, _ in usable], dtype=np.float64)
        recency = np.array([rec for _, _, rec in usable], dtype=np.float64)

        sims = (vectors @ vectors[u_idx].T).astype(np.float64)
        if isinstance(hub_penalty, np.ndarray):
            sims -= hub_penalty[:, None]
        sims = np.clip(sims, 0.0, 1.0)
        sims[~valid] = 0.0

        if exclude_self:
            for col, item_i in enumerate(u_idx):
                sims[item_i, col] = 0.0

        # Kernel average (adjusting denominator for LOO rows)
        denom_w = np.full(n, weights.sum(), dtype=np.float64)
        if exclude_self:
            for col, item_i in enumerate(u_idx):
                denom_w[item_i] = max(0.0, denom_w[item_i] - weights[col])
        kernel_num = (sims ** config["kernel_power"]) @ weights
        kernel_out = np.zeros(n, dtype=np.float64)
        np.divide(kernel_num, denom_w, out=kernel_out, where=denom_w > 0)
        put(label + "_kernel", kernel_out)

        if label == "positive":
            positive_has_vectors = True
            put("all_favorite_max", sims.max(axis=1))
            k = min(3, sims.shape[1])
            if k == 1:
                put("all_favorite_top3", sims[:, 0])
            else:
                top_k = np.partition(sims, sims.shape[1] - k, axis=1)[:, -k:]
                if exclude_self:
                    # For a watched item when only k items exist, average over remaining non-self items
                    denom_k = np.full(n, float(k), dtype=np.float64)
                    if sims.shape[1] <= k:
                        for item_i in u_idx:
                            denom_k[item_i] = max(1.0, float(k - 1))
                    put("all_favorite_top3", top_k.sum(axis=1) / denom_k)
                else:
                    put("all_favorite_top3", top_k.mean(axis=1))

            recent_cols = np.argsort(-recency, kind="stable")[: min(10, len(usable))]
            recent_sims = sims[:, recent_cols]
            rk = min(3, recent_sims.shape[1])
            if rk == 1:
                put("recent_favorite_top3", recent_sims[:, 0])
            else:
                r_top = np.partition(recent_sims, recent_sims.shape[1] - rk, axis=1)[:, -rk:]
                put("recent_favorite_top3", r_top.mean(axis=1))

            for cname, cw in (("all_centroid", weights), ("recent_centroid", weights * recency)):
                centroid = vectors[u_idx].T.astype(np.float64) @ cw
                if exclude_self:
                    # Compute global centroid, then LOO-adjusted centroid only for the watched items in u_idx
                    norm = float(np.linalg.norm(centroid))
                    vals = np.zeros(n, dtype=np.float64)
                    if norm > 1e-8:
                        vals = np.clip(vectors.astype(np.float64) @ (centroid / norm), 0.0, 1.0)
                    for col, item_i in enumerate(u_idx):
                        loo_c = centroid - vectors[item_i].astype(np.float64) * cw[col]
                        loo_norm = float(np.linalg.norm(loo_c))
                        vals[item_i] = (
                            float(np.clip(vectors[item_i].astype(np.float64) @ (loo_c / loo_norm), 0.0, 1.0))
                            if loo_norm > 1e-8
                            else 0.0
                        )
                    vals[~valid] = 0.0
                    put(cname, vals)
                else:
                    norm = float(np.linalg.norm(centroid))
                    if norm > 1e-8:
                        vals = np.clip(vectors.astype(np.float64) @ (centroid / norm), 0.0, 1.0)
                        vals[~valid] = 0.0
                        put(cname, vals)
        else:
            put("all_dislike_max", sims.max(axis=1))
            recent_cols = np.argsort(-recency, kind="stable")[: min(10, len(usable))]
            put("recent_dislike_max", sims[:, recent_cols].max(axis=1))

    # 2. Vectorized inverted-index token affinities (using full-catalog IDF & off-catalog history)
    prior = float(config["evidence_prior"])

    def _tally_catalog_tokens(token_lists, rows, recent=False):
        counts = Counter()
        total = 0.0
        self_w = {} if exclude_self else None
        for i, strength, rec in rows:
            w = strength * (rec if recent else 1.0)
            total += w
            for token in token_lists[i]:
                counts[token] += w
            if exclude_self:
                self_w[i] = self_w.get(i, 0.0) + w
        return counts, total, self_w

    def _tally_all_history_genres(rows, recent=False):
        counts = Counter()
        total = 0.0
        self_w = {} if exclude_self else None
        for item_idx, strength, rec, row in rows:
            w = strength * (rec if recent else 1.0)
            g_set = (
                index.genres[item_idx]
                if item_idx is not None and index.genres[item_idx]
                else normalize_tokens(row.get("genre") or row.get("genres"))
            )
            total += w
            for g in g_set:
                counts[g] += w
            if exclude_self and item_idx is not None:
                self_w[item_idx] = self_w.get(item_idx, 0.0) + w
        return counts, total, self_w

    def _tally_all_history_directors(rows, recent=False):
        counts = Counter()
        total = 0.0
        self_w = {} if exclude_self else None
        for item_idx, strength, rec, row in rows:
            w = strength * (rec if recent else 1.0)
            d_name = (
                index.directors[item_idx]
                if item_idx is not None and index.directors[item_idx]
                else normalize_director(row.get("director"))
            )
            total += w
            if d_name:
                counts[d_name] += w
            if exclude_self and item_idx is not None:
                self_w[item_idx] = self_w.get(item_idx, 0.0) + w
        return counts, total, self_w

    global_rates = np.maximum(index.global_genre_rates, 0.05)
    for label, all_rows, cat_rows in (
        ("positive", pos_all, pos_cat),
        ("negative", neg_all, neg_cat),
    ):
        g_counts, g_total, g_self = _tally_all_history_genres(all_rows, recent=False)
        genre_aff = index.score_token_affinity(
            index.genre_inv,
            index.genre_plain_sums,
            g_counts,
            g_total,
            prior=prior,
            self_weights=g_self,
        )
        put(label + "_genre_lift", np.clip(genre_aff / global_rates / 3.0, 0.0, 1.0))

        kw_counts, kw_total, kw_self = _tally_catalog_tokens(index.keywords, cat_rows, recent=False)
        put(
            label + "_keywords",
            index.score_token_affinity(
                index.keyword_inv,
                index.keyword_idf_sums,
                kw_counts,
                kw_total,
                idf=index.keyword_idf,
                prior=prior,
                self_weights=kw_self,
            ),
        )

    cast_counts, cast_total, cast_self = _tally_catalog_tokens(index.cast, pos_cat, recent=False)
    put(
        "positive_cast",
        index.score_token_affinity(
            index.cast_inv,
            index.cast_plain_sums,
            cast_counts,
            cast_total,
            prior=prior,
            self_weights=cast_self,
        ),
    )

    crew_counts, crew_total, crew_self = _tally_catalog_tokens(index.crew, pos_cat, recent=False)
    put(
        "positive_crew",
        index.score_token_affinity(
            index.crew_inv,
            index.crew_plain_sums,
            crew_counts,
            crew_total,
            prior=prior,
            self_weights=crew_self,
        ),
    )

    rg_counts, rg_total, rg_self = _tally_all_history_genres(pos_all, recent=True)
    put(
        "recent_genre",
        index.score_token_affinity(
            index.genre_inv,
            index.genre_plain_sums,
            rg_counts,
            rg_total,
            prior=prior,
            self_weights=rg_self,
        ),
    )

    rd_counts, rd_total, rd_self = _tally_all_history_directors(pos_all, recent=True)
    put(
        "recent_director",
        index.score_token_affinity(
            index.director_inv,
            index.director_plain_sums,
            rd_counts,
            rd_total,
            prior=prior,
            self_weights=rd_self,
        ),
    )

    # 3. Era & media format affinities (including unmatched history!)
    if pos_all:
        valid_era = []
        for item_idx, w, _, row in pos_all:
            yr = index.years[item_idx] if (item_idx is not None and index.years[item_idx] > 0) else numeric(row.get("p_year") or row.get("year"))
            if yr > 0:
                valid_era.append((item_idx, w, yr))
        if valid_era:
            era_weights = np.array([w for _, w, _ in valid_era], dtype=np.float64)
            era_years = np.array([yr for _, _, yr in valid_era], dtype=np.float64)
            distances = np.abs(index.years[:, None] - era_years[None, :])
            kern = np.exp(-distances / float(config["era_years"]))
            if exclude_self:
                denom_era = np.full(n, era_weights.sum(), dtype=np.float64)
                for col, (item_idx, w, _) in enumerate(valid_era):
                    if item_idx is not None:
                        kern[item_idx, col] = 0.0
                        denom_era[item_idx] = max(0.0, denom_era[item_idx] - w)
                era_aff = np.zeros(n, dtype=np.float64)
                np.divide(kern @ era_weights, denom_era, out=era_aff, where=denom_era > 0)
            else:
                era_aff = (kern @ era_weights) / era_weights.sum()
            put("era_affinity", era_aff * (index.years > 0))

        tv_w = 0.0
        movie_w = 0.0
        total_media_w = 0.0
        self_media = {} if exclude_self else None
        for item_idx, w, _, row in pos_all:
            row_tv = bool(index.is_tv[item_idx]) if item_idx is not None else _is_tv_row(row)
            total_media_w += w
            if row_tv:
                tv_w += w
            else:
                movie_w += w
            if exclude_self and item_idx is not None:
                self_media[item_idx] = (row_tv, w)
        media_num = np.where(index.is_tv, tv_w, movie_w)
        media_den = np.full(n, total_media_w + prior, dtype=np.float64)
        if exclude_self and self_media:
            for item_idx, (row_tv, w) in self_media.items():
                media_num[item_idx] = max(0.0, media_num[item_idx] - w)
                media_den[item_idx] = max(prior, media_den[item_idx] - w)
        put("media_affinity", media_num / media_den)

    # 4. Local kernel-weighted rating contrast field (with LOO self-masking)
    usable_rated = [(i, r) for i, r, _, _ in rated_catalog if valid[i]]
    if usable_rated and dim > 0:
        r_idx = np.array([i for i, _ in usable_rated], dtype=np.int32)
        sims = (vectors @ vectors[r_idx].T).astype(np.float64)
        if isinstance(hub_penalty, np.ndarray):
            sims -= hub_penalty[:, None]
        sims = np.clip(sims, 0.0, 1.0)
        sims[~valid] = 0.0
        if exclude_self:
            for col, item_i in enumerate(r_idx):
                sims[item_i, col] = 0.0
        mass = sims ** config["kernel_power"]
        preference = np.array([(r - 3.0) / 2.0 for _, r in usable_rated], dtype=np.float64)
        contrast = (mass @ preference) / (mass.sum(axis=1) + 1.0)
        put("rating_contrast", 0.5 + 0.5 * contrast)
    else:
        put("rating_contrast", 0.5)

    # 5. Availability flags & vote confidence
    put("cast_available", index.cast_plain_sums > 0)
    put("crew_available", index.crew_plain_sums > 0)
    put("keywords_available", index.keyword_idf_sums > 0)
    put("vector_available", valid)
    if config.get("vote_ceiling", NORMALIZATION["vote_ceiling"]) == NORMALIZATION["vote_ceiling"]:
        put("vote_confidence", index.vote_confidence)
    else:
        ceil = float(config["vote_ceiling"])
        put(
            "vote_confidence",
            [
                min(
                    1.0,
                    float(
                        np.log1p(max(0.0, numeric(item.get("vote_count")))) / np.log1p(ceil)
                    ),
                )
                for item in items
            ],
        )

    # Semantic evidence requires a usable candidate and at least one positive reference.
    if exclude_self and positive_has_vectors:
        # A single-favorite watched movie has no *other* positive reference under LOO.
        x[:, 9] = valid & ((x[:, _FEATURE_INDEX["all_favorite_max"]] > 0) | (x[:, 0] > 0))
    else:
        x[:, 9] = valid & positive_has_vectors
    return np.clip(x, 0.0, 1.0)


def model_hash(model):
    return hashlib.sha256(json.dumps(model, sort_keys=True, allow_nan=False).encode()).hexdigest()


def validate_model(model):
    if model.get("feature_schema") != FEATURE_SCHEMA:
        raise ValueError("Unknown feature schema")
    names = model["features"]
    if not names or len(set(names)) != len(names) or not set(names) <= set(FEATURES):
        raise ValueError("Invalid model features")
    width = len(names)
    if not 1 <= len(model["layers"]) <= 3:
        raise ValueError("Expected one to three authored layers")
    for layer in model["layers"]:
        weights = np.asarray(layer["weights"], dtype=float)
        bias = np.asarray(layer["bias"], dtype=float)
        if weights.ndim != 2 or weights.shape[1] != width or bias.shape != (weights.shape[0],):
            raise ValueError("Invalid layer dimensions")
        if not np.isfinite(weights).all() or not np.isfinite(bias).all():
            raise ValueError("Non-finite model parameters")
        if layer["activation"] not in ("relu", "linear") or not 1 <= len(bias) <= 64:
            raise ValueError("Invalid activation or layer width")
        width = len(bias)
    if width != 1 or model["layers"][-1]["activation"] != "linear":
        raise ValueError("Expected one linear ranking output")
    if set(model["normalization"]) != set(NORMALIZATION) or any(
        not np.isfinite(v) or v <= 0 for v in model["normalization"].values()
    ):
        raise ValueError("Invalid feature normalization")
    return model


def _exact_two_layer_ig(x, w1, b1, w2):
    """Exact closed-form Integrated Gradients from zero baseline for a 1-hidden-layer ReLU MLP.

    Satisfies the Completeness axiom exactly: sum_j IG_j(x) == f(x) - f(0) with zero
    ReLU-bias inflation across every sign combination of (a^T x, b).
    """
    linear_part = x @ w1.T  # (N, H), s = a^T x
    pre = linear_part + b1[None, :]  # (N, H), z = s + b

    # Fraction alpha in [0, 1] of path t in [0, 1] where unit k is active (t*s + b > 0)
    alpha = np.zeros_like(pre)
    b_pos = b1[None, :] > 0.0
    z_pos = pre > 0.0

    # Case 2: b <= 0 and s + b > 0  => active on [-b/s, 1], length = (s + b) / s
    c2 = (~b_pos) & z_pos
    np.divide(pre, linear_part, out=alpha, where=c2 & (np.abs(linear_part) > 1e-12))

    # Case 3: b > 0 and s + b >= 0  => active on [0, 1], length = 1.0
    c3 = b_pos & (pre >= 0.0)
    alpha[c3] = 1.0

    # Case 4: b > 0 and s + b < 0   => active on [0, -b/s], length = -b / s
    c4 = b_pos & (pre < 0.0)
    np.divide(-np.broadcast_to(b1[None, :], pre.shape), linear_part, out=alpha, where=c4 & (np.abs(linear_part) > 1e-12))

    # Effective per-sample gradient along path: (alpha * w2) @ w1
    effective_grad = (alpha * w2[None, :]) @ w1
    return x * effective_grad


def forward(model, features):
    """Batched network inference with exact Integrated Gradients attributions.

    Returns `(scores, contributions)` where `contributions[i, j]` is the exact
    signed contribution of feature `j` to `scores[i] - f(0)`.
    """
    validate_model(model)
    x = np.asarray(features, dtype=np.float64)
    if x.ndim != 2 or x.shape[1] != len(model["features"]):
        raise ValueError("Feature dimensions do not match model")
    if not np.isfinite(x).all() or np.any((x < 0) | (x > 1)):
        raise ValueError("Features must be finite and bounded")

    layers = model["layers"]
    weights_list = [np.asarray(layer["weights"], dtype=np.float64) for layer in layers]
    biases_list = [np.asarray(layer["bias"], dtype=np.float64) for layer in layers]

    values = x
    for layer, w, b in zip(layers, weights_list, biases_list):
        values = values @ w.T + b
        if layer["activation"] == "relu":
            values = np.maximum(values, 0.0)
    scores = values[:, 0]

    # Exact closed-form IG for single linear layer or standard 1-hidden-layer ReLU -> linear MLP
    if len(layers) == 1:
        contributions = x * weights_list[0][0][None, :]
        return scores, contributions
    if len(layers) == 2 and layers[0]["activation"] == "relu" and layers[1]["activation"] == "linear":
        contributions = _exact_two_layer_ig(x, weights_list[0], biases_list[0], weights_list[1][0])
        return scores, contributions

    # General 3-layer fallback: 16-point midpoint Integrated Gradients along [0, 1]
    steps = 16
    avg_grad = np.zeros_like(x)
    for step in range(steps):
        t = (step + 0.5) / steps
        v = x * t
        gates = []
        for layer, w, b in zip(layers, weights_list, biases_list):
            v = v @ w.T + b
            gate = v > 0.0 if layer["activation"] == "relu" else np.ones_like(v, dtype=bool)
            gates.append(gate)
            if layer["activation"] == "relu":
                v = np.maximum(v, 0.0)
        grad = np.ones_like(v)
        for w, gate in zip(reversed(weights_list), reversed(gates)):
            grad = (grad * gate) @ w
        avg_grad += grad
    contributions = x * (avg_grad / steps)
    return scores, contributions


def selected_features(model, full):
    cols = [_FEATURE_INDEX[name] for name in model["features"]]
    return full[:, cols]


def results_from_scores(items, full, closest, model, scores, contributions):
    from services.discovery_service import identity

    groups = (
        ("Similar to {favorite}", ("favorite", "centroid", "positive_kernel", "rating_contrast")),
        ("Matches your favorite genres", ("positive_genre", "recent_genre")),
        ("From a director you liked", ("positive_director", "recent_director")),
        ("Matches themes you liked", ("positive_keywords",)),
        ("Features people from titles you liked", ("positive_cast", "positive_crew")),
        ("Matches your viewing preferences", ("era_affinity", "media_affinity")),
    )
    model_features = model["features"]
    feature_cols = [_FEATURE_INDEX[name] for name in model_features]
    active_mask = full[:, feature_cols] > 0.0
    pos_contrib = np.maximum(0.0, contributions) * active_mask

    # Precompute group column index lists once (eliminates 345,000+ FEATURES.index() calls)
    group_strengths = np.zeros((len(items), len(groups)), dtype=np.float64)
    for g_idx, (_, prefixes) in enumerate(groups):
        cols = [
            j
            for j, name in enumerate(model_features)
            if any(part in name for part in prefixes)
        ]
        if cols:
            group_strengths[:, g_idx] = pos_contrib[:, cols].sum(axis=1)

    best_group = np.argmax(group_strengths, axis=1)
    best_val = group_strengths[np.arange(len(items)), best_group] if items else np.array([])
    sem_col = full[:, 9]

    result = {}
    for i, item in enumerate(items):
        if best_val[i] > 0.0:
            template = groups[int(best_group[i])][0]
            reason = template.format(favorite=closest.get(i, "a favorite"))
        else:
            reason = "Explore this title"
        result[identity(item)] = (float(scores[i]), reason, bool(sem_col[i]))
    return result

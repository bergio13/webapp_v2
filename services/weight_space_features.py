"""History-only features and explicit dense-network inference for authored rankers."""

import hashlib
import json
import re
from collections import Counter
from datetime import date

import numpy as np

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
NORMALIZATION = {
    "half_life_days": 365,
    "kernel_power": 8,
    "era_years": 15,
    "evidence_prior": 3,
    "vote_ceiling": 100000,
}


def tokens(value):
    return {v.strip().casefold() for v in re.split(r"[,;|]", str(value or "")) if v.strip()}


def date_value(value):
    try:
        return date.fromisoformat(str(value)[:10]).toordinal()
    except (ValueError, TypeError):
        return None


def numeric(value, default=0):
    try:
        value = float(value)
        return value if np.isfinite(value) else default
    except (ValueError, TypeError, OverflowError):
        return default


def enrich_features(items, latest, dim, base, config=None):
    from services.discovery_service import _vector, identity

    config = config or NORMALIZATION
    n = len(items)
    x = np.zeros((n, len(FEATURES)), dtype=np.float64)
    x[:, : len(LEGACY_FEATURES)] = base
    by_id = {identity(item): i for i, item in enumerate(items)}
    vectors = np.zeros((n, dim), dtype=np.float64)
    for i, item in enumerate(items):
        vector = _vector(item, dim) if dim else None
        if vector is not None:
            vectors[i] = vector
    valid = np.linalg.norm(vectors, axis=1) > 0
    genres = [tokens(item.get("genres") or item.get("genre")) for item in items]
    keywords = [tokens(item.get("keywords")) for item in items]
    cast = [tokens(item.get("lead_actors")) for item in items]
    crew = [
        set().union(
            *(
                tokens(item.get(k))
                for k in ("cinematographer", "composer", "screenwriter", "studios")
            )
        )
        for item in items
    ]
    directors = [str(item.get("director") or "").strip().casefold() for item in items]
    directors = [d if d not in ("unknown", "unknown director") else "" for d in directors]
    years = np.array([numeric(item.get("year")) for item in items])
    media = [identity(item).startswith("tv:") for item in items]
    rated = []
    cutoff = max((date_value(row.get("v_date")) or 0 for row in latest.values()), default=0)
    for key, row in latest.items():
        rating = numeric(row.get("rating"))
        if key in by_id and 0 < rating <= 5:
            age = max(0, cutoff - (date_value(row.get("v_date")) or cutoff))
            recent = 2 ** (-age / config["half_life_days"])
            rated.append((by_id[key], rating, recent))
    positive = [(i, r - 3, age) for i, r, age in rated if r >= 4]
    negative = [(i, 3 - r, age) for i, r, age in rated if r <= 2.5]
    extra = {name: j + len(LEGACY_FEATURES) for j, name in enumerate(EXTRA_FEATURES)}

    def put(name, values):
        x[:, extra[name]] = values

    positive_sims = None
    for label, rows in (("positive", positive), ("negative", negative)):
        usable = [(i, w, age) for i, w, age in rows if valid[i]]
        if usable:
            sims = np.clip(vectors @ vectors[[i for i, _, _ in usable]].T, 0, 1)
            weights = np.array([w for _, w, _ in usable])
            recency = np.array([age for _, _, age in usable])
            put(label + "_kernel", sims ** config["kernel_power"] @ weights / weights.sum())
            if label == "positive":
                positive_sims = sims
                put("all_favorite_max", sims.max(axis=1))
                k = min(3, sims.shape[1])
                put("all_favorite_top3", np.sort(sims, axis=1)[:, -k:].mean(axis=1))
                recent_indices = np.argsort(-recency, kind="stable")[: min(10, len(usable))]
                recent_sims = sims[:, recent_indices]
                k = min(3, recent_sims.shape[1])
                put("recent_favorite_top3", np.sort(recent_sims, axis=1)[:, -k:].mean(axis=1))
                for name, w in (("all_centroid", weights), ("recent_centroid", weights * recency)):
                    centroid = vectors[[i for i, _, _ in usable]].T @ w
                    norm = np.linalg.norm(centroid)
                    if norm > 1e-8:
                        put(name, np.clip(vectors @ (centroid / norm), 0, 1))
            else:
                put("all_dislike_max", sims.max(axis=1))
                recent_indices = np.argsort(-recency, kind="stable")[: min(10, len(usable))]
                put("recent_dislike_max", sims[:, recent_indices].max(axis=1))

    def affinity(sets, rows, recent=False, specificity=False):
        counts = Counter()
        total = 0
        population = Counter(token for names in sets for token in names)
        for i, strength, age in rows:
            weight = strength * (age if recent else 1)
            total += weight
            for token in sets[i]:
                counts[token] += weight
        result = []
        for names in sets:
            weights = {
                token: np.log1p(n / (1 + population[token])) if specificity else 1
                for token in names
            }
            numerator = sum(weights[t] * counts[t] for t in names)
            denominator = sum(weights.values()) * (total + config["evidence_prior"])
            result.append(numerator / denominator if denominator else 0)
        return np.array(result)

    genre_population = Counter(g for names in genres for g in names)
    global_rates = np.array(
        [sum(genre_population[g] for g in names) / max(1, n * len(names)) for names in genres]
    )
    for label, rows in (("positive", positive), ("negative", negative)):
        genre_affinity = affinity(genres, rows)
        put(
            label + "_genre_lift",
            np.clip(genre_affinity / np.maximum(global_rates, 0.05) / 3, 0, 1),
        )
        put(label + "_keywords", affinity(keywords, rows, specificity=True))
    put("positive_cast", affinity(cast, positive))
    put("positive_crew", affinity(crew, positive))
    put("recent_genre", affinity(genres, positive, recent=True))
    put(
        "recent_director", affinity([{d} if d else set() for d in directors], positive, recent=True)
    )
    if positive:
        weights = np.array([w for _, w, _ in positive])
        valid_era = [(i, w) for i, w, _ in positive if years[i] > 0]
        if valid_era:
            era_weights = np.array([w for _, w in valid_era])
            distances = abs(years[:, None] - years[[i for i, _ in valid_era]][None, :])
            affinity_era = (
                np.exp(-distances / config["era_years"]) @ era_weights / era_weights.sum()
            )
            put("era_affinity", affinity_era * (years > 0))
        put(
            "media_affinity",
            [
                sum(w for i, w, _ in positive if media[i] == kind)
                / (weights.sum() + config["evidence_prior"])
                for kind in media
            ],
        )
    usable_rated = [(i, r, age) for i, r, age in rated if valid[i]]
    if usable_rated:
        sims = np.clip(vectors @ vectors[[i for i, _, _ in usable_rated]].T, 0, 1)
        mass = sims ** config["kernel_power"]
        preference = np.array([(r - 3) / 2 for _, r, _ in usable_rated])
        contrast = mass @ preference / (mass.sum(axis=1) + 1)
        put("rating_contrast", 0.5 + 0.5 * contrast)
    else:
        put("rating_contrast", 0.5)
    put("cast_available", [bool(names) for names in cast])
    put("crew_available", [bool(names) for names in crew])
    put("keywords_available", [bool(names) for names in keywords])
    put("vector_available", valid)
    put(
        "vote_confidence",
        [
            min(
                1,
                np.log1p(max(0, numeric(item.get("vote_count"))))
                / np.log1p(config["vote_ceiling"]),
            )
            for item in items
        ],
    )
    # Semantic evidence requires a usable candidate and at least one positive reference.
    x[:, 9] = valid & (positive_sims is not None)
    return np.clip(x, 0, 1)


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


def forward(model, features):
    """One batched network execution, with local input contributions for explanations."""
    validate_model(model)
    x = np.asarray(features, dtype=np.float64)
    if x.ndim != 2 or x.shape[1] != len(model["features"]):
        raise ValueError("Feature dimensions do not match model")
    if not np.isfinite(x).all() or np.any((x < 0) | (x > 1)):
        raise ValueError("Features must be finite and bounded")
    values, gates = x, []
    for layer in model["layers"]:
        values = values @ np.asarray(layer["weights"]).T + layer["bias"]
        gate = values > 0 if layer["activation"] == "relu" else np.ones_like(values, dtype=bool)
        gates.append(gate)
        if layer["activation"] == "relu":
            values = np.maximum(values, 0)
    gradient = np.ones_like(values)
    for layer, gate in zip(reversed(model["layers"]), reversed(gates)):
        gradient = (gradient * gate) @ np.asarray(layer["weights"])
    return values[:, 0], x * gradient


def selected_features(model, full):
    return full[:, [FEATURES.index(name) for name in model["features"]]]


def results_from_scores(items, full, closest, model, scores, contributions):
    from services.discovery_service import identity

    groups = {
        "Similar to {favorite}": ("favorite", "centroid", "positive_kernel", "rating_contrast"),
        "Matches your favorite genres": ("positive_genre", "recent_genre"),
        "From a director you liked": ("positive_director", "recent_director"),
        "Matches themes you liked": ("positive_keywords",),
        "Features people from titles you liked": ("positive_cast", "positive_crew"),
        "Matches your viewing preferences": ("era_affinity", "media_affinity"),
    }
    result = {}
    for i, item in enumerate(items):
        evidence = []
        for text, prefixes in groups.items():
            strength = sum(
                max(0, contributions[i, j])
                for j, name in enumerate(model["features"])
                if any(part in name for part in prefixes) and full[i, FEATURES.index(name)] > 0
            )
            if strength > 0:
                evidence.append((strength, text.format(favorite=closest.get(i, "a favorite"))))
        reason = max(evidence, default=(0, "Explore this title"))[1]
        result[identity(item)] = (float(scores[i]), reason, bool(full[i, 9]))
    return result

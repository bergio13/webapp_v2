"""A directly authored 12 -> 24 ReLU -> 1 network; no fitting or optimization."""

from collections import Counter

import numpy as np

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
    [0] * 12 + [-0.65, -0.50, -0.60, -0.80, -0.80, -0.85, -1.0, -0.05, -1.0, -1.1, 0, 0]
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
    ]
)
OUTPUT_BIAS = 0.0
for _array in (INPUT_WEIGHTS, HIDDEN_BIAS, OUTPUT_WEIGHTS):
    _array.setflags(write=False)


def model_version():
    """Content hash invalidates caches even when an editor forgets a version bump."""
    import hashlib

    digest = hashlib.sha256("features-v1:".encode() + ",".join(FEATURES).encode())
    for array in (INPUT_WEIGHTS, HIDDEN_BIAS, OUTPUT_WEIGHTS):
        digest.update(array.astype("<f8").tobytes())
    digest.update(str(OUTPUT_BIAS).encode())
    model = load_model()
    if model is not None:
        from services.weight_space_features import model_hash

        digest.update(model_hash(model).encode())
        return "weight-space-v2-" + digest.hexdigest()[:16]
    return "weight-space-v1-" + digest.hexdigest()[:16]


def load_model():
    import json
    from pathlib import Path

    path = Path(__file__).with_name("weight_space_model.json")
    if not path.exists():
        return None
    from services.weight_space_features import validate_model

    return validate_model(json.loads(path.read_text(encoding="utf-8")))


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
    return {
        value.strip().casefold()
        for value in str(item.get("genres") or item.get("genre") or "").split(",")
        if value.strip()
    }


def _director(item):
    value = str(item.get("director") or "").strip().casefold()
    return "" if value in ("unknown", "unknown director") else value


def build_features(items, latest, dim, anchors, negatives, profiles):
    """Build shared-history features; identities and history deduplication belong to the caller."""
    from services.discovery_service import _vector, identity

    by_id = {identity(item): item for item in items}
    genre_counts = [Counter(), Counter()]
    director_counts = [Counter(), Counter()]
    counts = [0, 0]
    for key, row in latest.items():
        try:
            rating = float(row.get("rating") or 0)
        except (ValueError, TypeError):
            continue
        if not np.isfinite(rating) or not 0 < rating <= 5:
            continue
        group = 0 if rating >= 4 else 1 if rating <= 2.5 else None
        if group is None:
            continue
        counts[group] += 1
        metadata = dict(by_id.get(key) or {})
        metadata.update({k: v for k, v in row.items() if v not in (None, "")})
        genre_counts[group].update(_genres(metadata))
        director = _director(metadata)
        if director:
            director_counts[group][director] += 1

    features = np.zeros((len(items), len(FEATURES)), dtype=np.float64)
    closest = {}
    # Bounded counts express confidence, rather than letting long histories inflate scores.
    confidence = [count / (count + 3) for count in counts]
    for index, item in enumerate(items):
        vector = _vector(item, dim) if dim else None
        if vector is not None:
            if anchors:
                sims = np.array([float(vector @ anchor[3]) for anchor in anchors])
                selected = np.argsort(-sims, kind="stable")[:3]
                weights = np.array([anchors[i][0] - 3 for i in selected])
                features[index, 0] = max(0, float(sims[selected[0]]))
                features[index, 1] = max(0, float(np.average(sims[selected], weights=weights)))
                closest[index] = anchors[selected[0]][2].get("title") or "a favorite"
                features[index, 9] = 1
            if profiles:
                features[index, 2] = max(0, max(float(vector @ p) for p in profiles))
            if negatives:
                features[index, 3] = max(0, max(float(vector @ n[2]) for n in negatives))
        genres, director = _genres(item), _director(item)
        for group in (0, 1):
            features[index, 4 + group] = sum(genre_counts[group][g] for g in genres) / max(
                1, sum(genre_counts[group].values())
            )
            count = director_counts[group][director] if director else 0
            features[index, 6 + group] = count / (count + 2)
        try:
            votes = float(item.get("vote_count") or 0)
            rating = float(item.get("vote_average") or 0)
            if not np.isfinite([votes, rating]).all() or votes < 0 or not 0 < rating <= 10:
                raise ValueError("Invalid catalog quality")
            share = votes / (votes + 250)
            features[index, 8] = (share * rating + (1 - share) * 6.9) / 10
        except (TypeError, ValueError, OverflowError):
            features[index, 8] = 0.69
        features[index, 10:12] = confidence
    features = np.clip(features, 0, 1)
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


def score_items(items, latest, dim, anchors, negatives, profiles):
    features, closest = build_features(items, latest, dim, anchors, negatives, profiles)
    model = load_model()
    if model is not None:
        from services import weight_space_features as rich

        full = rich.enrich_features(items, latest, dim, features, model["normalization"])
        scores, contributions = rich.forward(model, rich.selected_features(model, full))
        return rich.results_from_scores(items, full, closest, model, scores, contributions)
    scores, contributions = forward(features)
    return results_from_scores(items, features, closest, scores, contributions)

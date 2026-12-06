"""Offline movie graph and lightweight personalized random-walk ranking."""

from collections import Counter

import numpy as np

from services.discovery_service import _vector, identity, match_catalog, rank_items


def build_movie_graph(items, dimensions, neighbors=16):
    """Build bounded movie-to-movie edges without using user histories."""
    n = len(items)
    if not n:
        return []
    vectors = np.zeros((n, dimensions), dtype=np.float32)
    genres = []
    directors = []
    for index, item in enumerate(items):
        vector = _vector(item, dimensions)
        if vector is not None:
            vectors[index] = vector
        genres.append(
            {
                g.strip().casefold()
                for g in str(item.get("genres") or item.get("genre") or "").split(",")
                if g.strip()
            }
        )
        director = str(item.get("director") or "").strip().casefold()
        directors.append(director if director != "unknown" else "")
    genre_names = sorted(set().union(*genres))
    genre_matrix = np.zeros((n, len(genre_names)), dtype=np.float32)
    genre_index = {name: i for i, name in enumerate(genre_names)}
    for index, names in enumerate(genres):
        for name in names:
            genre_matrix[index, genre_index[name]] = 1
    genre_sizes = genre_matrix.sum(axis=1)
    graph = []
    for start in range(0, n, 64):
        end = min(n, start + 64)
        similarities = np.maximum(vectors[start:end] @ vectors.T, 0)
        intersections = genre_matrix[start:end] @ genre_matrix.T
        unions = genre_sizes[start:end, None] + genre_sizes[None, :] - intersections
        similarities *= 0.65
        similarities += 0.20 * np.divide(
            intersections, unions, out=np.zeros_like(intersections), where=unions > 0
        )
        for row, index in enumerate(range(start, end)):
            if directors[index]:
                similarities[row] += 0.15 * np.asarray(
                    [value == directors[index] for value in directors]
                )
            similarities[row, index] = 0
            count = min(neighbors, n - 1)
            if count <= 0:
                graph.append([])
                continue
            chosen = np.argpartition(-similarities[row], count - 1)[:count]
            chosen = sorted(
                (int(i) for i in chosen if similarities[row, i] > 0),
                key=lambda i: (-float(similarities[row, i]), i),
            )
            total = sum(float(similarities[row, i]) for i in chosen)
            graph.append(
                [[i, float(similarities[row, i]) / total] for i in chosen] if total else []
            )
    return graph


def rank_graph(snapshot, history, watchlist=(), media_type="all", genre=""):
    """Rank using personalized random walks; fall back when no graph or seeds exist."""
    base = rank_items(snapshot, history, watchlist, media_type, genre, strategy="hybrid")
    items, graph = snapshot.get("items", []), snapshot.get("graph")
    if not isinstance(graph, list) or len(graph) != len(items) or not items:
        return base
    by_id = {identity(item): item for item in items}
    positions = {identity(item): index for index, item in enumerate(items)}
    aliases = {}
    for item in items:
        aliases.setdefault(identity(dict(item, tmdb_id=None)), []).append(item)
    latest = {}
    for row in history:
        match = match_catalog(row, by_id, aliases)
        index = positions.get(identity(match)) if match else None
        if index is not None and (
            index not in latest
            or str(row.get("v_date") or "") > str(latest[index].get("v_date") or "")
        ):
            latest[index] = row
    seeds = np.zeros(len(items), dtype=np.float64)
    for index, row in latest.items():
        try:
            rating = float(row.get("rating") or 0)
        except (ValueError, TypeError):
            continue
        if rating >= 4:
            seeds[index] = rating - 3
    if not seeds.sum():
        return base
    seeds /= seeds.sum()
    sources, targets, weights = [], [], []
    for source, edges in enumerate(graph):
        if not isinstance(edges, list) or len(edges) > 64:
            return base
        for edge in edges:
            if not isinstance(edge, list) or len(edge) != 2:
                return base
            target, weight = edge
            if (
                not isinstance(target, int)
                or not 0 <= target < len(items)
                or not isinstance(weight, (int, float))
                or not np.isfinite(weight)
                or weight < 0
            ):
                return base
            sources.append(source)
            targets.append(target)
            weights.append(weight)
    if not weights:
        return base
    sources, targets, weights = np.asarray(sources), np.asarray(targets), np.asarray(weights)
    row_sums = np.bincount(sources, weights=weights, minlength=len(items))
    if np.any(row_sums > 1.0001):
        return base
    scores = seeds.copy()
    for _ in range(15):
        moved = np.bincount(targets, weights=scores[sources] * weights, minlength=len(items))
        # Missing/dangling transition mass restarts from the user's seeds.
        scores = 0.8 * moved + (1 - 0.8 * moved.sum()) * seeds
    positions = {identity(item): index for index, item in enumerate(items)}
    ranked = sorted(
        enumerate(base), key=lambda pair: (-scores[positions[identity(pair[1])]], pair[0])
    )
    result, directors = [], Counter()
    while ranked:
        index = next(
            (
                i
                for i, (_, item) in enumerate(ranked)
                if not item.get("director") or directors[str(item["director"]).casefold()] < 2
            ),
            0,
        )
        _, item = ranked.pop(index)
        if scores[positions[identity(item)]] > 0:
            item = dict(item, reason="Connected to movies and shows you liked")
        result.append(item)
        director = str(item.get("director") or "").strip().casefold()
        if director and director != "unknown":
            directors[director] += 1
        if len(result) % 20 == 0:
            directors.clear()
    return result

"""A bounded similarity graph built from the existing recommendation catalog."""

import math
from collections import Counter

import numpy as np

from services.discovery_service import _vector, identity, match_catalog
from services.recommendation_graph import build_movie_graph


def _rating(row):
    try:
        value = float(row.get("rating") or 0)
        return value if math.isfinite(value) else 0
    except (TypeError, ValueError):
        return 0


def _cluster_titles(nodes, items, dimensions):
    """Group similar catalog features; labels describe the actual member genres."""
    if not nodes:
        return []
    from sklearn.cluster import KMeans

    ordered = sorted(range(len(nodes)), key=lambda index: nodes[index]["id"])
    genres = [
        sorted({value.strip() for value in node["genres"].split(",") if value.strip()})
        for node in nodes
    ]
    genre_names = sorted({name for names in genres for name in names})
    directors = sorted(
        {node["director"].strip().casefold() for node in nodes if node["director"].strip()}
        - {"unknown", "n/a"}
    )
    genre_index = {name: index for index, name in enumerate(genre_names)}
    director_index = {name: index for index, name in enumerate(directors)}
    features = np.zeros((len(nodes), dimensions + len(genre_names) + len(directors)))
    for row, index in enumerate(ordered):
        vector = _vector(items[index], dimensions)
        if vector is not None:
            features[row, :dimensions] = vector * math.sqrt(0.65)
        for name in genres[index]:
            features[row, dimensions + genre_index[name]] = math.sqrt(0.20 / len(genres[index]))
        director = director_index.get(nodes[index]["director"].strip().casefold())
        if director is not None:
            features[row, dimensions + len(genre_names) + director] = math.sqrt(0.15)
    norms = np.linalg.norm(features, axis=1, keepdims=True)
    features /= np.maximum(norms, 1e-8)
    distinct = len(np.unique(features.round(6), axis=0))
    count = min(8, max(1, round(math.sqrt(len(nodes) / 6))), distinct)
    labels = (
        KMeans(n_clusters=count, random_state=42, n_init=5, max_iter=100).fit_predict(features)
        if count > 1
        else np.zeros(len(nodes), dtype=int)
    )
    communities = {}
    for row, label in enumerate(labels):
        communities.setdefault(int(label), []).append(row)
    frequency = Counter(name for names in genres for name in names)
    clusters = []
    for rows in sorted(communities.values(), key=lambda rows: nodes[ordered[rows[0]]]["id"]):
        members = [ordered[row] for row in rows]
        counts = Counter(name for index in members for name in genres[index])
        common = sorted(counts, key=lambda name: (-counts[name], name))
        names = common[:1]
        distinctive = [name for name in common[1:] if counts[name] >= max(2, len(members) * 0.3)]
        if distinctive:
            names.append(
                min(
                    distinctive,
                    key=lambda name: (
                        -counts[name] * math.log((len(nodes) + 1) / (frequency[name] + 0.5)),
                        name,
                    ),
                )
            )
        centroid = features[rows].mean(axis=0)
        representative = min(rows, key=lambda row: float(np.linalg.norm(features[row] - centroid)))
        cluster = {
            "id": f"cluster-{len(clusters)}",
            "label": " / ".join(names) or "Film neighborhood",
            "representative": nodes[ordered[representative]]["id"],
            "count": len(members),
        }
        for index in members:
            nodes[index]["cluster_id"] = cluster["id"]
        clusters.append(cluster)
    return clusters


def build_map(snapshot, history, recommendations, watchlist=()):
    """Keep fifty recent and fifty highly rated landmarks, plus 200 discoveries."""
    items = snapshot.get("items", [])
    by_id = {identity(item): item for item in items}
    aliases = {}
    for item in items:
        aliases.setdefault(identity(dict(item, tmdb_id=None)), []).append(item)
    latest = {}
    for row in history:
        match = match_catalog(row, by_id, aliases)
        key = identity(match) if match else identity(row)
        if key not in latest or str(row.get("v_date") or "") > str(
            latest[key][0].get("v_date") or ""
        ):
            latest[key] = (row, match)
    watched_items = [(key, row, match or row) for key, (row, match) in latest.items()]
    recent = sorted(
        watched_items, key=lambda entry: (str(entry[1].get("v_date") or ""), entry[0]), reverse=True
    )
    chosen = recent[:50]
    chosen_keys = {entry[0] for entry in chosen}
    rated = sorted(
        (entry for entry in watched_items if entry[0] not in chosen_keys),
        key=lambda entry: (_rating(entry[1]), str(entry[1].get("v_date") or ""), entry[0]),
        reverse=True,
    )
    chosen.extend(rated[:50])
    watch_keys = set()
    for row in watchlist:
        match = match_catalog(row, by_id, aliases)
        watch_keys.add(identity(match) if match else identity(row))

    graph_items, nodes = [], []

    def append(item, watched=False, row=None):
        key = identity(item)
        source = by_id.get(key, item)
        logged = row or {}
        director = item.get("director") or logged.get("director") or ""
        genres = item.get("genres") or item.get("genre") or logged.get("genre") or ""
        graph_items.append(dict(source, director=director, genres=genres))
        node = {
            "id": key,
            "title": item.get("title") or item.get("movie") or "Untitled",
            "year": item.get("year") or item.get("p_year") or "",
            "director": director,
            "genres": genres,
            "poster": item.get("poster") or logged.get("poster") or "",
            "tmdb_id": item.get("tmdb_id") or logged.get("tmdb_id"),
            "is_tv": key.startswith("tv:"),
            "is_watched": watched,
            "is_watchlist": bool(item.get("is_watchlist") or key in watch_keys),
            "has_embedding": _vector(source, snapshot.get("dimensions", 0)) is not None,
        }
        if row is not None:
            node["rating"] = _rating(row)
        if not watched and (reason := item.get("reason")):
            node["reason"] = reason
        for field in ("feedback_key", "feedback"):
            if field in item:
                node[field] = item[field]
        nodes.append(node)

    for _, row, item in chosen:
        append(item, True, row)
    seen = set(latest)
    count = 0
    for item in recommendations:
        match = match_catalog(item, by_id, aliases)
        if match:
            item = dict(match, **{k: v for k, v in item.items() if k != "tmdb_id"})
        key = identity(item)
        if key in seen:
            continue
        seen.add(key)
        append(item)
        count += 1
        if count == 200:
            break
    graph = build_movie_graph(graph_items, snapshot.get("dimensions", 0), neighbors=4)
    edges = {}
    for source, neighbors in enumerate(graph):
        for target, weight in neighbors:
            pair = tuple(sorted((source, target)))
            edges[pair] = max(edges.get(pair, 0), weight)
    clusters = _cluster_titles(nodes, graph_items, snapshot.get("dimensions", 0))
    return {
        "nodes": nodes,
        "clusters": clusters,
        "links": [
            {"source": nodes[a]["id"], "target": nodes[b]["id"], "weight": round(weight, 5)}
            for (a, b), weight in sorted(edges.items())
        ],
        "snapshot_version": snapshot.get("version", "unavailable"),
        "coverage": {
            "watched_total": len(latest),
            "watched_matched": sum(match is not None for _, match in latest.values()),
            "watched_shown": len(chosen),
            "recommendations_shown": count,
            "metadata_only": sum(not node["has_embedding"] for node in nodes),
        },
    }

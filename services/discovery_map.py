"""A bounded similarity graph built from the existing recommendation catalog."""

import math
from collections import Counter

import numpy as np

from services.discovery_service import _vector, identity, match_catalog
from services.latent_observatory import explain_map_nodes, project_embeddings
from services.recommendation_graph import build_movie_graph
from services.snapshot_index import get_snapshot_index


def _rating(row):
    try:
        value = float(row.get("rating") or 0)
        return value if math.isfinite(value) else 0
    except (TypeError, ValueError):
        return 0


def _resolve_poster(item, logged=None):
    logged = logged or {}
    for src in (item, logged):
        poster = str(src.get("poster") or "").strip()
        if poster:
            if poster.startswith("/") and not poster.startswith("/static/"):
                return f"https://image.tmdb.org/t/p/w500{poster}"
            return poster
        path = str(src.get("poster_path") or "").strip()
        if path.startswith("/"):
            return f"https://image.tmdb.org/t/p/w500{path}"
    return ""


def _link_metadata(node_a, node_b, vec_a, vec_b):
    """Describe why two films are linked without exposing raw vectors."""
    dir_a = str(node_a.get("director") or "").strip()
    dir_b = str(node_b.get("director") or "").strip()
    if (
        dir_a
        and dir_a.casefold() == dir_b.casefold()
        and dir_a.casefold() not in {"unknown", "n/a"}
    ):
        return "director", f"Shared director · {dir_a}"

    genres_a = {g.strip() for g in str(node_a.get("genres") or "").split(",") if g.strip()}
    genres_b = {g.strip() for g in str(node_b.get("genres") or "").split(",") if g.strip()}
    shared_genres = sorted(genres_a & genres_b)

    if vec_a is not None and vec_b is not None:
        cosine = max(0.0, float(np.dot(vec_a, vec_b)))
        if cosine >= 0.45 or not shared_genres:
            if shared_genres:
                return "embedding", f"Semantic match · {', '.join(shared_genres[:2])}"
            return "embedding", "Close embedding match"

    if shared_genres:
        return "genre", f"Shared genres · {', '.join(shared_genres[:2])}"
    return "embedding", "Semantic neighbor"


def _cluster_titles(nodes, items, dimensions, *, index=None):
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
    features = np.zeros((len(nodes), dimensions + len(genre_names) + len(directors)), dtype=np.float32)
    for row, pos in enumerate(ordered):
        if dimensions > 0:
            if index is not None:
                cat_i = index.id_to_index.get(nodes[pos]["id"])
                vector = index.vectors[cat_i] if (cat_i is not None and index.valid_mask[cat_i]) else None
            else:
                vector = _vector(items[pos], dimensions)
            if vector is not None:
                features[row, :dimensions] = vector * math.sqrt(0.65)
        for name in genres[pos]:
            features[row, dimensions + genre_index[name]] = math.sqrt(0.20 / len(genres[pos]))
        director = director_index.get(nodes[pos]["director"].strip().casefold())
        if director is not None:
            features[row, dimensions + len(genre_names) + director] = math.sqrt(0.15)
    norms = np.linalg.norm(features, axis=1, keepdims=True)
    features /= np.maximum(norms, np.float32(1e-8))
    distinct = len(np.unique(features.round(5), axis=0))
    count = min(8, max(1, round(math.sqrt(len(nodes) / 6))), distinct)
    # SVD-precondition high-dimensional combined matrices before KMeans (~3x faster, cleaner clusters)
    cluster_space = features
    if features.shape[1] > 24 and len(nodes) > 24:
        centered = features - features.mean(axis=0, keepdims=True)
        u, s, _ = np.linalg.svd(centered, full_matrices=False)
        k_svd = min(24, u.shape[1])
        cluster_space = u[:, :k_svd] * s[:k_svd]
    labels = (
        KMeans(n_clusters=count, random_state=42, n_init=5, max_iter=100).fit_predict(cluster_space)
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
    index = get_snapshot_index(snapshot)
    by_id = index.by_id
    aliases = index.aliases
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
    matched_watchlist = []
    # Also build unique title-only lookup for watchlist entries missing a release year
    title_only_buckets = {}
    for item in index.items:
        norm_t = "".join(
            c for c in str(item.get("title") or item.get("movie") or "").casefold() if c.isalnum()
        )
        if norm_t:
            title_only_buckets.setdefault(norm_t, []).append(item)

    for row in watchlist or ():
        match = match_catalog(row, by_id, aliases, index.media_agnostic_aliases)
        if match is None and not row.get("tmdb_id"):
            norm_t = "".join(
                c for c in str(row.get("title") or row.get("movie") or "").casefold() if c.isalnum()
            )
            cands = title_only_buckets.get(norm_t, [])
            if len(cands) == 1:
                match = cands[0]
        w_key = identity(match) if match else identity(row)
        watch_keys.add(w_key)
        matched_watchlist.append((w_key, row, match))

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
            "poster": _resolve_poster(item, logged),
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
    dimensions = snapshot.get("dimensions", 0)
    graph = build_movie_graph(graph_items, dimensions, neighbors=3)
    vectors = [
        index.vectors[cat_i]
        if (dimensions > 0 and (cat_i := index.id_to_index.get(node["id"])) is not None and index.valid_mask[cat_i])
        else None
        for node in nodes
    ]
    edges = {}
    for source, neighbors in enumerate(graph):
        for target, weight in neighbors:
            pair = tuple(sorted((source, target)))
            edges[pair] = max(edges.get(pair, 0), weight)
    clusters = _cluster_titles(nodes, graph_items, dimensions, index=index)
    projected, proj_meta = project_embeddings(nodes, graph_items, dimensions, index=index)
    explanations, model_meta = explain_map_nodes(
        graph_items, nodes, history, dimensions, snapshot=snapshot
    )
    for node in nodes:
        nid = node["id"]
        exp = explanations.get(nid, {})
        coords = projected.get(nid, {"manifold": [0.0, 0.0], "pca": [0.0, 0.0]})
        node["coords"] = {
            "manifold": coords["manifold"],
            "pca": coords["pca"],
            "preference": exp.get("preference", [-1.0, -1.0]),
        }
        node["rating_contrast"] = exp.get("rating_contrast", 0.5)
        node["model_score"] = exp.get("model_score", 0.0)
        node["familiarity_score"] = exp.get("familiarity_score", 0.0)
        node["serendipity_score"] = exp.get("serendipity_score", 0.0)
        node["nearest_anchors"] = exp.get("nearest_anchors", [])
        node["attributions"] = exp.get("attributions", [])

    # Build complete unwatched watchlist list (both in-map and off-catalog items)
    nodes_by_id = {node["id"]: node for node in nodes}
    recs_by_id = {}
    for rec in recommendations or ():
        m = match_catalog(rec, by_id, aliases)
        rk = identity(m) if m else identity(rec)
        recs_by_id.setdefault(rk, rec)

    watchlist_nodes = []
    seen_wl = set()
    for w_key, row, match in matched_watchlist:
        if w_key in latest or w_key in seen_wl:
            continue
        seen_wl.add(w_key)
        if w_key in nodes_by_id:
            node = nodes_by_id[w_key]
            watchlist_nodes.append(
                {
                    "id": node["id"],
                    "title": node["title"],
                    "year": node["year"],
                    "director": node["director"],
                    "genres": node["genres"],
                    "poster": node["poster"],
                    "tmdb_id": node["tmdb_id"],
                    "is_tv": node["is_tv"],
                    "is_watched": False,
                    "is_watchlist": True,
                    "in_map": True,
                    "model_score": node["model_score"],
                    "familiarity_score": node["familiarity_score"],
                    "serendipity_score": node["serendipity_score"],
                    "reason": node.get("reason") or "From your watchlist",
                    "nearest_anchors": node.get("nearest_anchors", []),
                }
            )
        else:
            src = match or row
            rec_meta = recs_by_id.get(w_key) or {}
            watchlist_nodes.append(
                {
                    "id": w_key,
                    "title": src.get("title") or src.get("movie") or row.get("title") or "Untitled",
                    "year": src.get("year") or src.get("p_year") or row.get("p_year") or "",
                    "director": src.get("director") or row.get("director") or "",
                    "genres": src.get("genres") or src.get("genre") or row.get("genre") or "",
                    "poster": _resolve_poster(src, row),
                    "tmdb_id": src.get("tmdb_id") or row.get("tmdb_id"),
                    "is_tv": w_key.startswith("tv:"),
                    "is_watched": False,
                    "is_watchlist": True,
                    "in_map": False,
                    "model_score": rec_meta.get("model_score", 0.0),
                    "familiarity_score": 0.0,
                    "serendipity_score": 0.0,
                    "reason": rec_meta.get("reason") or "From your watchlist",
                    "nearest_anchors": [],
                }
            )
    watchlist_nodes.sort(key=lambda n: (-float(n.get("model_score") or 0.0), str(n.get("title") or "")))

    links = []
    for (a, b), weight in sorted(edges.items()):
        kind, reason = _link_metadata(nodes[a], nodes[b], vectors[a], vectors[b])
        links.append(
            {
                "source": nodes[a]["id"],
                "target": nodes[b]["id"],
                "weight": round(weight, 5),
                "kind": kind,
                "reason": reason,
            }
        )
    return {
        "nodes": nodes,
        "watchlist_nodes": watchlist_nodes,
        "clusters": clusters,
        "links": links,
        "projection": {
            "pca_variance": proj_meta["pca_variance"],
            "pca_poles": proj_meta["pca_poles"],
            "semaxis_presets": proj_meta["semaxis_presets"],
            "model": model_meta,
        },
        "snapshot_version": snapshot.get("version", "unavailable"),
        "coverage": {
            "watched_total": len(latest),
            "watched_matched": sum(match is not None for _, match in latest.values()),
            "watched_shown": len(chosen),
            "recommendations_shown": count,
            "metadata_only": sum(not node["has_embedding"] for node in nodes),
        },
    }

"""A bounded similarity graph built from the existing recommendation catalog."""

import math
from collections import Counter

import numpy as np

from services.discovery_service import _vector, identity, match_catalog
from services.latent_observatory import _truncated_svd, explain_map_nodes, project_embeddings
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


def _emeans(data, k, *, epochs=10, n_init=5, tau=0.1, eps=0.1, seed=42):
    """Deterministic pure-NumPy e-means clustering (arXiv:2611.09501v1).

    Implements Algorithm 1 from "e-means: outperforming k-means (in one-tenth the epochs)":
    - Mini-batch EMA updates on cluster counts N_j and sums S_j (Eqs. 2-4)
    - Cosine-annealed step size alpha(t) from alpha_0 to eps * alpha_0 (Eq. 5)
    - Automatic batch size B and peak step alpha_0 from the paper's scaling laws (Eqs. 6-7)
    - Dead-cluster revival every 5 batches via BF16-epsilon donor splitting (Appendix H.1, Eq. 8)
    - Last-epoch-mean finalization for minimum training MSE (Section 3.2)
    """
    x = np.asarray(data, dtype=np.float32)
    n, d = x.shape
    if k <= 1 or n <= 1:
        return np.zeros(n, dtype=int)

    # Scaling laws (Section 3.3, Eqs. 6-7, Table 2)
    b_raw = 0.035 * (k ** 0.13) * (n ** 0.88) * (epochs ** 0.81)
    batch_size = min(n, max(1, 1 << max(0, round(math.log2(max(b_raw, 1.0))))))
    if batch_size >= n and n >= 4:
        batch_size = max(1, 1 << max(0, int(math.log2(n // 2))))
    batches_per_epoch = max(1, n // batch_size)
    total_steps = epochs * batches_per_epoch

    alpha0 = min(
        0.824 * (k ** -0.46) * (batch_size ** 0.90) * (n ** -0.45) * (epochs ** -0.11),
        1.0,
    )

    # BF16 machine epsilon (2^-7) alternating multiplicative perturbation (Eq. 8)
    delta = np.float32(2.0 ** -7)
    signs = np.where((np.arange(d) & 1) == 0, np.float32(1.0), np.float32(-1.0))
    pert_plus = np.float32(1.0) + delta * signs
    pert_minus = np.float32(1.0) - delta * signs

    rng = np.random.default_rng(seed)
    x_sq_full = np.sum(x * x, axis=1, keepdims=True)
    best_labels = np.zeros(n, dtype=int)
    best_mse = float("inf")

    for _ in range(n_init):
        init_idx = rng.choice(n, size=k, replace=(n < k))
        counts = np.full(k, 1e-10, dtype=np.float64)
        sums = x[init_idx].astype(np.float64) * counts[:, None]

        step = 0
        last_epoch_labels = np.zeros(n, dtype=int)

        for epoch in range(epochs):
            perm = rng.permutation(n)
            is_last = epoch == epochs - 1
            limit = n if is_last else batches_per_epoch * batch_size

            for start in range(0, limit, batch_size):
                batch_idx = perm[start : min(limit, start + batch_size)]
                batch = x[batch_idx]

                # Cosine schedule on step size alpha = 1 - gamma (Eq. 5)
                progress = min(step, max(total_steps - 1, 0)) / max(total_steps, 1)
                alpha = alpha0 * (eps + (1.0 - eps) * 0.5 * (1.0 + math.cos(math.pi * progress)))
                gamma = 1.0 - alpha
                step += 1

                # Centroids read off as S_j / N_j (Eq. 4)
                centroids = (sums / np.maximum(counts[:, None], 1e-12)).astype(np.float32)
                b_sq = np.sum(batch * batch, axis=1, keepdims=True)
                c_sq = np.sum(centroids * centroids, axis=1)[None, :]
                dists = np.maximum(b_sq + c_sq - 2.0 * (batch @ centroids.T), 0.0)
                assign = np.argmin(dists, axis=1)

                if is_last:
                    last_epoch_labels[batch_idx] = assign

                # Batch counts & sums (Eq. 3) and EMA update (Eq. 2)
                b_counts = np.bincount(assign, minlength=k).astype(np.float64)
                b_sums = np.zeros((k, d), dtype=np.float64)
                np.add.at(b_sums, assign, batch.astype(np.float64))

                counts = gamma * counts + alpha * b_counts
                sums = gamma * sums + alpha * b_sums

                # Dead-cluster revival every 5 batches (Appendix H.1, Eq. 8)
                if step % 5 == 0:
                    threshold = tau * float(counts.mean())
                    dead = np.flatnonzero(counts < threshold)
                    if dead.size > 0:
                        alive = np.flatnonzero(counts >= threshold)
                        if alive.size > 0:
                            n_revive = min(dead.size, alive.size)
                            weights = np.maximum(counts[alive], 0.0)
                            w_sum = float(weights.sum())
                            if w_sum > 0:
                                donors = rng.choice(
                                    alive, size=n_revive, replace=False, p=weights / w_sum
                                )
                            else:
                                donors = rng.choice(alive, size=n_revive, replace=False)
                            for dead_j, donor_j in zip(dead[:n_revive], donors):
                                donor_c = (sums[donor_j] / max(counts[donor_j], 1e-12)).astype(
                                    np.float32
                                )
                                if float(np.linalg.norm(donor_c)) > 1e-8:
                                    child_dead = donor_c * pert_plus
                                    child_donor = donor_c * pert_minus
                                else:
                                    child_dead = delta * signs
                                    child_donor = -delta * signs
                                half_n = 0.5 * counts[donor_j]
                                counts[dead_j] = half_n
                                counts[donor_j] = half_n
                                sums[dead_j] = child_dead.astype(np.float64) * half_n
                                sums[donor_j] = child_donor.astype(np.float64) * half_n

        # Last-epoch-mean finalization (Section 3.2, Algorithm 1 line 12)
        final_centroids = (sums / np.maximum(counts[:, None], 1e-12)).astype(np.float32)
        for j in range(k):
            mask = last_epoch_labels == j
            if np.any(mask):
                final_centroids[j] = x[mask].mean(axis=0)

        c_sq = np.sum(final_centroids * final_centroids, axis=1)[None, :]
        all_dists = np.maximum(x_sq_full + c_sq - 2.0 * (x @ final_centroids.T), 0.0)
        labels = np.argmin(all_dists, axis=1)
        mse = float(all_dists[np.arange(n), labels].mean())
        if mse < best_mse:
            best_mse = mse
            best_labels = labels.copy()

    return best_labels


def _cluster_titles(nodes, items, dimensions, *, index=None):
    """Group similar catalog features; labels describe the actual member genres."""
    if not nodes:
        return []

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
    # SVD-precondition high-dimensional combined matrices before e-means clustering
    cluster_space = features
    if features.shape[1] > 24 and len(nodes) > 24:
        centered = features - features.mean(axis=0, keepdims=True)
        u_k, s_k, _ = _truncated_svd(centered, max_k=24)
        cluster_space = (u_k * s_k).astype(np.float32)
    labels = (
        _emeans(cluster_space, count, epochs=10, n_init=5, seed=42)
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

    dimensions = snapshot.get("dimensions", 0)
    graph_items, nodes = [], []

    def append(item, watched=False, row=None):
        key = identity(item)
        source = by_id.get(key, item)
        logged = row or {}
        director = item.get("director") or logged.get("director") or ""
        genres = item.get("genres") or item.get("genre") or logged.get("genre") or ""
        graph_items.append(dict(source, director=director, genres=genres))
        cat_idx = index.id_to_index.get(key)
        has_embedding = (
            bool(index.valid_mask[cat_idx])
            if cat_idx is not None
            else (_vector(source, dimensions) is not None)
        )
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
            "has_embedding": has_embedding,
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

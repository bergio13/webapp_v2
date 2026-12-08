"""Latent space projections, SLERP geodesics, SemAxis linear probes, and mechanistic attributions.

Every quantity returned here is computed directly from the snapshot's real unit
embeddings and the authored weight-space circuit ranker. Raw embedding vectors
are never exposed to clients.
"""

import math

import numpy as np

from services.discovery_service import (
    _vector,
    identity,
    match_catalog,
    prepare_user_profile,
)
from services.snapshot_index import SnapshotIndex, get_snapshot_index

FEATURE_META = {
    "favorite_max": ("Closest favorite cosine", "semantic"),
    "favorite_top3": ("Top-3 favorites cosine", "semantic"),
    "taste_centroid": ("Multi-interest centroid", "semantic"),
    "dislike_max": ("Closest dislike similarity", "dislike"),
    "positive_genre": ("Liked genre overlap", "genre"),
    "negative_genre": ("Disliked genre overlap", "dislike"),
    "positive_director": ("Liked director match", "director"),
    "negative_director": ("Disliked director match", "dislike"),
    "quality": ("Bayesian catalog quality", "metadata"),
    "semantic_available": ("Embedding coverage", "metadata"),
    "positive_confidence": ("Favorite history depth", "metadata"),
    "negative_confidence": ("Dislike history depth", "metadata"),
    "all_favorite_max": ("All-time closest favorite", "semantic"),
    "all_favorite_top3": ("All-time top-3 similarity", "semantic"),
    "positive_kernel": ("Positive RBF taste kernel", "semantic"),
    "negative_kernel": ("Negative repulsion kernel", "dislike"),
    "recent_favorite_top3": ("Recent favorites similarity", "recency"),
    "recent_dislike_max": ("Recent dislike proximity", "dislike"),
    "positive_genre_lift": ("Positive genre lift", "genre"),
    "negative_genre_lift": ("Negative genre lift", "dislike"),
    "positive_keywords": ("Liked thematic keywords", "metadata"),
    "negative_keywords": ("Disliked thematic keywords", "dislike"),
    "era_affinity": ("Release era affinity", "metadata"),
    "media_affinity": ("Format affinity (film/TV)", "metadata"),
    "rating_contrast": ("Local rating contrast field", "semantic"),
    "positive_cast": ("Liked cast overlap", "metadata"),
    "positive_crew": ("Liked crew overlap", "metadata"),
    "cast_available": ("Cast signal available", "metadata"),
    "crew_available": ("Crew signal available", "metadata"),
    "keywords_available": ("Keyword signal available", "metadata"),
    "vector_available": ("Embedding vector available", "metadata"),
    "vote_confidence": ("Vote count confidence", "metadata"),
    "recent_genre": ("Recent genre momentum", "recency"),
    "recent_director": ("Recent director momentum", "recency"),
    "all_dislike_max": ("All-time dislike proximity", "dislike"),
    "all_centroid": ("Global taste centroid", "semantic"),
    "recent_centroid": ("Recent taste centroid", "recency"),
}

LEGACY_UNIT_META = (
    ("favorite_max", "Closest favorite cosine", "semantic"),
    ("favorite_top3", "Top-3 favorites cosine", "semantic"),
    ("taste_centroid", "Multi-interest centroid", "semantic"),
    ("dislike_max", "Closest dislike similarity", "dislike"),
    ("positive_genre", "Liked genre overlap", "genre"),
    ("negative_genre", "Disliked genre overlap", "dislike"),
    ("positive_director", "Liked director match", "director"),
    ("negative_director", "Disliked director match", "dislike"),
    ("quality", "Bayesian catalog quality", "metadata"),
    ("semantic_available", "Embedding coverage", "metadata"),
    ("positive_confidence", "Favorite history depth", "metadata"),
    ("negative_confidence", "Dislike history depth", "metadata"),
    ("circuit_strong_fav", "Circuit: strong favorite lock", "semantic"),
    ("circuit_multi_fav", "Circuit: multi-favorite consensus", "semantic"),
    ("circuit_cluster", "Circuit: coherent taste cluster", "semantic"),
    ("circuit_dislike_veto", "Circuit: close dislike veto", "dislike"),
    ("circuit_genre_dir", "Circuit: genre + director corroboration", "director"),
    ("circuit_sim_genre", "Circuit: embedding + genre corroboration", "semantic"),
    ("circuit_sim_dir", "Circuit: embedding + director corroboration", "director"),
    ("circuit_dislike_dom", "Circuit: dislike overrides favorite", "dislike"),
    ("circuit_conf_fav", "Circuit: high-confidence similarity", "semantic"),
    ("circuit_conf_dis", "Circuit: high-confidence dislike", "dislike"),
    ("circuit_meta_rec", "Circuit: genre recovery (no vector)", "genre"),
    ("circuit_dir_rec", "Circuit: director recovery (no vector)", "director"),
)


def _canonicalize_and_scale(coords):
    """Canonicalize column signs deterministically and spread cleanly across [-0.96, 0.96].

    Uses robust 96th-percentile scaling with smooth tanh compression for extreme outliers
    so 1-2 distant films never compress the main cloud into the center of the canvas.
    """
    out = np.asarray(coords, dtype=np.float64).copy()
    if out.size == 0:
        return out
    out -= np.median(out, axis=0, keepdims=True)
    for col in range(out.shape[1]):
        column = out[:, col]
        max_abs = float(np.max(np.abs(column)))
        if max_abs > 1e-9:
            anchor_idx = int(np.argmax(np.abs(column)))
            if column[anchor_idx] < 0:
                column *= -1.0
            p_scale = float(np.percentile(np.abs(column), 96)) if len(column) >= 16 else max_abs
            scale = p_scale if p_scale > 1e-9 else max_abs
            normed = column / scale
            # Keep interior linear up to 0.88, softly compress outliers into [-0.98, 0.98]
            excess = np.maximum(0.0, np.abs(normed) - 0.88)
            compressed = np.sign(normed) * (np.minimum(np.abs(normed), 0.88) + 0.10 * np.tanh(excess * 1.4))
            peak = float(np.max(np.abs(compressed)))
            column[:] = compressed / max(peak, 1e-9) * 0.96
        else:
            column[:] = 0.0
    return out


def _decollide_coords(coords, min_dist=0.055, iterations=12):
    """Deterministic gentle repulsion so co-located films fan out into breathable local rings."""
    pts = np.asarray(coords, dtype=np.float64).copy()
    n = len(pts)
    if n < 2:
        return pts

    # Tiny deterministic golden-angle tie-breaker for exact coordinate duplicates
    angles = np.arange(n, dtype=np.float64) * 2.399963229728653
    for _ in range(iterations):
        diff = pts[:, None, :] - pts[None, :, :]  # (N, N, 2)
        dist_sq = (diff ** 2).sum(axis=2)
        np.fill_diagonal(dist_sq, np.inf)
        close = dist_sq < (min_dist * min_dist)
        if not np.any(close):
            break
        dist = np.sqrt(np.where(close, dist_sq, 1.0))
        # Handle exact-zero overlap deterministically
        zero_mask = close & (dist < 1e-6)
        if np.any(zero_mask):
            ii, jj = np.where(zero_mask)
            ang = angles[ii] - angles[jj] * 0.5
            diff[ii, jj, 0] = np.cos(ang) * 1e-4
            diff[ii, jj, 1] = np.sin(ang) * 1e-4
            dist[ii, jj] = 1e-4
        push = np.where(close, (min_dist - dist) / dist * 0.32, 0.0)
        disp = (diff * push[:, :, None]).sum(axis=1)
        pts += np.clip(disp, -min_dist * 0.6, min_dist * 0.6)

    # Re-center and fit softly inside [-0.96, 0.96]
    max_abs = float(np.max(np.abs(pts)))
    if max_abs > 0.96:
        pts *= 0.96 / max_abs
    return pts


def _feature_matrix(nodes, items, dimensions, *, index=None):
    """Build deterministic unit-norm feature rows sorted by node id."""
    ordered = sorted(range(len(nodes)), key=lambda i: nodes[i]["id"])
    genres = [
        sorted({v.strip().casefold() for v in str(node.get("genres") or "").split(",") if v.strip()})
        for node in nodes
    ]
    genre_names = sorted({g for row in genres for g in row})
    directors = sorted(
        {
            str(node.get("director") or "").strip().casefold()
            for node in nodes
            if str(node.get("director") or "").strip()
        }
        - {"unknown", "unknown director", "n/a"}
    )
    genre_idx = {name: i for i, name in enumerate(genre_names)}
    dir_idx = {name: i for i, name in enumerate(directors)}

    vecs = []
    for idx_i, item in enumerate(items):
        if dimensions <= 0:
            vecs.append(None)
        elif index is not None:
            cat_i = index.id_to_index.get(nodes[idx_i]["id"])
            if cat_i is not None and index.valid_mask[cat_i]:
                vecs.append(index.vectors[cat_i])
            else:
                vecs.append(None)
        else:
            vecs.append(_vector(item, dimensions))

    has_any_vector = dimensions > 0 and any(v is not None for v in vecs)
    embed_weight = math.sqrt(0.82) if has_any_vector else 0.0
    genre_weight = math.sqrt(0.12 if has_any_vector else 0.72)
    dir_weight = math.sqrt(0.06 if has_any_vector else 0.28)

    width = (dimensions if has_any_vector else 0) + len(genre_names) + len(directors)
    if width == 0:
        width = 2
    matrix = np.zeros((len(ordered), width), dtype=np.float32)
    offset = dimensions if has_any_vector else 0

    for row, idx in enumerate(ordered):
        if has_any_vector and vecs[idx] is not None:
            matrix[row, :dimensions] = vecs[idx] * embed_weight
        g_list = genres[idx]
        if g_list:
            w = genre_weight / math.sqrt(len(g_list))
            for g in g_list:
                matrix[row, offset + genre_idx[g]] = w
        director = str(nodes[idx].get("director") or "").strip().casefold()
        if director in dir_idx:
            matrix[row, offset + len(genre_names) + dir_idx[director]] = dir_weight

    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    matrix /= np.maximum(norms, np.float32(1e-8))
    return ordered, matrix


def _truncated_svd(centered, max_k):
    """Compute top-k left singular vectors, singular values, and total variance.

    Uses the smaller (n, n) Gram eigendecomposition when n < d so wide
    embedding+metadata matrices avoid expensive full (n, d) LAPACK SVD.
    """
    n, d = centered.shape
    if n < d:
        mat = centered.astype(np.float64, copy=False)
        gram = mat @ mat.T
        eigvals, eigvecs = np.linalg.eigh(gram)
        order = np.argsort(eigvals)[::-1]
        eigvals = np.maximum(eigvals[order], 0.0)
        u = eigvecs[:, order]
        s = np.sqrt(eigvals)
        total_var = float(np.sum(eigvals))
    else:
        u, s, _ = np.linalg.svd(centered.astype(np.float64, copy=False), full_matrices=False)
        total_var = float(np.sum(s ** 2))
    k = min(max_k, u.shape[1])
    u_k = u[:, :k].copy()
    for col in range(k):
        anchor = int(np.argmax(np.abs(u_k[:, col])))
        if u_k[anchor, col] < 0:
            u_k[:, col] *= -1.0
    return u_k, s[:k], total_var


def _exact_tsne(X, *, perplexity=30.0, init_xy=None, n_iter=200, seed=42):
    """Lightweight deterministic exact t-SNE in pure NumPy (for N <= ~400 map nodes)."""
    pts = np.asarray(X, dtype=np.float64)
    n = pts.shape[0]
    sq = np.sum(pts * pts, axis=1, keepdims=True)
    d2 = np.maximum(sq + sq.T - 2.0 * (pts @ pts.T), 0.0)
    np.fill_diagonal(d2, 0.0)

    target_h = math.log(max(2.0, min(float(perplexity), float(n - 1))))
    beta = np.ones(n, dtype=np.float64)
    beta_min = np.full(n, -np.inf, dtype=np.float64)
    beta_max = np.full(n, np.inf, dtype=np.float64)
    eye_mask = np.eye(n, dtype=bool)

    for _ in range(25):
        logits = -d2 * beta[:, None]
        logits[eye_mask] = -np.inf
        logits -= np.max(logits, axis=1, keepdims=True)
        p_row = np.exp(logits)
        p_row[eye_mask] = 0.0
        sum_p = np.maximum(p_row.sum(axis=1, keepdims=True), 1e-12)
        p_row /= sum_p
        entropy = -np.sum(p_row * np.log(np.maximum(p_row, 1e-12)), axis=1)
        diff = entropy - target_h
        too_high = diff > 1e-4
        too_low = diff < -1e-4
        if not (np.any(too_high) or np.any(too_low)):
            break
        beta_min = np.where(too_high, beta, beta_min)
        beta_max = np.where(too_low, beta, beta_max)
        beta = np.where(
            too_high,
            np.where(np.isinf(beta_max), beta * 2.0, 0.5 * (beta + beta_max)),
            np.where(
                too_low,
                np.where(np.isinf(beta_min), beta * 0.5, 0.5 * (beta + beta_min)),
                beta,
            ),
        )
        beta = np.clip(beta, 1e-12, 1e8)

    p = (p_row + p_row.T) / (2.0 * n)
    p = np.maximum(p, 1e-12)
    p /= p.sum()
    p = p.astype(np.float32)

    if init_xy is not None and not np.allclose(init_xy, 0):
        y = np.asarray(init_xy, dtype=np.float32).copy()
    else:
        y = np.random.default_rng(seed).normal(0.0, 1e-4, (n, 2)).astype(np.float32)

    vel = np.zeros_like(y)
    gains = np.ones_like(y)
    lr = np.float32(min(200.0, max(50.0, n / 4.0)))
    exag_end = min(60, n_iter // 3)
    p_exag = p * np.float32(4.0)
    one = np.float32(1.0)
    two = np.float32(2.0)
    four = np.float32(4.0)
    zero = np.float32(0.0)
    eps = np.float32(1e-12)

    for it in range(n_iter):
        p_cur = p_exag if it < exag_end else p
        mom = np.float32(0.5 if it < exag_end else 0.8)
        y_sq = np.sum(y * y, axis=1, keepdims=True)
        q_num = one / (one + np.maximum(y_sq + y_sq.T - two * (y @ y.T), zero))
        np.fill_diagonal(q_num, zero)
        q_sum = float(q_num.sum())
        q = np.maximum(q_num / np.float32(max(q_sum, 1e-12)), eps)
        pq = (p_cur - q) * q_num
        grad = four * (pq.sum(axis=1, keepdims=True) * y - pq @ y)
        opposite_step = (grad * vel) > 0
        gains = np.where(opposite_step, gains * np.float32(0.8), gains + np.float32(0.2))
        gains = np.maximum(gains, np.float32(0.01))
        vel = mom * vel - lr * (gains * grad)
        y += vel
        y -= y.mean(axis=0, keepdims=True)
    return y.astype(np.float64)


def project_embeddings(nodes, items, dimensions, *, index=None):
    """Compute deterministic 2D PCA and PCA-preconditioned t-SNE projections."""
    n = len(nodes)
    if n == 0:
        return {}, {
            "pca_variance": [0.0, 0.0],
            "pca_poles": {},
            "semaxis_presets": [],
        }

    ordered, matrix = _feature_matrix(nodes, items, dimensions, index=index)
    centered = matrix - matrix.mean(axis=0, keepdims=True)

    if n == 1:
        pca_2d = np.zeros((1, 2), dtype=np.float64)
        pca_variance = [100.0, 0.0]
        tsne_input = matrix
    else:
        u_k, s_k, total_var = _truncated_svd(centered, max_k=24)
        cols = min(2, u_k.shape[1])
        raw_pca = np.zeros((n, 2), dtype=np.float64)
        raw_pca[:, :cols] = u_k[:, :cols] * s_k[:cols]
        pca_2d = _decollide_coords(_canonicalize_and_scale(raw_pca), min_dist=0.042, iterations=8)
        if total_var > 1e-12:
            v1 = float(s_k[0] ** 2) / total_var * 100.0 if len(s_k) >= 1 else 0.0
            v2 = float(s_k[1] ** 2) / total_var * 100.0 if len(s_k) >= 2 else 0.0
        else:
            v1, v2 = 0.0, 0.0
        pca_variance = [round(v1, 1), round(v2, 1)]
        # PCA preconditioning to top 24 components denoises sparse one-hot metadata and speeds up t-SNE.
        tsne_input = (u_k * s_k).astype(np.float32)

    distinct = len(np.unique(matrix.round(5), axis=0))
    if n >= 8 and distinct >= 4:
        perplexity = float(min(30.0, max(5.0, (n - 1) / 3.5)))
        init_xy = (pca_2d * 1e-4).astype(np.float32)
        try:
            raw_tsne = _exact_tsne(
                tsne_input, perplexity=perplexity, init_xy=init_xy, n_iter=200, seed=42
            )
            if np.isfinite(raw_tsne).all():
                manifold_2d = _decollide_coords(
                    _canonicalize_and_scale(raw_tsne), min_dist=0.058, iterations=12
                )
            else:
                manifold_2d = pca_2d.copy()
        except Exception:
            manifold_2d = pca_2d.copy()
    else:
        manifold_2d = pca_2d.copy()

    min_x = int(np.argmin(pca_2d[:, 0]))
    max_x = int(np.argmax(pca_2d[:, 0]))
    min_y = int(np.argmin(pca_2d[:, 1]))
    max_y = int(np.argmax(pca_2d[:, 1]))

    def _pole(row_idx):
        node = nodes[ordered[row_idx]]
        return {"id": node["id"], "title": node["title"], "year": node.get("year", "")}

    pca_poles = {
        "x_neg": _pole(min_x),
        "x_pos": _pole(max_x),
        "y_neg": _pole(min_y),
        "y_pos": _pole(max_y),
    }

    semaxis_presets = []
    if n >= 4 and len({min_x, max_x, min_y, max_y}) >= 3:
        semaxis_presets.append(
            {
                "id": "principal",
                "label": "Principal Spectrum",
                "x_neg": pca_poles["x_neg"]["id"],
                "x_pos": pca_poles["x_pos"]["id"],
                "y_neg": pca_poles["y_neg"]["id"],
                "y_pos": pca_poles["y_pos"]["id"],
            }
        )

    by_id = {}
    for row, idx in enumerate(ordered):
        by_id[nodes[idx]["id"]] = {
            "manifold": [round(float(manifold_2d[row, 0]), 4), round(float(manifold_2d[row, 1]), 4)],
            "pca": [round(float(pca_2d[row, 0]), 4), round(float(pca_2d[row, 1]), 4)],
        }

    return by_id, {
        "pca_variance": pca_variance,
        "pca_poles": pca_poles,
        "semaxis_presets": semaxis_presets,
    }


def _build_anchors_and_history(items, history, dimensions, *, index=None):
    """Build deduplicated latest history + multi-interest positive/negative anchors."""
    if index is None:
        index = SnapshotIndex({"items": items, "dimensions": dimensions})
    return prepare_user_profile(index, history)


def _evaluate_index(index, history, muted_features=(), *, exclude_self=True):
    """Run the authored weight-space circuit over a full SnapshotIndex with LOO masking."""
    from services import weight_space_features as rich
    from services import weight_space_ranker as ranker

    latest, anchors, negatives, profiles = prepare_user_profile(index, history)
    base, _ = ranker.build_features(
        index.items,
        latest,
        index.dim,
        anchors,
        negatives,
        profiles,
        index=index,
        exclude_self=exclude_self,
    )
    model = ranker.load_model()
    norm_cfg = model["normalization"] if model is not None else rich.NORMALIZATION
    full = rich.enrich_features(
        index.items,
        latest,
        index.dim,
        base,
        norm_cfg,
        index=index,
        exclude_self=exclude_self,
    )

    muted = {str(m).strip().casefold() for m in (muted_features or ()) if str(m).strip()}
    if muted:
        for col_idx, name in enumerate(rich.FEATURES):
            _, group = FEATURE_META.get(name, (name, "metadata"))
            if name.casefold() in muted or group in muted:
                full[:, col_idx] = 0.0
                if col_idx < base.shape[1]:
                    base[:, col_idx] = 0.0

    if model is not None:
        selected = rich.selected_features(model, full)
        scores, contributions = rich.forward(model, selected)
        feature_names = list(model["features"])
        model_info = {
            "version": ranker.model_version(),
            "schema": model.get("feature_schema", "rich-history-v1"),
            "feature_count": len(feature_names),
        }
    else:
        scores, contributions = ranker.forward(base)
        feature_names = None
        model_info = {
            "version": ranker.model_version(),
            "schema": "legacy-relu-12-24-1",
            "feature_count": len(ranker.FEATURES),
        }

    return {
        "base": base,
        "full": full,
        "scores": scores,
        "contributions": contributions,
        "feature_names": feature_names,
        "model_info": model_info,
        "anchors": anchors,
        "negatives": negatives,
    }


def _extract_attr_rows(idx, full, base, contributions, feature_names):
    from services import weight_space_features as rich
    from services import weight_space_ranker as ranker

    attr_rows = []
    if feature_names is not None:
        f_idx_map = rich._FEATURE_INDEX
        for j, name in enumerate(feature_names):
            contrib = float(contributions[idx, j])
            if abs(contrib) < 1e-4:
                continue
            val = float(full[idx, f_idx_map[name]])
            label, group = FEATURE_META.get(name, (name.replace("_", " ").title(), "metadata"))
            attr_rows.append(
                {
                    "feature": name,
                    "label": label,
                    "group": group,
                    "value": round(val, 3),
                    "contribution": round(contrib, 4),
                }
            )
    else:
        for u_idx, (uid, label, group) in enumerate(LEGACY_UNIT_META):
            contrib = float(contributions[idx, u_idx])
            if abs(contrib) < 1e-4:
                continue
            val = float(base[idx, u_idx]) if u_idx < len(ranker.FEATURES) else 1.0
            attr_rows.append(
                {
                    "feature": uid,
                    "label": label,
                    "group": group,
                    "value": round(val, 3),
                    "contribution": round(contrib, 4),
                }
            )

    attr_rows.sort(key=lambda r: (-abs(r["contribution"]), r["feature"]))
    return attr_rows[:6]


def explain_map_nodes(items, nodes, history, dimensions, muted_features=(), *, snapshot=None):
    """Run the authored weight-space circuit over full catalog with LOO masking and return exact attributions."""
    if not nodes:
        return {}, {"version": "unavailable", "schema": "none", "feature_count": 0}

    from services import weight_space_features as rich

    if snapshot is not None and snapshot.get("items"):
        index = get_snapshot_index(snapshot)
    else:
        index = SnapshotIndex({"items": items, "dimensions": dimensions})

    ev = _evaluate_index(index, history, muted_features=muted_features, exclude_self=True)
    full = ev["full"]
    base = ev["base"]
    scores = ev["scores"]
    contributions = ev["contributions"]
    feature_names = ev["feature_names"]
    model_info = ev["model_info"]
    anchors = ev["anchors"]
    negatives = ev["negatives"]

    pos_kernel_idx = rich._FEATURE_INDEX["positive_kernel"]
    neg_kernel_idx = rich._FEATURE_INDEX["negative_kernel"]
    contrast_idx = rich._FEATURE_INDEX["rating_contrast"]
    fav_max_idx = rich._FEATURE_INDEX["all_favorite_max"]
    fav_top3_idx = rich._FEATURE_INDEX["all_favorite_top3"]
    dis_max_idx = rich._FEATURE_INDEX["all_dislike_max"]
    pos_genre_idx = rich._FEATURE_INDEX["positive_genre"]
    neg_genre_idx = rich._FEATURE_INDEX["negative_genre"]
    pos_dir_idx = rich._FEATURE_INDEX["positive_director"]
    era_idx = rich._FEATURE_INDEX["era_affinity"]
    quality_idx = rich._FEATURE_INDEX["quality"]
    vec_avail_idx = rich._FEATURE_INDEX["vector_available"]

    # Map each requested node to its full-catalog index (or None if off-catalog watched film)
    node_cat_indices = [index.id_to_index.get(node["id"]) for node in nodes]
    n_nodes = len(nodes)
    node_scores = np.zeros(n_nodes, dtype=np.float64)
    node_fav_max = np.zeros(n_nodes, dtype=np.float64)
    node_dis_max = np.zeros(n_nodes, dtype=np.float64)
    node_pos_k = np.zeros(n_nodes, dtype=np.float64)
    node_neg_k = np.zeros(n_nodes, dtype=np.float64)
    node_contrast = np.full(n_nodes, 0.5, dtype=np.float64)
    node_familiarity = np.zeros(n_nodes, dtype=np.float64)
    node_serendipity = np.zeros(n_nodes, dtype=np.float64)
    node_quality = np.full(n_nodes, 0.69, dtype=np.float64)
    unwatched_mask = np.array([not bool(node.get("is_watched")) for node in nodes], dtype=bool)

    for i, cat_idx in enumerate(node_cat_indices):
        if cat_idx is not None:
            node_scores[i] = scores[cat_idx]
            node_fav_max[i] = full[cat_idx, fav_max_idx]
            node_dis_max[i] = full[cat_idx, dis_max_idx]
            node_pos_k[i] = full[cat_idx, pos_kernel_idx]
            node_neg_k[i] = full[cat_idx, neg_kernel_idx]
            node_contrast[i] = full[cat_idx, contrast_idx]
            node_quality[i] = full[cat_idx, quality_idx]

            has_sem = bool(full[cat_idx, vec_avail_idx] > 0.5 and full[cat_idx, fav_max_idx] > 0.0)
            f_max = float(full[cat_idx, fav_max_idx])
            f_top3 = float(full[cat_idx, fav_top3_idx])
            d_max = float(full[cat_idx, dis_max_idx])
            p_gen = float(full[cat_idx, pos_genre_idx])
            n_gen = float(full[cat_idx, neg_genre_idx])
            p_dir = float(full[cat_idx, pos_dir_idx])
            era = float(full[cat_idx, era_idx])
            qual = float(full[cat_idx, quality_idx])
            contr = float(full[cat_idx, contrast_idx])
            if has_sem:
                node_familiarity[i] = 0.70 * f_max + 0.30 * f_top3
                node_serendipity[i] = (
                    0.45 * qual + 0.30 * (1.0 - f_max) + 0.25 * (contr - 0.5) - 0.25 * p_dir - 0.35 * d_max
                )
            else:
                node_familiarity[i] = 0.50 * p_dir + 0.35 * p_gen + 0.15 * era
                node_serendipity[i] = (
                    0.55 * qual + 0.30 * (1.0 - p_gen) + 0.15 * (1.0 - era) - 0.30 * p_dir - 0.30 * n_gen
                )

    # Scale Preference axes using unwatched bounds when available so watched landmarks
    # don't compress the unwatched recommendation cloud into a corner.
    ref_mask = unwatched_mask if int(np.sum(unwatched_mask)) >= 2 else np.ones(n_nodes, dtype=bool)

    def _spread(vec):
        arr = np.asarray(vec, dtype=np.float64)
        ref = arr[ref_mask]
        lo, hi = float(np.min(ref)), float(np.max(ref))
        if hi - lo < 1e-8:
            lo, hi = float(np.min(arr)), float(np.max(arr))
        if hi - lo < 1e-8:
            return np.zeros_like(arr)
        scaled = ((arr - lo) / (hi - lo)) * 1.84 - 0.92
        return np.clip(scaled, -0.96, 0.96)

    if float(np.ptp(node_scores[ref_mask])) < 1e-8 and float(np.ptp(node_scores)) < 1e-8:
        pref_x = _spread(node_fav_max if float(np.ptp(node_fav_max)) > 1e-8 else node_quality)
        x_label = "FAVORITE SIMILARITY →"
    else:
        pref_x = _spread(node_scores)
        x_label = "MODEL TASTE SCORE →"

    has_dislikes = bool(negatives) and float(np.ptp(node_dis_max)) > 1e-4
    if has_dislikes:
        pref_y = _spread(node_dis_max)
        y_label = "↑ DISLIKE SIMILARITY"
        quadrants = {
            "br": "SWEET SPOT",
            "tr": "POLARIZING",
            "bl": "DISTANT / NEUTRAL",
            "tl": "DISLIKE ZONE",
        }
    elif float(np.ptp(node_fav_max)) > 1e-4:
        novelty_arr = 1.0 - node_fav_max
        pref_y = _spread(novelty_arr)
        y_label = "↑ SEMANTIC NOVELTY"
        quadrants = {
            "br": "CLOSEST TO FAVORITES",
            "tr": "SERENDIPITOUS GEMS",
            "bl": "FAMILIAR / LOWER SCORE",
            "tl": "UNCHARTED TERRITORY",
        }
    elif float(np.ptp(node_familiarity)) > 1e-4:
        novelty_arr = 1.0 - node_familiarity
        pref_y = _spread(novelty_arr)
        y_label = "↑ DISCOVERY NOVELTY"
        quadrants = {
            "br": "CLOSEST TO FAVORITES",
            "tr": "SERENDIPITOUS GEMS",
            "bl": "FAMILIAR / LOWER SCORE",
            "tl": "UNCHARTED TERRITORY",
        }
    else:
        # Cold-start / zero-history fallback: spread by catalog quality vs release year
        years_arr = np.array(
            [float(node.get("year") or 0) if str(node.get("year") or "").isdigit() else 0.0 for node in nodes],
            dtype=np.float64,
        )
        pref_y = _spread(node_quality if float(np.ptp(node_quality)) > 1e-4 else years_arr)
        y_label = "↑ CATALOG ACCLAIM"
        quadrants = {
            "br": "ESSENTIAL PICKS",
            "tr": "ACCLAIMED GEMS",
            "bl": "DEEP CUTS",
            "tl": "CRITIC FAVORITES",
        }

    # Gentle decollision in Preference space so identical-score ties don't stack invisibly
    pref_xy = _decollide_coords(np.stack([pref_x, pref_y], axis=1), min_dist=0.032, iterations=6)
    pref_x = pref_xy[:, 0]
    pref_y = pref_xy[:, 1]

    model_info["preference_axes"] = {
        "x_label": x_label,
        "y_label": y_label,
        "has_dislikes": has_dislikes,
        "quadrants": quadrants,
    }

    # Precompute anchor similarities in one vectorized matmul for all catalog-matched nodes
    anchor_sims_all = None
    anchor_meta = None
    if anchors and index.dim > 0 and np.any(index.valid_mask):
        anchor_mat = np.stack([a[3] for a in anchors]).astype(np.float32, copy=False)
        anchor_meta = [
            (
                identity(a[2]),
                a[2].get("title") or a[2].get("movie") or "Favorite",
            )
            for a in anchors
        ]
        matched_cat = [c for c in node_cat_indices if c is not None]
        if matched_cat:
            unique_cat = sorted(set(matched_cat))
            cat_pos = {c: pos for pos, c in enumerate(unique_cat)}
            sub_vecs = index.vectors[unique_cat]
            anchor_sims_all = (cat_pos, (sub_vecs @ anchor_mat.T).astype(np.float64))

    explanations = {}
    for i, node in enumerate(nodes):
        node_id = node["id"]
        cat_idx = node_cat_indices[i]

        nearest_anchors = []
        if anchor_sims_all is not None and cat_idx is not None and index.valid_mask[cat_idx]:
            cat_pos, sim_mat = anchor_sims_all
            sims = sim_mat[cat_pos[cat_idx]]
            order = np.argsort(-sims, kind="stable")
            for a_idx in order:
                anchor_id, anchor_title = anchor_meta[int(a_idx)]
                if anchor_id == node_id:
                    continue
                sim = max(0.0, float(sims[int(a_idx)]))
                if sim > 0.05:
                    nearest_anchors.append(
                        {
                            "id": anchor_id,
                            "title": anchor_title,
                            "similarity": round(sim, 3),
                        }
                    )
                if len(nearest_anchors) >= 3:
                    break

        attr_rows = (
            _extract_attr_rows(cat_idx, full, base, contributions, feature_names)
            if cat_idx is not None
            else []
        )

        explanations[node_id] = {
            "model_score": round(float(node_scores[i]), 4),
            "familiarity_score": round(float(node_familiarity[i]), 4),
            "serendipity_score": round(float(node_serendipity[i]), 4),
            "positive_kernel": round(float(node_pos_k[i]), 4),
            "negative_kernel": round(float(node_neg_k[i]), 4),
            "rating_contrast": round(float(node_contrast[i]), 4),
            "preference": [
                round(float(pref_x[i]), 4),
                round(float(pref_y[i]), 4),
            ],
            "nearest_anchors": nearest_anchors,
            "attributions": attr_rows,
        }

    return explanations, model_info


def compute_geodesic(snapshot, history, watchlist, source_id, target_id, steps=7):
    """Compute spherical linear interpolation (SLERP) waypoints across the embedding hypersphere."""
    index = get_snapshot_index(snapshot)
    steps = max(3, min(11, int(steps)))
    if not index.n or index.dim <= 0:
        return {"error": "Embeddings unavailable for geodesic interpolation"}

    by_id = index.by_id
    aliases = index.aliases

    watched_ids = {
        identity(m) if (m := match_catalog(row, by_id, aliases)) else identity(row)
        for row in (history or [])
    }
    watchlist_ids = {
        identity(m)
        if (m := match_catalog(row, by_id, aliases, index.media_agnostic_aliases))
        else identity(row)
        for row in (watchlist or [])
    }

    src_idx = index.id_to_index.get(source_id)
    dst_idx = index.id_to_index.get(target_id)
    if src_idx is None or dst_idx is None:
        return {"error": "Endpoint film not found in embedding snapshot"}
    if not index.valid_mask[src_idx] or not index.valid_mask[dst_idx]:
        return {"error": "Selected endpoint lacks an embedding vector"}

    src_item = index.items[src_idx]
    dst_item = index.items[dst_idx]
    v_a = index.vectors[src_idx].astype(np.float64)
    v_b = index.vectors[dst_idx].astype(np.float64)

    valid_indices = np.flatnonzero(index.valid_mask)
    matrix = index.vectors[valid_indices].astype(np.float64)

    dot = float(np.clip(np.dot(v_a, v_b), -1.0, 1.0))
    omega = float(np.arccos(dot))
    sin_omega = math.sin(omega)

    def _serialize(item, t_val, sim_arc, vec):
        key = identity(item)
        return {
            "id": key,
            "title": item.get("title") or item.get("movie") or "Untitled",
            "year": item.get("year") or item.get("p_year") or "",
            "director": item.get("director") or "",
            "genres": item.get("genres") or item.get("genre") or "",
            "poster": (
                f"https://image.tmdb.org/t/p/w500{item['poster_path']}"
                if not item.get("poster") and str(item.get("poster_path") or "").startswith("/")
                else (item.get("poster") or "")
            ),
            "tmdb_id": item.get("tmdb_id"),
            "is_tv": key.startswith("tv:"),
            "is_watched": key in watched_ids,
            "is_watchlist": key in watchlist_ids,
            "t": round(float(t_val), 3),
            "similarity_to_arc": round(float(sim_arc), 3),
            "cosine_source": round(max(0.0, float(np.dot(vec, v_a))), 3),
            "cosine_target": round(max(0.0, float(np.dot(vec, v_b))), 3),
        }

    used = {source_id, target_id}
    waypoints = [_serialize(src_item, 0.0, 1.0, v_a)]

    for k in range(1, steps - 1):
        t = k / (steps - 1)
        if sin_omega > 1e-4:
            v_t = (math.sin((1.0 - t) * omega) / sin_omega) * v_a + (
                math.sin(t * omega) / sin_omega
            ) * v_b
        else:
            v_t = (1.0 - t) * v_a + t * v_b
        norm = float(np.linalg.norm(v_t))
        if norm > 1e-8:
            v_t = v_t / norm

        sims = matrix @ v_t
        order = np.argsort(-sims, kind="stable")
        chosen = None
        for pos in order:
            cat_idx = int(valid_indices[int(pos)])
            cand_id = index.ids[cat_idx]
            if cand_id not in used:
                used.add(cand_id)
                chosen = (index.items[cat_idx], float(sims[int(pos)]), matrix[int(pos)])
                break
        if chosen is not None:
            waypoints.append(_serialize(chosen[0], t, chosen[1], chosen[2]))

    if target_id != source_id:
        waypoints.append(_serialize(dst_item, 1.0, 1.0, v_b))

    return {
        "source": source_id,
        "target": target_id,
        "cosine_similarity": round(max(-1.0, dot), 4),
        "angular_distance_deg": round(math.degrees(omega), 1),
        "waypoints": waypoints,
    }


def project_semaxis(snapshot, node_ids, x_neg, x_pos, y_neg, y_pos):
    """Project films onto custom semantic linear-probe axes defined by two pole pairs."""
    index = get_snapshot_index(snapshot)
    if not index.n or index.dim <= 0:
        return {"error": "Embeddings unavailable for SemAxis projection"}

    poles = {}
    for key_name, film_id in (("x_neg", x_neg), ("x_pos", x_pos), ("y_neg", y_neg), ("y_pos", y_pos)):
        idx = index.id_to_index.get(film_id)
        if idx is None or not index.valid_mask[idx]:
            return {"error": f"Pole '{key_name}' lacks an embedding vector"}
        poles[key_name] = (index.items[idx], index.vectors[idx].astype(np.float64))

    u_x = poles["x_pos"][1] - poles["x_neg"][1]
    u_y = poles["y_pos"][1] - poles["y_neg"][1]
    nx, ny = float(np.linalg.norm(u_x)), float(np.linalg.norm(u_y))
    if nx < 1e-8 or ny < 1e-8:
        return {"error": "Axis poles must be distinct films"}
    u_x /= nx
    u_y /= ny

    target_ids = list(node_ids) if node_ids else list(index.ids)
    valid_ids = []
    valid_cat_idx = []
    seen = set()
    for film_id in target_ids:
        if film_id in seen:
            continue
        idx = index.id_to_index.get(film_id)
        if idx is not None and index.valid_mask[idx]:
            seen.add(film_id)
            valid_ids.append(film_id)
            valid_cat_idx.append(idx)

    if not valid_ids:
        return {"error": "No valid embedded films to project"}

    sub_vecs = index.vectors[valid_cat_idx].astype(np.float64)
    axes = np.stack([u_x, u_y], axis=1)  # (D, 2)
    arr = sub_vecs @ axes  # (M, 2)

    center = arr.mean(axis=0)
    shifted = arr - center
    scale = np.maximum(np.max(np.abs(shifted), axis=0), 1e-6)
    normed = shifted / scale

    coords = {}
    raw_out = {}
    for pos, film_id in enumerate(valid_ids):
        coords[film_id] = [round(float(normed[pos, 0]), 4), round(float(normed[pos, 1]), 4)]
        raw_out[film_id] = [round(float(arr[pos, 0]), 4), round(float(arr[pos, 1]), 4)]

    return {
        "coords": coords,
        "raw_coords": raw_out,
        "axis_cosine": round(float(np.dot(u_x, u_y)), 3),
        "poles": {
            k: {"id": identity(item), "title": item.get("title") or "Untitled"}
            for k, (item, _) in poles.items()
        },
    }


def evaluate_counterfactual(snapshot, history, focus_id, muted_anchors=(), muted_features=()):
    """Counterfactually ablate watched anchors or feature groups and return exact score/rank deltas."""
    index = get_snapshot_index(snapshot)
    if not index.n:
        return {"error": "Catalog snapshot unavailable"}

    focus_idx = index.id_to_index.get(focus_id)
    if focus_idx is None:
        return {"error": "Focused film not found in snapshot"}

    by_id = index.by_id
    aliases = index.aliases
    watched_ids = {
        identity(m) if (m := match_catalog(row, by_id, aliases)) else identity(row)
        for row in (history or [])
    }

    base_ev = _evaluate_index(index, history, exclude_self=True)

    muted_anchor_set = {str(a) for a in (muted_anchors or ())}
    ablated_history = []
    for row in history or []:
        match = match_catalog(row, by_id, aliases)
        row_id = identity(match) if match else identity(row)
        if row_id not in muted_anchor_set:
            ablated_history.append(row)

    abl_ev = _evaluate_index(
        index, ablated_history, muted_features=muted_features, exclude_self=True
    )

    base_scores = base_ev["scores"]
    abl_scores = abl_ev["scores"]

    # Rank unwatched candidates (plus focus if watched) consistently before & after ablation
    ranked_pool = [
        (i, index.ids[i])
        for i in range(index.n)
        if index.ids[i] not in watched_ids or index.ids[i] == focus_id
    ]
    base_order = sorted(ranked_pool, key=lambda pair: (-round(float(base_scores[pair[0]]), 4), pair[1]))
    abl_order = sorted(ranked_pool, key=lambda pair: (-round(float(abl_scores[pair[0]]), 4), pair[1]))
    base_rank = {fid: rank + 1 for rank, (_, fid) in enumerate(base_order)}
    abl_rank = {fid: rank + 1 for rank, (_, fid) in enumerate(abl_order)}

    b_focus_score = round(float(base_scores[focus_idx]), 4)
    a_focus_score = round(float(abl_scores[focus_idx]), 4)
    focus_attrs = _extract_attr_rows(
        focus_idx,
        abl_ev["full"],
        abl_ev["base"],
        abl_ev["contributions"],
        abl_ev["feature_names"],
    )

    movers = []
    for cat_idx, fid in ranked_pool:
        if fid == focus_id:
            continue
        delta = round(float(abl_scores[cat_idx]), 4) - round(float(base_scores[cat_idx]), 4)
        if abs(delta) >= 1e-4:
            item = index.items[cat_idx]
            movers.append(
                {
                    "id": fid,
                    "title": item.get("title") or "Untitled",
                    "year": item.get("year") or "",
                    "delta_score": round(delta, 4),
                    "delta_rank": base_rank[fid] - abl_rank[fid],
                    "ablated_score": round(float(abl_scores[cat_idx]), 4),
                }
            )
    movers.sort(key=lambda m: (-abs(m["delta_score"]), m["id"]))

    return {
        "model": base_ev["model_info"],
        "muted_anchors": sorted(muted_anchor_set),
        "muted_features": sorted({str(f) for f in (muted_features or ())}),
        "focus": {
            "id": focus_id,
            "baseline_score": b_focus_score,
            "ablated_score": a_focus_score,
            "delta_score": round(a_focus_score - b_focus_score, 4),
            "baseline_rank": base_rank[focus_id],
            "ablated_rank": abl_rank[focus_id],
            "delta_rank": base_rank[focus_id] - abl_rank[focus_id],
            "attributions": focus_attrs,
        },
        "top_movers": movers[:6],
    }

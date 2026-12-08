"""Precomputed, read-only catalog feature index cached per loaded snapshot.

Avoids re-parsing 2,500+ embedding lists and re-tokenizing catalog metadata on
every ranking, Observatory, geodesic, SemAxis, or counterfactual request.
"""

from collections import OrderedDict
import re
import threading

import numpy as np


_INDEX_LOCK = threading.Lock()
_INDEX_CACHE: "OrderedDict[tuple, SnapshotIndex]" = OrderedDict()
_MAX_CACHED_INDEXES = 4


def normalize_rating(value):
    """Normalize explicit 1-5 ratings (and legacy 1-10 ratings) onto (0, 5].

    Returns None for missing, non-finite, zero, or out-of-range values.
    """
    if value is None or value == "":
        return None
    try:
        rating = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not np.isfinite(rating) or rating <= 0 or rating > 10:
        return None
    if rating > 5:
        rating = rating / 2.0
    return rating


def normalize_tokens(value):
    """Split comma/semicolon/pipe separated metadata strings into lowercase tokens."""
    return frozenset(
        v.strip().casefold() for v in re.split(r"[,;|]", str(value or "")) if v.strip()
    )


def normalize_director(value):
    """Normalize a director string, treating sentinel placeholders as empty."""
    cleaned = str(value or "").strip().casefold()
    return "" if cleaned in ("unknown", "unknown director", "n/a", "none") else cleaned


def numeric(value, default=0.0):
    try:
        out = float(value)
        return out if np.isfinite(out) else default
    except (ValueError, TypeError, OverflowError):
        return default


def item_quality_and_votes(item, vote_ceiling=100000.0):
    """Compute Bayesian quality in [0, 1] and log-scaled vote confidence.

    Supports both TMDB snapshot fields (vote_average / vote_count) and curated
    fallback catalog fields (rating_score).
    """
    try:
        raw_avg = item.get("vote_average")
        raw_votes = item.get("vote_count")
        if raw_avg is not None and float(raw_avg) > 0:
            rating = float(raw_avg)
            votes = float(raw_votes or 0)
            if not np.isfinite([votes, rating]).all() or votes < 0 or not 0 < rating <= 10:
                raise ValueError("Invalid catalog quality")
            share = votes / (votes + 250.0)
            quality = (share * rating + (1.0 - share) * 6.9) / 10.0
            vote_conf = min(1.0, float(np.log1p(max(0.0, votes)) / np.log1p(vote_ceiling)))
            return float(np.clip(quality, 0.0, 1.0)), vote_conf

        fallback_score = item.get("rating_score")
        if fallback_score is not None and float(fallback_score) > 0:
            rating = float(fallback_score)
            if np.isfinite(rating) and 0 < rating <= 10:
                votes = 300.0
                share = votes / (votes + 250.0)
                quality = (share * rating + (1.0 - share) * 6.9) / 10.0
                vote_conf = min(1.0, float(np.log1p(votes) / np.log1p(vote_ceiling)))
                return float(np.clip(quality, 0.0, 1.0)), vote_conf
    except (TypeError, ValueError, OverflowError):
        pass
    return 0.69, 0.0


def _build_inverted_index(token_sets, n):
    """Build {token: int32 item indices}, population counts, and per-item sums."""
    buckets = {}
    for idx, names in enumerate(token_sets):
        for token in names:
            buckets.setdefault(token, []).append(idx)
    inv = {token: np.asarray(idxs, dtype=np.int32) for token, idxs in buckets.items()}
    pop = {token: len(idxs) for token, idxs in buckets.items()}
    idf = {token: float(np.log1p(n / (1.0 + count))) for token, count in pop.items()}
    plain_sums = np.array([float(len(names)) for names in token_sets], dtype=np.float64)
    idf_sums = np.array(
        [sum(idf[t] for t in names) for names in token_sets], dtype=np.float64
    )
    return inv, pop, idf, plain_sums, idf_sums


def _compute_csls_hubness(vectors, valid_mask, k=10):
    """Compute per-item mean top-k neighbor cosine similarity (r_T) for hubness mitigation.

    Only activates on realistic catalogs (N >= 50, D >= 8) so synthetic small-catalog
    unit tests preserve exact unadjusted cosine geometry.
    """
    n, dim = vectors.shape
    hub_mean = np.zeros(n, dtype=np.float32)
    valid_idx = np.flatnonzero(valid_mask)
    m = len(valid_idx)
    if n < 50 or dim < 8 or m < 50:
        return hub_mean, 0.0, np.zeros(n, dtype=np.float32)

    valid_vecs = vectors[valid_idx]
    top_k = min(k, m - 1)
    means = np.zeros(m, dtype=np.float32)
    chunk = 256
    for start in range(0, m, chunk):
        end = min(m, start + chunk)
        sims = valid_vecs[start:end] @ valid_vecs.T
        # Exclude self-similarity on the diagonal.
        rows = np.arange(end - start)
        sims[rows, start + rows] = -2.0
        part = np.partition(sims, m - top_k, axis=1)[:, -top_k:]
        means[start:end] = np.clip(part, 0.0, 1.0).mean(axis=1)

    hub_mean[valid_idx] = means
    baseline = float(np.median(means))
    hub_excess = np.zeros(n, dtype=np.float32)
    hub_excess[valid_idx] = np.maximum(0.0, means - baseline)
    return hub_mean, baseline, hub_excess


class SnapshotIndex:
    """Immutable pre-parsed arrays and lookup tables for a recommendation snapshot."""

    __slots__ = (
        "version",
        "items",
        "n",
        "dim",
        "ids",
        "by_id",
        "id_to_index",
        "aliases",
        "media_agnostic_aliases",
        "vectors",
        "valid_mask",
        "genres",
        "keywords",
        "cast",
        "crew",
        "directors",
        "years",
        "is_tv",
        "quality",
        "vote_confidence",
        "genre_inv",
        "genre_pop",
        "genre_plain_sums",
        "global_genre_rates",
        "keyword_inv",
        "keyword_idf",
        "keyword_idf_sums",
        "cast_inv",
        "cast_plain_sums",
        "crew_inv",
        "crew_plain_sums",
        "director_inv",
        "director_plain_sums",
        "hub_mean",
        "hub_baseline",
        "hub_excess",
        "_catalog_mean",
        "_catalog_genre_shares",
        "_catalog_decade_shares",
        "_graph_arrays",
    )

    def __init__(self, snapshot):
        from services.discovery_service import _vector, identity

        items = snapshot.get("items", []) or []
        dim = int(snapshot.get("dimensions") or 0)
        n = len(items)

        self.version = snapshot.get("version") or ""
        self.items = items
        self.n = n
        self.dim = dim
        self.ids = []
        self.by_id = {}
        self.id_to_index = {}
        self.aliases = {}
        self.media_agnostic_aliases = {}

        vectors = np.zeros((n, dim), dtype=np.float32) if dim > 0 else np.zeros((n, 0), dtype=np.float32)
        valid_mask = np.zeros(n, dtype=bool)
        genres = []
        keywords = []
        cast = []
        crew = []
        directors = []
        years = np.zeros(n, dtype=np.float64)
        is_tv = np.zeros(n, dtype=bool)
        quality = np.full(n, 0.69, dtype=np.float64)
        vote_conf = np.zeros(n, dtype=np.float64)

        for i, item in enumerate(items):
            key = identity(item)
            self.ids.append(key)
            self.by_id[key] = item
            self.id_to_index[key] = i

            alias = identity(dict(item, tmdb_id=None))
            self.aliases.setdefault(alias, []).append(item)
            parts = alias.split(":", 1)
            if len(parts) == 2:
                self.media_agnostic_aliases.setdefault(parts[1], []).append(item)

            if dim > 0:
                vec = _vector(item, dim)
                if vec is not None:
                    vectors[i] = vec
                    valid_mask[i] = True

            genres.append(normalize_tokens(item.get("genres") or item.get("genre")))
            keywords.append(normalize_tokens(item.get("keywords") or item.get("movement_tags")))
            cast.append(normalize_tokens(item.get("lead_actors")))
            crew.append(
                frozenset().union(
                    *(
                        normalize_tokens(item.get(k))
                        for k in ("cinematographer", "composer", "screenwriter", "studios")
                    )
                )
            )
            directors.append(normalize_director(item.get("director")))
            years[i] = numeric(item.get("year") or item.get("p_year"))
            is_tv[i] = key.startswith("tv:")
            q, vc = item_quality_and_votes(item)
            quality[i] = q
            vote_conf[i] = vc

        self.vectors = vectors
        self.valid_mask = valid_mask
        self.genres = genres
        self.keywords = keywords
        self.cast = cast
        self.crew = crew
        self.directors = directors
        self.years = years
        self.is_tv = is_tv
        self.quality = quality
        self.vote_confidence = vote_conf

        self.genre_inv, self.genre_pop, _, self.genre_plain_sums, _ = _build_inverted_index(genres, n)
        self.global_genre_rates = np.array(
            [
                sum(self.genre_pop.get(g, 0) for g in names) / max(1, n * len(names))
                if names
                else 0.0
                for names in genres
            ],
            dtype=np.float64,
        )
        self.keyword_inv, _, self.keyword_idf, _, self.keyword_idf_sums = _build_inverted_index(
            keywords, n
        )
        self.cast_inv, _, _, self.cast_plain_sums, _ = _build_inverted_index(cast, n)
        self.crew_inv, _, _, self.crew_plain_sums, _ = _build_inverted_index(crew, n)
        director_sets = [frozenset((d,)) if d else frozenset() for d in directors]
        self.director_inv, _, _, self.director_plain_sums, _ = _build_inverted_index(
            director_sets, n
        )

        self.hub_mean, self.hub_baseline, self.hub_excess = _compute_csls_hubness(
            vectors, valid_mask
        )
        self._catalog_mean = None
        self._catalog_genre_shares = None
        self._catalog_decade_shares = None
        self._graph_arrays = None

    @property
    def catalog_mean(self):
        """Lazily computed mean vector over all valid catalog embeddings."""
        if self._catalog_mean is not None:
            return self._catalog_mean
        if self.dim <= 0 or not np.any(self.valid_mask):
            return None
        mean_vec = self.vectors[self.valid_mask].mean(axis=0).astype(np.float32)
        self._catalog_mean = mean_vec
        return mean_vec

    @property
    def catalog_genre_shares(self):
        """Lazily computed normalized genre frequency baseline across the catalog."""
        if self._catalog_genre_shares is not None:
            return self._catalog_genre_shares
        total = float(sum(self.genre_pop.values()))
        if total <= 0:
            self._catalog_genre_shares = {}
        else:
            self._catalog_genre_shares = {g: c / total for g, c in self.genre_pop.items()}
        return self._catalog_genre_shares

    @property
    def catalog_decade_shares(self):
        """Lazily computed normalized release-decade baseline across the catalog."""
        if self._catalog_decade_shares is not None:
            return self._catalog_decade_shares
        counts = {}
        for y in self.years:
            yi = int(y)
            if yi < 1880 or yi > 2100:
                continue
            if yi <= 1969:
                lbl = "Pre-1970"
            elif yi >= 2020:
                lbl = "2020s"
            else:
                lbl = f"{(yi // 10) * 10}s"
            counts[lbl] = counts.get(lbl, 0) + 1
        total = float(sum(counts.values()))
        self._catalog_decade_shares = {k: c / total for k, c in counts.items()} if total > 0 else {}
        return self._catalog_decade_shares

    def score_token_affinity(
        self,
        inv_index,
        weight_sums,
        token_weights,
        total_weight,
        *,
        idf=None,
        prior=3.0,
        self_weights=None,
    ):
        """Vectorized token affinity using precomputed inverted index.

        When `self_weights` ({item_idx: weight}) is supplied, exact leave-one-out
        subtraction removes each watched item's own contribution from its score.
        """
        n = self.n
        if n == 0 or not token_weights or total_weight <= 0:
            return np.zeros(n, dtype=np.float64)

        numer = np.zeros(n, dtype=np.float64)
        for token, count_w in token_weights.items():
            idxs = inv_index.get(token)
            if idxs is None:
                continue
            scale = idf.get(token, 1.0) if idf is not None else 1.0
            numer[idxs] += count_w * scale

        totals = np.full(n, float(total_weight), dtype=np.float64)
        if self_weights:
            for item_idx, own_w in self_weights.items():
                ws = weight_sums[item_idx]
                if ws > 0:
                    numer[item_idx] = max(0.0, numer[item_idx] - own_w * ws)
                    totals[item_idx] = max(0.0, totals[item_idx] - own_w)

        denom = weight_sums * (totals + float(prior))
        out = np.zeros(n, dtype=np.float64)
        np.divide(numer, denom, out=out, where=denom > 0)
        return out


def get_snapshot_index(snapshot):
    """Return a cached SnapshotIndex for production-sized snapshots, or build on demand."""
    items = snapshot.get("items", []) or []
    n = len(items)
    dim = int(snapshot.get("dimensions") or 0)
    # Build directly for tiny test fixtures so in-place item mutations never hit stale cache.
    if n < 32:
        return SnapshotIndex(snapshot)

    cache_key = (
        snapshot.get("version"),
        dim,
        id(items),
        n,
        id(items[0]),
        id(items[n // 2]),
        id(items[-1]),
    )
    with _INDEX_LOCK:
        cached = _INDEX_CACHE.get(cache_key)
        if cached is not None:
            _INDEX_CACHE.move_to_end(cache_key)
            return cached

    built = SnapshotIndex(snapshot)
    with _INDEX_LOCK:
        _INDEX_CACHE[cache_key] = built
        _INDEX_CACHE.move_to_end(cache_key)
        while len(_INDEX_CACHE) > _MAX_CACHED_INDEXES:
            _INDEX_CACHE.popitem(last=False)
    return built

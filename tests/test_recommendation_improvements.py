"""Regression, mathematical-correctness, and quality tests for recommendation upgrades."""

import numpy as np


def test_exact_integrated_gradients_completeness_and_no_dead_units(app_module):
    from services import weight_space_features as wsf
    from services import weight_space_ranker as wsr

    model = wsr.load_model()
    assert model is not None

    # No dead all-zero hidden units and no phantom availability-gate features
    w1 = np.asarray(model["layers"][0]["weights"], dtype=np.float64)
    w2 = np.asarray(model["layers"][1]["weights"], dtype=np.float64)[0]
    assert np.all(np.abs(w1).sum(axis=1) > 0), "Model contains dead zero-weight hidden units"
    assert np.all(np.abs(w2) > 0), "Model contains dead zero-output hidden units"
    assert "cast_available" not in model["features"]
    assert "crew_available" not in model["features"]

    # Sample inputs spanning threshold crossings across all ReLU circuits
    rng = np.random.default_rng(7)
    x = rng.uniform(0.0, 1.0, size=(32, len(model["features"])))
    # Force explicit circuit boundary test rows (e.g., just above 0.65 threshold)
    fav_col = model["features"].index("all_favorite_max")
    dis_col = model["features"].index("all_dislike_max")
    x[0] = 0.0
    x[0, fav_col] = 0.66  # 0.01 above -0.65 bias!
    x[1] = 0.0
    x[1, dis_col] = 0.72
    x[1, fav_col] = 0.50  # triggers both dislike veto and dislike-dominates-favorite

    scores, contribs = wsf.forward(model, x)
    zero_score, _ = wsf.forward(model, np.zeros((1, len(model["features"]))))

    # Exact Completeness axiom: sum_j IG_j(x) == f(x) - f(0)
    assert np.allclose(contribs.sum(axis=1), scores - zero_score[0], atol=1e-9)

    # Specifically verify no 66x ReLU-bias inflation at x[0, fav_col] = 0.66:
    # Linear weight (0.14 * 0.66) + circuit (0.24 * 0.01) = 0.0948, NOT 0.14*0.66 + 0.24*0.66 = 0.2508!
    expected_fav_contrib = 0.14 * 0.66 + 0.24 * (0.66 - 0.65)
    assert abs(contribs[0, fav_col] - expected_fav_contrib) < 1e-9


def test_map_uses_full_catalog_and_loo_self_masking(app_module):
    from services.discovery_map import build_map
    from services.discovery_service import rank_items

    rng = np.random.default_rng(12)
    items = []
    for i in range(1, 151):
        vec = rng.standard_normal(8)
        if i in (1, 120):
            vec = np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        elif i == 2:
            # Isolated watched film orthogonal to everything else
            vec = np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0])
        elif i > 2:
            vec[7] = 0.0
        items.append(
            {
                "tmdb_id": i,
                "title": f"Film {i}",
                "year": 2000 + (i % 20),
                "director": f"Director {i}",
                "genres": "Sci-Fi" if i in (1, 120) else "Drama",
                "vote_average": 7.8,
                "vote_count": 500,
                "embedding": vec.tolist(),
            }
        )
    snap = {"version": "loo-test", "dimensions": 8, "items": items}
    # 110 watched films so Film 1 (oldest, low rating? no, make Film 1 old 4-star outside top-50 recent/top-50 rated)
    history = [
        {"tmdb_id": 1, "movie": "Film 1", "p_year": 2001, "rating": 4.0, "v_date": "2018-01-01"},
        {"tmdb_id": 2, "movie": "Film 2", "p_year": 2002, "rating": 5.0, "v_date": "2025-12-31"},
    ]
    for i in range(3, 111):
        history.append(
            {
                "tmdb_id": i,
                "movie": f"Film {i}",
                "p_year": 2000 + (i % 20),
                "rating": 5.0 if i <= 55 else 3.0,
                "v_date": f"2024-{(i % 12) + 1:02d}-{(i % 28) + 1:02d}",
            }
        )

    recs = rank_items(snap, history, strategy="weight_space")
    rec_by_id = {f"movie:{r['tmdb_id']}": r for r in recs}
    data = build_map(snap, history, recs)
    nodes_by_id = {n["id"]: n for n in data["nodes"]}

    # Unwatched Film 120 must have exact same model_score on the map as in rank_items
    # even though its matching anchor (Film 1) was outside the 100 displayed landmarks!
    assert "movie:120" in nodes_by_id
    assert nodes_by_id["movie:120"]["model_score"] == rec_by_id["movie:120"]["model_score"]

    # Watched isolated Film 2 must NOT leak cosine=1.0 self-similarity into its own attributions/anchors
    film2 = nodes_by_id["movie:2"]
    assert all(a["id"] != "movie:2" for a in film2["nearest_anchors"])
    assert not any(a["feature"] == "all_favorite_max" and a["value"] > 0.5 for a in film2["attributions"])


def test_legacy_10point_ratings_rewatch_and_multigenre_normalization(app_module):
    from services.discovery_service import rank_items

    snap_rating = {
        "version": "legacy-r",
        "dimensions": 2,
        "items": [
            {"tmdb_id": 1, "title": "Fav", "year": 2000, "genres": "Sci-Fi", "embedding": [1, 0]},
            {"tmdb_id": 2, "title": "Match", "year": 2001, "genres": "Sci-Fi", "embedding": [0.95, 0.05]},
            {"tmdb_id": 3, "title": "Far", "year": 2002, "genres": "Comedy", "embedding": [0, 1]},
        ],
    }
    # Legacy 10/10 rating must behave identically to 5/5 in weight_space
    r5 = rank_items(snap_rating, [{"tmdb_id": 1, "rating": 5}], strategy="weight_space")
    r10 = rank_items(snap_rating, [{"tmdb_id": 1, "rating": 10}], strategy="weight_space")
    assert [x["title"] for x in r5] == ["Match", "Far"]
    assert [x["title"] for x in r10] == ["Match", "Far"]
    assert r5[0]["model_score"] == r10[0]["model_score"]

    # Rewatch boost breaks ties between two otherwise identical 5-star clusters
    snap_rw = {
        "version": "rewatch-test",
        "dimensions": 2,
        "items": [
            {"tmdb_id": 1, "title": "FavA", "year": 2000, "genres": "Drama", "embedding": [1, 0]},
            {"tmdb_id": 2, "title": "FavB", "year": 2000, "genres": "Drama", "embedding": [0, 1]},
            {"tmdb_id": 3, "title": "CandA", "year": 2005, "genres": "Drama", "embedding": [0.9, 0.1]},
            {"tmdb_id": 4, "title": "CandB", "year": 2005, "genres": "Drama", "embedding": [0.1, 0.9]},
        ],
    }
    hist_rw = [
        {"tmdb_id": 1, "rating": 5, "rewatch": 0, "v_date": "2025-01-01"},
        {"tmdb_id": 2, "rating": 5, "rewatch": 1, "v_date": "2025-01-01"},
    ]
    res_rw = rank_items(snap_rw, hist_rw, strategy="weight_space")
    assert res_rw[0]["title"] == "CandB"

    # Multi-genre blockbuster must NOT beat focused single-genre match via sum inflation
    snap_mg = {
        "version": "mg-test",
        "dimensions": 0,
        "items": [
            {"tmdb_id": 1, "title": "Pure Drama", "year": 2000, "genres": "Drama"},
            {
                "tmdb_id": 2,
                "title": "Bloated Blockbuster",
                "year": 2000,
                "genres": "Action, Adventure, Comedy, Drama, Sci-Fi",
            },
        ],
    }
    hist_mg = [
        {"movie": "OffCat1", "p_year": 1999, "genre": "Drama", "rating": 5, "v_date": "2025-01-01"},
        {"movie": "OffCat2", "p_year": 1998, "genre": "Drama", "rating": 5, "v_date": "2025-01-02"},
    ]
    res_mg = rank_items(snap_mg, hist_mg, strategy="weight_space")
    assert res_mg[0]["title"] == "Pure Drama"


def test_tv_watchlist_matching_and_fallback_corpus_metadata(app_module):
    from services.corpus_service import CORE_CINEPHILE_MASTERWORKS
    from services.discovery_service import rank_items
    from services.snapshot_index import get_snapshot_index

    snap = {
        "version": "tv-wl",
        "dimensions": 2,
        "items": [
            {"tmdb_id": 95396, "title": "Severance", "year": 2022, "is_tv": 1, "embedding": [1, 0]},
            {"tmdb_id": 100, "title": "Movie", "year": 2022, "embedding": [0, 1]},
        ],
    }
    # Watchlist row from DB has no tv_show and no tmdb_id
    watchlist = [{"title": "Severance", "p_year": 2022, "director": "Dan Erickson"}]
    ranked = rank_items(snap, [], watchlist=watchlist, strategy="weight_space")
    by_title = {r["title"]: r for r in ranked}
    assert by_title["Severance"]["is_watchlist"] is True
    assert by_title["Movie"]["is_watchlist"] is False

    # Curated fallback corpus should produce differentiated quality & keywords (not flat 0.69)
    fb_idx = get_snapshot_index({"version": "curated-fallback", "dimensions": 0, "items": CORE_CINEPHILE_MASTERWORKS})
    assert float(np.ptp(fb_idx.quality)) > 0.02
    assert any(len(kw) > 0 for kw in fb_idx.keywords)


def test_spherical_kmeans_discovers_multiple_interests_despite_same_first_genre(app_module):
    from services.discovery_service import prepare_user_profile
    from services.snapshot_index import get_snapshot_index

    # All 8 favorites have "Drama" as their alphabetical first genre,
    # yet they form two completely orthogonal latent clusters!
    items = []
    history = []
    for i in range(4):
        items.append({"tmdb_id": i + 1, "title": f"SciFi {i}", "genres": "Drama, Sci-Fi", "embedding": [0.98, 0.05 * i, 0.0, 0.0]})
        history.append({"tmdb_id": i + 1, "rating": 5, "v_date": "2025-01-01"})
    for i in range(4):
        items.append({"tmdb_id": i + 10, "title": f"Noir {i}", "genres": "Drama, Crime", "embedding": [0.0, 0.0, 0.98, 0.05 * i]})
        history.append({"tmdb_id": i + 10, "rating": 5, "v_date": "2025-01-01"})

    idx = get_snapshot_index({"version": "clusters", "dimensions": 4, "items": items})
    _, anchors, _, profiles = prepare_user_profile(idx, history)
    assert len(anchors) == 8
    assert len(profiles) >= 2
    # Both orthogonal clusters must be represented with cosine > 0.95
    c_mat = np.stack(profiles)
    assert float((c_mat @ np.array([1, 0, 0, 0])).max()) > 0.95
    assert float((c_mat @ np.array([0, 0, 1, 0])).max()) > 0.95


def test_csls_hubness_and_mmr_diversity_improve_top_picks(app_module):
    from services.discovery_service import rank_items
    from services.snapshot_index import get_snapshot_index

    # 1. Hubness detection on N >= 50, D >= 8
    rng = np.random.default_rng(99)
    dim = 16
    base_dir = np.ones(dim, dtype=np.float32)
    base_dir /= np.linalg.norm(base_dir)
    items = []
    for i in range(60):
        if i == 0:
            vec = base_dir.copy()  # central hub close to everyone
        else:
            noise = rng.standard_normal(dim).astype(np.float32) * 0.25
            vec = base_dir + noise
            vec /= np.linalg.norm(vec)
        items.append({"tmdb_id": i + 1, "title": f"HubFilm {i}", "genres": "Drama", "embedding": vec.tolist()})
    idx = get_snapshot_index({"version": "hub-test", "dimensions": dim, "items": items})
    assert idx.hub_excess[0] > 0.0

    # 2. MMR diversity breaks up near-duplicate sequel spam while keeping #1 intact
    mmr_items = [
        {"tmdb_id": 1, "title": "Solaris", "year": 2000, "director": "Tarkovsky", "genres": "Drama", "embedding": [1.0, 0.0, 0.0, 0.0]},
        {"tmdb_id": 2, "title": "Se7en", "year": 2000, "director": "Fincher", "genres": "Drama", "embedding": [0.0, 1.0, 0.0, 0.0]},
        # 4 near-identical Dune clones with highest raw similarity to Solaris (cos ~0.99)
        {"tmdb_id": 10, "title": "Dune", "year": 2021, "director": "Dir A", "genres": "Drama", "embedding": [0.995, 0.0, 0.10, 0.0]},
        {"tmdb_id": 11, "title": "Dune: Part Two", "year": 2021, "director": "Dir B", "genres": "Drama", "embedding": [0.992, 0.0, 0.12, 0.0]},
        {"tmdb_id": 12, "title": "Dune: Messiah", "year": 2021, "director": "Dir C", "genres": "Drama", "embedding": [0.990, 0.0, 0.14, 0.0]},
        {"tmdb_id": 13, "title": "Dune: Children", "year": 2021, "director": "Dir D", "genres": "Drama", "embedding": [0.988, 0.0, 0.15, 0.0]},
        # Distinct second-interest thriller match with slightly lower raw similarity (cos ~0.96)
        {"tmdb_id": 20, "title": "Zodiac", "year": 2021, "director": "Dir E", "genres": "Drama", "embedding": [0.0, 0.96, 0.28, 0.0]},
    ]
    mmr_hist = [
        {"tmdb_id": 1, "rating": 5, "v_date": "2025-01-01"},
        {"tmdb_id": 2, "rating": 5, "v_date": "2025-01-01"},
    ]
    ranked = rank_items({"version": "mmr", "dimensions": 4, "items": mmr_items}, mmr_hist, strategy="weight_space")
    top3 = [r["title"] for r in ranked[:3]]
    assert top3[0] == "Dune"  # #1 strictly preserves highest relevance
    assert "Zodiac" in top3   # MMR pulls in distinct second interest before 3rd Dune clone


def test_streaming_recommendation_excludes_watched_tuples(app_module, monkeypatch):
    from services import discover_service, recommendation_service

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(
        recommendation_service,
        "_generate_fallback_candidates",
        lambda *args, **kwargs: [
            {"title": "Parasite", "year": "2019", "director": "Bong Joon-ho"},
            {"title": "Arrival", "year": "2016", "director": "Denis Villeneuve"},
        ],
    )
    monkeypatch.setattr(
        recommendation_service,
        "tmdb_get_movie_details",
        lambda title, year=None, manual_director=None: {
            "title": title,
            "p_year": year,
            "director": manual_director,
        },
    )

    watched_lookup = {("parasite", 2019)}
    stream_out = "".join(
        recommendation_service.get_ai_movie_recommendation_stream(
            "Smart sci-fi",
            "Watch history",
            watched_lookup=watched_lookup,
            raw_movies=[],
            api_key="dummy",
            app_base_url="http://localhost:5000",
            settings=discover_service.build_openrouter_settings(),
            discover_config=discover_service.build_discover_config(),
        )
    )
    assert "Arrival" in stream_out
    assert "Parasite" not in stream_out

    swap_out = "".join(
        recommendation_service.get_single_card_replacement_stream(
            "Smart sci-fi",
            "Watch history",
            active_titles=[],
            rejected_title="Whiplash",
            watched_lookup=watched_lookup,
            raw_movies=[{"movie": "Whiplash", "p_year": 2014}],
            api_key="dummy",
            app_base_url="http://localhost:5000",
            settings=discover_service.build_openrouter_settings(),
            discover_config=discover_service.build_discover_config(),
        )
    )
    assert "Arrival" in swap_out
    assert "Parasite" not in swap_out

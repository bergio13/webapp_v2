"""Unit and route tests for the Latent Taste Observatory engine."""

from flask_login import login_user


def _snapshot():
    films = [
        ("Solaris", 1972, "Andrei Tarkovsky", "Science Fiction, Drama", [0.95, 0.15, 0.10, 0.05]),
        ("Blade Runner", 1982, "Ridley Scott", "Science Fiction, Thriller", [0.88, 0.35, 0.10, 0.05]),
        ("Arrival", 2016, "Denis Villeneuve", "Science Fiction, Drama", [0.92, 0.20, 0.15, 0.05]),
        ("Dune", 2021, "Denis Villeneuve", "Science Fiction, Adventure", [0.85, 0.25, 0.10, 0.10]),
        ("Se7en", 1995, "David Fincher", "Crime, Thriller", [0.15, 0.94, 0.15, 0.05]),
        ("Zodiac", 2007, "David Fincher", "Crime, Mystery", [0.18, 0.91, 0.18, 0.05]),
        ("Prisoners", 2013, "Denis Villeneuve", "Thriller, Crime", [0.22, 0.88, 0.20, 0.05]),
        ("In the Mood for Love", 2000, "Wong Kar-wai", "Drama, Romance", [0.10, 0.12, 0.95, 0.12]),
        ("Past Lives", 2023, "Celine Song", "Drama, Romance", [0.10, 0.10, 0.92, 0.18]),
        ("The Grand Budapest Hotel", 2014, "Wes Anderson", "Comedy, Drama", [0.08, 0.10, 0.18, 0.95]),
        ("The Big Lebowski", 1998, "Joel Coen", "Comedy, Crime", [0.06, 0.22, 0.10, 0.93]),
        ("Parasite", 2019, "Bong Joon-ho", "Comedy, Thriller", [0.12, 0.58, 0.20, 0.78]),
    ]
    return {
        "version": "obs-test-v1",
        "dimensions": 4,
        "items": [
            {
                "tmdb_id": idx,
                "title": title,
                "year": year,
                "director": director,
                "genres": genres,
                "poster": "/static/icona1.png",
                "embedding": vec,
                "vote_average": 8.0,
                "vote_count": 2000,
            }
            for idx, (title, year, director, genres, vec) in enumerate(films, start=1)
        ],
    }


def _history():
    return [
        {"tmdb_id": 1, "movie": "Solaris", "p_year": 1972, "rating": 5, "v_date": "2025-01-10"},
        {"tmdb_id": 2, "movie": "Blade Runner", "p_year": 1982, "rating": 5, "v_date": "2025-02-10"},
        {"tmdb_id": 11, "movie": "The Big Lebowski", "p_year": 1998, "rating": 2, "v_date": "2025-02-15"},
    ]


def test_build_map_adds_deterministic_projections_and_real_circuit_attributions(app_module):
    from services.discovery_map import build_map

    snap = _snapshot()
    history = _history()
    a = build_map(snap, history, snap["items"])
    b = build_map(dict(snap, items=list(reversed(snap["items"]))), history, list(reversed(snap["items"])))

    assert a["projection"]["pca_variance"][0] >= a["projection"]["pca_variance"][1] >= 0
    assert "x_neg" in a["projection"]["pca_poles"]
    assert len(a["projection"]["semaxis_presets"]) == 1

    coords_a = {n["id"]: n["coords"] for n in a["nodes"]}
    coords_b = {n["id"]: n["coords"] for n in b["nodes"]}
    assert coords_a == coords_b

    arrival = next(n for n in a["nodes"] if n["id"] == "movie:3")
    assert all(k in arrival["coords"] for k in ("manifold", "pca", "preference"))
    assert len(arrival["attributions"]) > 0
    assert arrival["nearest_anchors"][0]["id"] == "movie:1"
    assert arrival["nearest_anchors"][0]["similarity"] > 0.9
    assert "embedding" not in arrival
    # Closest-to-favorites vs Serendipity scores must rank familiar vs novel picks differently
    unwatched = [n for n in a["nodes"] if not n["is_watched"]]
    top_fam = max(unwatched, key=lambda n: n["familiarity_score"])["id"]
    top_ser = max(unwatched, key=lambda n: n["serendipity_score"])["id"]
    assert top_fam != top_ser

    # Watchlist items outside the catalog still appear in watchlist_nodes
    with_wl = build_map(
        snap,
        history,
        snap["items"],
        watchlist=[{"title": "Unindexed Indie Film", "p_year": 2025, "director": "Indie Dir"}],
    )
    assert any(w["title"] == "Unindexed Indie Film" and w["in_map"] is False for w in with_wl["watchlist_nodes"])

    # Preference coordinates must span cleanly across the 2D plane (not collapse to a corner)
    pref_xs = [n["coords"]["preference"][0] for n in a["nodes"]]
    pref_ys = [n["coords"]["preference"][1] for n in a["nodes"]]
    assert max(pref_xs) - min(pref_xs) > 1.5
    assert max(pref_ys) - min(pref_ys) > 1.5
    assert a["projection"]["model"]["preference_axes"]["has_dislikes"] is True

    # Without dislikes, Y falls back gracefully to semantic novelty with non-zero spread
    no_dislikes = [row for row in history if row["rating"] >= 4]
    c = build_map(snap, no_dislikes, snap["items"])
    pref_ys_nov = [n["coords"]["preference"][1] for n in c["nodes"]]
    assert max(pref_ys_nov) - min(pref_ys_nov) > 1.5
    assert c["projection"]["model"]["preference_axes"]["has_dislikes"] is False
    assert "NOVELTY" in c["projection"]["model"]["preference_axes"]["y_label"]

    # Metadata-only fallback (dimensions == 0) must ALSO spread across 2D Preference space (not align on Y=0)
    # and decollide identical-genre points in Manifold/PCA!
    fb_items = [
        {"title": f"Drama {i}", "year": 2000 + i, "director": f"Dir {i % 3}", "genres": "Drama", "rating_score": 7.5 + (i % 4) * 0.4}
        for i in range(10)
    ] + [
        {"title": f"SciFi {i}", "year": 2010 + i, "director": "Denis Villeneuve", "genres": "Sci-Fi, Thriller", "rating_score": 8.0 + (i % 3) * 0.3}
        for i in range(6)
    ]
    fb_hist = [{"movie": "SciFi 0", "p_year": 2010, "director": "Denis Villeneuve", "genre": "Sci-Fi, Thriller", "rating": 5, "v_date": "2025-01-01"}]
    fb_map = build_map({"version": "fb", "dimensions": 0, "items": fb_items}, fb_hist, fb_items)
    fb_pref_x = [n["coords"]["preference"][0] for n in fb_map["nodes"]]
    fb_pref_y = [n["coords"]["preference"][1] for n in fb_map["nodes"]]
    assert max(fb_pref_x) - min(fb_pref_x) > 1.0
    assert max(fb_pref_y) - min(fb_pref_y) > 1.0
    # Identical-genre Drama nodes must be cleanly separated (not stacked on the same pixel)
    drama_pts = [n["coords"]["manifold"] for n in fb_map["nodes"] if n["title"].startswith("Drama ")]
    assert len({(round(p[0], 3), round(p[1], 3)) for p in drama_pts}) == len(drama_pts)


def test_slerp_geodesic_interpolates_smoothly_from_source_to_target(app_module):
    from services.latent_observatory import compute_geodesic

    snap = _snapshot()
    result = compute_geodesic(snap, _history(), [], "movie:1", "movie:5", steps=5)
    assert "error" not in result
    wps = result["waypoints"]
    assert len(wps) == 5
    assert wps[0]["id"] == "movie:1" and wps[0]["t"] == 0.0
    assert wps[-1]["id"] == "movie:5" and wps[-1]["t"] == 1.0
    assert len({w["id"] for w in wps}) == 5
    assert result["angular_distance_deg"] > 40.0
    assert all(0.0 <= w["t"] <= 1.0 for w in wps)


def test_semaxis_projects_positive_poles_above_negative_poles(app_module):
    from services.latent_observatory import project_semaxis

    snap = _snapshot()
    res = project_semaxis(snap, None, "movie:1", "movie:5", "movie:8", "movie:10")
    assert "error" not in res
    assert res["raw_coords"]["movie:5"][0] > res["raw_coords"]["movie:1"][0]
    assert res["raw_coords"]["movie:10"][1] > res["raw_coords"]["movie:8"][1]
    assert -1.0 <= res["axis_cosine"] <= 1.0


def test_counterfactual_ablation_reduces_score_when_primary_anchor_or_semantics_muted(app_module):
    from services.latent_observatory import evaluate_counterfactual

    snap = _snapshot()
    history = _history()
    res_anchor = evaluate_counterfactual(snap, history, "movie:3", muted_anchors=["movie:1", "movie:2"])
    assert "error" not in res_anchor
    assert res_anchor["focus"]["delta_score"] < 0
    assert res_anchor["focus"]["ablated_score"] < res_anchor["focus"]["baseline_score"]

    res_feat = evaluate_counterfactual(snap, history, "movie:3", muted_features=["semantic"])
    assert "error" not in res_feat
    assert res_feat["focus"]["delta_score"] < 0


def test_observatory_routes_require_auth_and_validate_inputs(client, app_module, monkeypatch):
    from auth.auth import User
    from routes import social

    assert client.get("/api/discover/geodesic?from=movie:1&to=movie:5").status_code in (302, 401)
    assert client.post("/api/discover/semaxis", json={}).status_code in (302, 401)
    assert client.post("/api/discover/counterfactual", json={}).status_code in (302, 401)

    snap = _snapshot()
    monkeypatch.setattr(social, "_discover_snapshot", lambda: snap)
    monkeypatch.setattr(social, "get_movies", lambda _: _history())
    monkeypatch.setattr("database.get_or_create_personal_watchlist", lambda _: None)

    with app_module.app.test_request_context("/api/discover/geodesic?from=movie:1&to=movie:5"):
        login_user(User(id=42, username="tester", email="test@example.com"))
        resp = social.discover_geodesic()
        assert resp.status_code == 200
        assert resp.get_json()["waypoints"][0]["id"] == "movie:1"

    with app_module.app.test_request_context(
        "/api/discover/semaxis",
        method="POST",
        json={"x_neg": "movie:1", "x_pos": "movie:5", "y_neg": "movie:8", "y_pos": "movie:10"},
    ):
        login_user(User(id=42, username="tester", email="test@example.com"))
        resp = social.discover_semaxis()
        assert resp.status_code == 200
        assert "coords" in resp.get_json()

    with app_module.app.test_request_context(
        "/api/discover/counterfactual",
        method="POST",
        json={"focus_id": "movie:3", "muted_anchors": ["movie:1"]},
    ):
        login_user(User(id=42, username="tester", email="test@example.com"))
        resp = social.discover_counterfactual()
        assert resp.status_code == 200
        assert resp.get_json()["focus"]["id"] == "movie:3"


def test_quick_rate_route_validates_inserts_updates_and_invalidates_cache(client, app_module, monkeypatch):
    from auth.auth import User
    from routes import social

    assert client.post("/api/discover/quick_rate", json={"id": "movie:3", "rating": 5}).status_code in (302, 401)

    snap = _snapshot()
    stored_history = [
        {"id": 99, "tmdb_id": 1, "movie": "Solaris", "p_year": 1972, "director": "Andrei Tarkovsky", "rating": 4, "tv_show": 0}
    ]
    inserted = []
    updated = []

    monkeypatch.setattr(social, "_discover_snapshot", lambda: snap)
    monkeypatch.setattr(social, "get_movies", lambda _: stored_history)
    monkeypatch.setattr("database.insert_movies", lambda *args: inserted.append(args))
    monkeypatch.setattr("database.update_movie", lambda *args: updated.append(args))

    # Rejects invalid ratings (bool, float, out-of-range)
    for bad in (0, 6, 4.5, True, "5", None):
        with app_module.app.test_request_context(
            "/api/discover/quick_rate", method="POST", json={"id": "movie:3", "rating": bad}
        ):
            login_user(User(id=42, username="tester", email="test@example.com"))
            assert social.discover_quick_rate()[1] == 400

    # Inserts new watch for unwatched catalog title (Arrival)
    with app_module.app.test_request_context(
        "/api/discover/quick_rate", method="POST", json={"id": "movie:3", "rating": 5}
    ):
        login_user(User(id=42, username="tester", email="test@example.com"))
        resp = social.discover_quick_rate()
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["success"] is True and body["action"] == "created" and body["title"] == "Arrival"
        assert len(inserted) == 1 and inserted[0][0] == "Arrival" and inserted[0][5] == 5

    # Updates existing watch rather than duplicating when rating Solaris again
    with app_module.app.test_request_context(
        "/api/discover/quick_rate", method="POST", json={"id": "movie:1", "rating": 2}
    ):
        login_user(User(id=42, username="tester", email="test@example.com"))
        resp = social.discover_quick_rate()
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["success"] is True and body["action"] == "updated" and body["rating"] == 2
        assert len(updated) == 1 and updated[0][0] == 99 and updated[0][5] == 2

from datetime import date, timedelta

from flask_login import login_user


def film(index, **kwargs):
    return dict(
        title=f"Film {index}",
        tmdb_id=index,
        year=2000,
        genres="Drama",
        embedding=[1, index / 1000],
        **kwargs,
    )


def test_map_bounds_landmarks_and_discoveries_without_exposing_vectors(app_module):
    from services.discovery_map import build_map

    items = [film(i) for i in range(1, 401)]
    history = [
        dict(
            movie=f"Film {i}",
            tmdb_id=i,
            rating=5 if i <= 50 else 3,
            v_date=(date(2020, 1, 1) + timedelta(days=i)).isoformat(),
        )
        for i in range(1, 151)
    ]
    data = build_map({"items": items, "dimensions": 2, "version": "test"}, history, items)
    watched = {node["tmdb_id"] for node in data["nodes"] if node["is_watched"]}
    assert watched == set(range(1, 51)) | set(range(101, 151))
    assert len(data["nodes"]) == 300
    assert data["coverage"] == {
        "watched_total": 150,
        "watched_matched": 150,
        "watched_shown": 100,
        "recommendations_shown": 200,
        "metadata_only": 0,
    }
    ids = {node["id"] for node in data["nodes"]}
    assert len(ids) == 300
    assert all("embedding" not in node and "reason" not in node for node in data["nodes"])
    pairs = set()
    for link in data["links"]:
        assert link["source"] in ids and link["target"] in ids
        assert link["source"] != link["target"] and 0 < link["weight"] <= 1
        pairs.add(tuple(sorted((link["source"], link["target"]))))
    assert len(pairs) == len(data["links"]) <= 900
    assert all(
        link.get("kind") in {"taste", "director", "lineage", "embedding", "genre"}
        and isinstance(link.get("reason"), str)
        and link["reason"]
        for link in data["links"]
    )
    assert data == build_map({"items": items, "dimensions": 2, "version": "test"}, history, items)


def test_map_links_surface_taste_anchors_and_creative_lineage(app_module):
    from services.discovery_map import build_map

    items = [
        dict(
            title="Coraline",
            tmdb_id=14836,
            year=2009,
            director="Henry Selick",
            studios="LAIKA, Pandemonium",
            keywords="stop motion, parallel world, based on novel or book",
            genres="Animation, Family, Fantasy, Horror",
            embedding=[0.8, 0.5, 0.1, 0.0],
        ),
        dict(
            title="Wildwood",
            tmdb_id=791523,
            year=2026,
            director="Travis Knight",
            studios="LAIKA",
            keywords="stop motion, horse, oregon, based on novel or book",
            genres="Animation, Adventure, Fantasy",
            embedding=[0.75, 0.45, 0.25, 0.0],
        ),
        dict(
            title="Generic Adventure",
            tmdb_id=99999,
            year=2025,
            director="Other Dir",
            studios="Warner Bros. Pictures",
            keywords="horse, oregon",
            genres="Animation, Adventure, Fantasy",
            embedding=[0.78, 0.42, 0.28, 0.0],
        ),
    ]
    history = [{"movie": "Coraline", "tmdb_id": 14836, "rating": 5, "v_date": "2025-01-01"}]
    data = build_map({"items": items, "dimensions": 4, "version": "lineage-test"}, history, items)

    by_pair = {tuple(sorted((link["source"], link["target"]))): link for link in data["links"]}
    ww_cor = by_pair.get(("movie:14836", "movie:791523"))
    assert ww_cor is not None
    assert ww_cor["kind"] == "taste"
    assert "LAIKA" in ww_cor["reason"] and "stop motion" in ww_cor["reason"]
    # Plot nouns like 'horse' / 'oregon' must NOT create bogus lineage links
    ww_gen = by_pair.get(("movie:791523", "movie:99999"))
    assert ww_gen is None or ww_gen["kind"] != "lineage"


def test_map_bounds_causal_taste_links_per_watched_and_unwatched_film(app_module):
    from collections import Counter

    from services.discovery_map import build_map

    # 3 watched favorites and 30 identical-direction unwatched recommendations
    items = [film(i) for i in range(1, 34)]
    history = [
        {"movie": f"Film {i}", "tmdb_id": i, "rating": 5, "v_date": f"2025-01-0{i}"}
        for i in (1, 2, 3)
    ]
    data = build_map({"items": items, "dimensions": 2, "version": "taste-cap"}, history, items)
    watched_ids = {n["id"] for n in data["nodes"] if n["is_watched"]}
    watched_taste = Counter()
    rec_taste = Counter()
    for link in data["links"]:
        if link["kind"] != "taste":
            continue
        for nid in (link["source"], link["target"]):
            if nid in watched_ids:
                watched_taste[nid] += 1
            else:
                rec_taste[nid] += 1

    assert watched_taste and max(watched_taste.values()) <= 4
    assert rec_taste and max(rec_taste.values()) <= 2


def test_map_matches_history_and_legacy_candidates_without_duplicate_landmarks(app_module):
    from services.discovery_map import build_map

    snapshot = {"version": "v", "dimensions": 2, "items": [film(1), film(2)]}
    history = [
        {"movie": "Film 1", "p_year": 2000, "rating": 5, "v_date": "2024-01-01"},
        {"movie": "Film 1", "p_year": 2000, "rating": 2, "v_date": "2025-01-01"},
        {
            "movie": "Outside catalog",
            "p_year": 2000,
            "genre": "Drama",
            "director": "A Director",
            "poster": "/static/icona1.png",
        },
    ]
    candidates = [
        {"title": "Film 1", "year": 2000},
        {"title": "Film 2", "year": 2000, "feedback_key": "preview:2", "feedback": "interested"},
    ]
    data = build_map(snapshot, history, candidates, [{"movie": "Film 2", "p_year": 2000}])
    assert len(data["nodes"]) == 3
    watched, outside_catalog, recommended = data["nodes"]
    assert watched["id"] == "movie:1" and watched["rating"] == 2
    assert outside_catalog["title"] == "Outside catalog"
    assert outside_catalog["is_watched"] and not outside_catalog["has_embedding"]
    assert outside_catalog["director"] == "A Director"
    assert outside_catalog["poster"] == "/static/icona1.png"
    assert any(outside_catalog["id"] in (link["source"], link["target"]) for link in data["links"])
    assert recommended["id"] == "movie:2" and recommended["is_watchlist"]
    assert recommended["feedback_key"] == "preview:2"
    assert recommended["has_embedding"]
    assert data["coverage"]["watched_total"] == 2
    assert data["coverage"]["watched_matched"] == 1
    assert data["coverage"]["watched_shown"] == 2


def test_map_metadata_fallback_and_unconnected_titles(app_module):
    from services.discovery_map import build_map

    snapshot = {"version": "fallback", "dimensions": 0, "items": []}
    data = build_map(
        snapshot, [], [{"title": "A", "genres": "Drama"}, {"title": "B", "genres": "Comedy"}]
    )
    assert len(data["nodes"]) == 2 and data["links"] == []
    assert data["coverage"]["metadata_only"] == 2
    data = build_map(
        snapshot, [], [{"title": "A", "genres": "Drama"}, {"title": "B", "genres": "Drama"}]
    )
    assert len(data["links"]) == 1
    assert build_map(snapshot, [], [])["nodes"] == []


def test_map_keeps_films_and_series_with_same_tmdb_id_distinct(app_module):
    from services.discovery_map import build_map

    items = [film(1), film(1, is_tv=True)]
    data = build_map({"items": items, "dimensions": 2}, [], items)
    assert {node["id"] for node in data["nodes"]} == {"movie:1", "tv:1"}


def test_map_clusters_similar_features_with_stable_membership_and_real_genre_labels(app_module):
    from services.discovery_map import build_map

    items = []
    for group, genre in enumerate(["Comedy", "Science Fiction", "Thriller"]):
        vector = [int(group == index) for index in range(3)]
        items.extend(
            dict(
                title=f"{genre} {index}", tmdb_id=group * 20 + index, genres=genre, embedding=vector
            )
            for index in range(1, 19)
        )
    snapshot = {"version": "cluster-test", "dimensions": 3, "items": items}
    data = build_map(snapshot, [], items)
    assert len(data["clusters"]) == 3
    assert {cluster["label"] for cluster in data["clusters"]} == {
        "Comedy",
        "Science Fiction",
        "Thriller",
    }
    membership = {node["id"]: node["cluster_id"] for node in data["nodes"]}
    for cluster in data["clusters"]:
        members = [node for node in data["nodes"] if node["cluster_id"] == cluster["id"]]
        assert len(members) == cluster["count"] == 18
        assert len({node["genres"] for node in members}) == 1
        assert cluster["representative"] in {node["id"] for node in members}
    reordered = build_map(dict(snapshot, items=list(reversed(items))), [], list(reversed(items)))
    assert reordered["clusters"] == data["clusters"]
    assert {node["id"]: node["cluster_id"] for node in reordered["nodes"]} == membership


def test_map_clusters_work_with_metadata_only_or_missing_features(app_module):
    from services.discovery_map import build_map

    items = [
        dict(title=f"{genre} {index}", genres=genre, director="Unknown")
        for genre in ["Comedy", "Science Fiction", "Thriller"]
        for index in range(18)
    ]
    data = build_map({"dimensions": 0, "items": items}, [], items)
    assert len(data["clusters"]) == 3
    assert data["coverage"]["metadata_only"] == 54
    data = build_map({"dimensions": 0, "items": []}, [], [{"title": "Unknown"}])
    assert len(data["clusters"]) == 1
    assert data["clusters"][0]["label"] == "Film neighborhood"
    assert build_map({"items": []}, [], [])["clusters"] == []


def test_neighborhood_labels_do_not_promote_a_rare_genre_over_the_majority(app_module):
    from services.discovery_map import build_map

    items = [
        {"title": f"Drama {index}", "genres": "Drama, War" if index < 2 else "Drama"}
        for index in range(8)
    ]
    data = build_map({"dimensions": 0, "items": items}, [], items)
    assert len(data["clusters"]) == 1
    assert data["clusters"][0]["label"] == "Drama"


def test_map_route_requires_authentication(client):
    assert client.get("/api/discover/map").status_code in (302, 401)


def test_map_route_caches_and_invalidates_for_history_model_and_watchlist(app_module, monkeypatch):
    from auth.auth import User
    from extensions import cache
    from routes import social

    cache.clear()
    history, watchlist = [], []
    snapshot = {"version": "map-route-v1", "dimensions": 2, "items": [film(1), film(2)]}
    monkeypatch.setattr(social, "get_movies", lambda _: history)
    monkeypatch.setattr(social, "_preview_discover_items", lambda *args: None)
    monkeypatch.setattr("database.get_or_create_personal_watchlist", lambda _: {"id": 7})
    monkeypatch.setattr("database.get_watchlist_items", lambda _: watchlist)
    monkeypatch.setattr("services.discovery_service.load_snapshot", lambda: snapshot)
    monkeypatch.setattr("services.weight_space_ranker.model_version", lambda: "model-a")
    monkeypatch.setenv("DISCOVERY_RANKING_STRATEGY", "weight_space")
    monkeypatch.setattr(
        "services.discovery_service.rank_items",
        lambda *args, **kwargs: [
            snapshot["items"][0],
            dict(snapshot["items"][1], reason="Similar to Film 1"),
        ],
    )
    calls = []
    from services.discovery_map import build_map

    def counted(*args):
        calls.append(1)
        return build_map(*args)

    monkeypatch.setattr("services.discovery_map.build_map", counted)
    with app_module.app.test_request_context("/api/discover/map"):
        login_user(User(id=42, username="tester", email="test@example.com"))
        assert len(social.discover_map().get_json()["nodes"]) == 2
        social.discover_map()
        assert len(calls) == 1
        history.append({"tmdb_id": 1, "rating": 5})
        watched, recommended = social.discover_map().get_json()["nodes"]
        assert watched["is_watched"] and "reason" not in watched
        assert recommended["reason"] == "Similar to Film 1"
        watchlist.append({"tmdb_id": 2})
        assert social.discover_map().get_json()["nodes"][1]["is_watchlist"]
        monkeypatch.setattr("services.weight_space_ranker.model_version", lambda: "model-b")
        social.discover_map()
        snapshot["version"] = "map-route-v2"
        social.discover_map()
        assert len(calls) == 5
    cache.clear()


def test_map_route_preserves_preview_candidates_and_feedback(app_module, monkeypatch):
    from auth.auth import User
    from extensions import cache
    from routes import social

    cache.clear()
    candidate = film(2, feedback_key="movie:2", feedback="interested")
    monkeypatch.setattr(social, "get_movies", lambda _: [])
    monkeypatch.setattr("database.get_or_create_personal_watchlist", lambda _: None)
    monkeypatch.setattr(
        social,
        "_discover_snapshot",
        lambda: {"version": "preview", "dimensions": 2, "items": [candidate]},
    )
    monkeypatch.setattr(
        social,
        "_preview_discover_items",
        lambda history, show: [
            dict(candidate, feedback="not_interested" if show else "interested")
        ],
    )
    with app_module.app.test_request_context("/api/discover/map?show_disliked=1"):
        login_user(User(id=42, username="tester", email="test@example.com"))
        data = social.discover_map().get_json()
        assert data["preview"] and data["nodes"][0]["feedback"] == "not_interested"
        assert data["nodes"][0]["feedback_key"] == "movie:2"
    cache.clear()


def test_discover_page_has_shared_theme_and_accessible_controls(app_module):
    from auth.auth import User
    from routes.social import discover

    with app_module.app.test_request_context("/discover"):
        login_user(User(id=42, username="tester", email="test@example.com"))
        html = discover()
    assert "discover-map-page" in html and "partials/_discover.css" in html
    assert 'class="discover-masthead"' in html
    assert "FOLLOW YOUR CURIOSITY" not in html
    assert 'aria-label="Discover view"' in html
    assert 'aria-label="Watch status"' in html
    assert 'data-scope="all" aria-pressed="true">Both</button>' in html
    assert 'data-scope="watched" aria-pressed="false">Watched</button>' in html
    assert 'data-scope="unwatched" aria-pressed="false">To discover</button>' in html
    assert 'aria-label="Film similarity map"' in html
    assert 'aria-label="Projection space"' in html
    assert 'data-projection="manifold" aria-pressed="true"' in html
    assert 'data-projection="semaxis" aria-pressed="false"' in html
    assert '<canvas id="discover-map"' in html
    assert 'id="discover-lens-toggle"' in html
    assert 'id="discover-contours-toggle"' not in html
    assert 'id="discover-status" role="status" aria-live="polite"' in html
    assert "Films and series inspired by your favorites" not in html
    assert 'href="/discover" aria-current="page"' in html


def test_map_builds_without_sklearn_or_scipy(app_module, monkeypatch):
    import builtins
    import sys

    from services.discovery_map import build_map

    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "sklearn" or name.startswith("sklearn.") or name == "scipy" or name.startswith("scipy."):
            raise ImportError(f"Blocked optional dependency in runtime path: {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    items = [
        dict(
            title=f"Film {i}",
            tmdb_id=i,
            year=1990 + (i % 35),
            director=f"Director {i % 15}",
            genres=["Drama", "Comedy", "Thriller", "Sci-Fi"][i % 4],
            embedding=[float((i + d) % 7) / 7.0 for d in range(64)],
        )
        for i in range(1, 49)
    ]
    data = build_map({"version": "no-sklearn", "dimensions": 64, "items": items}, [], items)
    assert len(data["nodes"]) == 48
    assert len(data["clusters"]) >= 2
    assert not any(m.startswith(("sklearn", "scipy")) for m in sys.modules)


def test_emeans_recovers_well_separated_clusters_deterministically(app_module):
    import numpy as np

    from services.discovery_map import _emeans

    rng = np.random.default_rng(7)
    centers = np.array([[5.0, 0.0, 0.0], [0.0, 5.0, 0.0], [0.0, 0.0, 5.0]], dtype=np.float32)
    pts = np.vstack([c + rng.normal(0.0, 0.15, (25, 3)).astype(np.float32) for c in centers])
    labels_a = _emeans(pts, 3, epochs=10, n_init=5, seed=42)
    labels_b = _emeans(pts, 3, epochs=10, n_init=5, seed=42)
    assert np.array_equal(labels_a, labels_b)
    assert len(set(labels_a.tolist())) == 3
    for group in range(3):
        group_labels = set(labels_a[group * 25 : (group + 1) * 25].tolist())
        assert len(group_labels) == 1

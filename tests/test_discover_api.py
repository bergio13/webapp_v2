"""
Integration tests for the Discover API.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, call

from flask_login import login_user


class MockUser:
    is_authenticated = True
    id = 42
    username = "cinephile_tester"

    def is_active(self):
        return True

    def is_anonymous(self):
        return False

    def get_id(self):
        return "42"


def test_map_reads_account_history_beyond_first_page_with_incomplete_dates(app_module, monkeypatch):
    from routes.social import discover_map

    catalog_item = {"title": "Catalog favorite", "year": 2000, "genres": "Drama"}
    snapshot = {"version": "fixture", "dimensions": 0, "items": [catalog_item]}
    monkeypatch.setattr("services.discovery_service.load_snapshot", lambda: snapshot)
    monkeypatch.setattr("database.get_or_create_personal_watchlist", lambda uid: None)
    client = MagicMock()
    query = client.table.return_value.select.return_value
    account_query = query.eq.return_value.order.return_value
    account_query.range.return_value.execute.side_effect = [
        SimpleNamespace(data=[
            {
                "lista_id": index,
                "movie": "Catalog favorite",
                "p_year": 2000,
                "tmdb_id": 12,
                "rating": 4,
                "v_date": "2025-01-02T18:35:12+00:00",
            }
            for index in range(1, 501)
        ]),
        SimpleNamespace(data=[
            {
                "lista_id": 501,
                "movie": "Personal library entry",
                "p_year": 2024,
                "genre": "Drama",
                "rating": 5,
                "v_date": "unknown",
            },
        ]),
    ]
    monkeypatch.setattr("database.client", client)

    with app_module.app.test_request_context("/api/discover/map"):
        login_user(MockUser())
        data = discover_map().get_json()

    assert query.eq.call_args_list == [call("parent_id", 42), call("parent_id", 42)]
    assert account_query.range.call_args_list == [call(0, 499), call(500, 999)]
    assert data["coverage"]["watched_shown"] == 2
    assert data["coverage"]["watched_matched"] == 1
    assert data["coverage"]["recommendations_shown"] == 0
    assert [(node["title"], node["tmdb_id"]) for node in data["nodes"]] == [
        ("Catalog favorite", 12),
        ("Personal library entry", None),
    ]


def test_discover_can_preview_hybrid_without_reusing_semantic_cache(app_module, monkeypatch):
    monkeypatch.setattr("routes.social.get_movies", lambda uid: [])
    monkeypatch.setattr("database.get_or_create_personal_watchlist", lambda uid: None)
    monkeypatch.setattr(
        "services.discovery_service.load_snapshot",
        lambda: {"version": "strategy-test", "dimensions": 2, "items": []},
    )
    monkeypatch.setattr(
        "services.discovery_service.rank_items",
        lambda *args, strategy: [{"title": strategy}],
    )
    with app_module.app.test_request_context("/api/discover/recommendations"):
        login_user(MockUser())
        from routes.social import discover_recommendations

        monkeypatch.setenv("DISCOVERY_RANKING_STRATEGY", "semantic")
        assert discover_recommendations().get_json()["items"][0]["title"] == "semantic"
        monkeypatch.setenv("DISCOVERY_RANKING_STRATEGY", "hybrid")
        assert discover_recommendations().get_json()["items"][0]["title"] == "hybrid"


def test_discover_can_preview_graph(app_module, monkeypatch):
    monkeypatch.setenv("DISCOVERY_RANKING_STRATEGY", "graph")
    monkeypatch.setattr("routes.social.get_movies", lambda uid: [])
    monkeypatch.setattr("database.get_or_create_personal_watchlist", lambda uid: None)
    monkeypatch.setattr(
        "services.discovery_service.load_snapshot",
        lambda: {"version": "graph-preview-test", "dimensions": 2, "items": []},
    )
    monkeypatch.setattr(
        "services.recommendation_graph.rank_graph", lambda *args: [{"title": "Graph result"}]
    )
    with app_module.app.test_request_context("/api/discover/recommendations"):
        login_user(MockUser())
        from routes.social import discover_recommendations

        assert discover_recommendations().get_json()["items"][0]["title"] == "Graph result"


def test_weight_space_default_and_versioned_cache(app_module, monkeypatch):
    monkeypatch.delenv("DISCOVERY_RANKING_STRATEGY", raising=False)
    monkeypatch.setattr("routes.social.get_movies", lambda uid: [])
    monkeypatch.setattr("database.get_or_create_personal_watchlist", lambda uid: None)
    monkeypatch.setattr(
        "services.discovery_service.load_snapshot",
        lambda: {"version": "weight-space-cache-test", "dimensions": 2, "items": []},
    )
    calls = []

    def rank(*args, strategy):
        calls.append(strategy)
        return [{"title": str(len(calls))}]

    monkeypatch.setattr("services.discovery_service.rank_items", rank)
    monkeypatch.setattr("services.weight_space_ranker.model_version", lambda: "weights-1")
    with app_module.app.test_request_context("/api/discover/recommendations"):
        login_user(MockUser())
        from routes.social import discover_recommendations

        assert discover_recommendations().get_json()["items"][0]["title"] == "1"
        assert discover_recommendations().get_json()["items"][0]["title"] == "1"
        monkeypatch.setattr("services.weight_space_ranker.model_version", lambda: "weights-2")
        assert discover_recommendations().get_json()["items"][0]["title"] == "2"
        monkeypatch.setenv("DISCOVERY_RANKING_STRATEGY", "semantic")
        assert discover_recommendations().get_json()["items"][0]["title"] == "3"
    assert calls == ["weight_space", "weight_space", "semantic"]



def test_discover_feed_returns_ranked_cards_without_vectors(app_module, monkeypatch):
    monkeypatch.setattr(
        "routes.social.get_movies",
        lambda uid: [
            {"movie": "Favorite", "p_year": 2000, "tmdb_id": 1, "rating": 4.5},
        ],
    )
    monkeypatch.setattr("database.get_or_create_personal_watchlist", lambda uid: None)
    monkeypatch.setattr(
        "services.discovery_service.load_snapshot",
        lambda: {
            "version": "test",
            "dimensions": 2,
            "items": [
                {"title": "Favorite", "year": 2000, "tmdb_id": 1, "embedding": [1, 0]},
                {"title": "Related", "year": 2001, "tmdb_id": 2, "embedding": [0.9, 0.1]},
            ],
        },
    )
    with app_module.app.test_request_context("/api/discover/recommendations?limit=1"):
        login_user(MockUser())
        from routes.social import discover_recommendations

        data = discover_recommendations().get_json()
    assert data["items"][0]["title"] == "Related"
    assert "embedding" not in data["items"][0]
    assert data["snapshot_version"] == "test"


def test_discover_feed_reflects_changed_ratings_without_snapshot_refresh(app_module, monkeypatch):
    history = [{"movie": "Favorite", "p_year": 2000, "tmdb_id": 1, "rating": 5}]
    monkeypatch.setattr("routes.social.get_movies", lambda uid: history)
    monkeypatch.setattr("database.get_or_create_personal_watchlist", lambda uid: None)
    monkeypatch.setattr(
        "services.discovery_service.load_snapshot",
        lambda: {
            "version": "ratings-test",
            "dimensions": 2,
            "items": [
                {"title": "Favorite", "year": 2000, "tmdb_id": 1, "embedding": [1, 0]},
                {"title": "New favorite", "year": 2001, "tmdb_id": 2, "embedding": [0, 1]},
                {"title": "First", "year": 2002, "tmdb_id": 3, "embedding": [0.9, 0.1]},
                {"title": "Second", "year": 2003, "tmdb_id": 4, "embedding": [0.1, 0.9]},
            ],
        },
    )
    with app_module.app.test_request_context("/api/discover/recommendations"):
        login_user(MockUser())
        from routes.social import discover_recommendations

        assert discover_recommendations().get_json()["items"][0]["title"] == "First"
        history[:] = [{"movie": "New favorite", "p_year": 2001, "tmdb_id": 2, "rating": 5}]
        assert discover_recommendations().get_json()["items"][0]["title"] == "Second"

from services import discover_service


def test_home_route_for_anonymous_user_returns_ok(client):
    response = client.get("/home")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "TODAY'S CINEMA FACT" in html
    assert "RECOMMENDATION.EXE" not in html
    assert "Your movie log" in html
    assert "Sign in to browse cinema releases" in html


def test_login_route_returns_ok(client):
    response = client.get("/login")
    assert response.status_code == 200


def test_discover_route_redirects_when_anonymous(client):
    response = client.get("/discover")
    assert response.status_code == 302


def test_discover_post_renders_recommendations_for_logged_in_user(app_module, monkeypatch):
    from flask_login import login_user

    class MockUser:
        is_authenticated = True
        id = 42
        username = "test"
        def is_active(self): return True
        def is_anonymous(self): return False
        def get_id(self): return "42"

    captured = {}

    monkeypatch.setattr(
        "routes.social.get_user_watch_history_summary",
        lambda *_args, **_kwargs: "History",
    )

    monkeypatch.setattr(
        "routes.social.get_watched_title_year_lookup",
        lambda *_args, **_kwargs: {("test movie", 2024)},
    )

    def fake_get_ai_movie_recommendation(
        user_request,
        user_history,
        recommendation_mode="similar",
        preferred_genres=None,
        watched_lookup=None,
        history_profile="balanced",
        *,
        user_id=None,
    ):
        captured["user_id"] = user_id
        captured["user_request"] = user_request
        captured["user_history"] = user_history
        captured["recommendation_mode"] = recommendation_mode
        captured["preferred_genres"] = preferred_genres
        captured["watched_lookup"] = watched_lookup
        captured["history_profile"] = history_profile
        return "<ol><li><strong>Test Movie (2024) - Director</strong></li></ol>"

    monkeypatch.setattr(
        "routes.social.get_ai_movie_recommendation",
        fake_get_ai_movie_recommendation,
    )

    with app_module.app.test_request_context(
        "/discover",
        method="POST",
        data={
            "user_request": "Find me sci-fi",
            "recommendation_mode": "comfort",
            "history_profile": "recent",
            "preferred_genres": ["Sci-Fi", "Thriller"],
        },
    ):
        login_user(MockUser())
        from routes.social import discover
        response_html = discover()

    assert "Test Movie (2024) - Director" in response_html
    assert captured["user_id"] == 42
    assert captured["user_request"] == "Find me sci-fi"
    assert captured["user_history"] == "History"
    assert captured["recommendation_mode"] == "comfort"
    assert captured["preferred_genres"] == ["Sci-Fi", "Thriller"]
    assert captured["watched_lookup"] == {("test movie", 2024)}
    assert captured["history_profile"] == "recent"


class DummyOpenRouterResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class DummyOpenRouterErrorResponse:
    def __init__(self, status_code, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}

    def raise_for_status(self):
        import requests

        raise requests.exceptions.HTTPError(
            f"{self.status_code} Error",
            response=self,
        )

    def json(self):
        return self._payload


def test_openrouter_response_is_formatted_to_html(app_module, monkeypatch):
    from services import recommendation_service

    monkeypatch.setattr(
        recommendation_service,
        "tmdb_get_movie_details",
        lambda title, year, manual_director=None: {
            "poster": "https://image.tmdb.org/t/p/w200/test.jpg",
            "genre": "Sci-Fi",
            "director": manual_director or "Ridley Scott",
            "title": title,
            "rating": 8.5,
        },
    )

    def fake_post(url, headers=None, json=None, timeout=None):
        assert url == "https://openrouter.ai/api/v1/chat/completions"
        assert headers["Authorization"] == "Bearer test-openrouter-key"
        assert json["model"] == discover_service.OPENROUTER_MODEL_ID
        expected_model_deadline = discover_service.OPENROUTER_TOTAL_TIMEOUT
        if len([discover_service.OPENROUTER_MODEL_ID, *discover_service.OPENROUTER_MODEL_FALLBACKS]) > 1:
            expected_model_deadline = min(expected_model_deadline, discover_service.OPENROUTER_MODEL_DEADLINE)
        expected_timeout = min(discover_service.OPENROUTER_REQUEST_TIMEOUT, expected_model_deadline)
        assert abs(timeout - expected_timeout) < 0.2
        prompt = json["messages"][0]["content"]
        assert "Recommendation Mode: Similar" in prompt
        assert "History Lens: Balanced Mix" in prompt
        assert "Preferred Genres: No explicit genre pre-filter selected." in prompt
        return DummyOpenRouterResponse(
            {
                "choices": [
                    {
                        "message": {
                            "content": "1. **Blade Runner (1982) - Ridley Scott**\nGenre: Sci-Fi\nWhy I recommend it: It matches your sci-fi ratings."
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr("services.recommendation_service.requests.post", fake_post)

    response_html = discover_service.get_ai_movie_recommendation("Need sci-fi", "History")

    assert "movie-gallery" in response_html
    assert "movie-frame" in response_html
    assert "Blade Runner" in response_html
    assert "1982" in response_html


def test_openrouter_prompt_uses_selected_mode_and_genres(app_module, monkeypatch):
    from services import recommendation_service

    monkeypatch.setattr(
        recommendation_service,
        "tmdb_get_movie_details",
        lambda title, year, manual_director=None: {
            "poster": "https://image.tmdb.org/t/p/w200/test.jpg",
            "genre": "Drama, Mystery",
            "director": manual_director or "Christopher Nolan",
            "title": title,
            "rating": 8.2,
        },
    )

    captured_prompt = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured_prompt["value"] = json["messages"][0]["content"]
        return DummyOpenRouterResponse(
            {
                "choices": [
                    {
                        "message": {
                            "content": "1. **The Prestige (2006) - Christopher Nolan**\nGenre: Drama, Mystery\nWhy I recommend it: It aligns with your request."
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr("services.recommendation_service.requests.post", fake_post)

    response_html = discover_service.get_ai_movie_recommendation(
        "Need smart mysteries",
        "History",
        recommendation_mode="comfort",
        preferred_genres=["Drama", "Mystery"],
        history_profile="all_time",
    )

    assert "Recommendation Mode: Comfort" in captured_prompt["value"]
    assert "History Lens: All-Time Profile" in captured_prompt["value"]
    assert "Preferred Genres: Drama, Mystery" in captured_prompt["value"]
    assert "The Prestige" in response_html
    assert "2006" in response_html


def test_openrouter_response_with_content_array_is_formatted(app_module, monkeypatch):
    from services import recommendation_service

    monkeypatch.setattr(
        recommendation_service,
        "tmdb_get_movie_details",
        lambda title, year, manual_director=None: {
            "poster": "https://image.tmdb.org/t/p/w200/test.jpg",
            "genre": "Sci-Fi",
            "director": manual_director or "Denis Villeneuve",
            "title": title,
            "rating": 8.1,
        },
    )

    def fake_post(*_args, **_kwargs):
        return DummyOpenRouterResponse(
            {
                "choices": [
                    {
                        "message": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": "1. **Arrival (2016) - Denis Villeneuve**\nGenre: Sci-Fi\nWhy I recommend it: Strong cerebral sci-fi match.",
                                }
                            ]
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr("services.recommendation_service.requests.post", fake_post)

    response_html = discover_service.get_ai_movie_recommendation("Need sci-fi", "History")

    assert "movie-gallery" in response_html
    assert "movie-frame" in response_html
    assert "Arrival" in response_html
    assert "2016" in response_html


def test_openrouter_error_payload_returns_clear_error(app_module, monkeypatch):
    def fake_post(*_args, **_kwargs):
        return DummyOpenRouterResponse(
            {
                "error": {
                    "message": "No provider available for openrouter/free right now"
                }
            }
        )

    monkeypatch.setattr("services.recommendation_service.requests.post", fake_post)

    response_html = discover_service.get_ai_movie_recommendation("Need sci-fi", "History")

    assert "OpenRouter error" in response_html
    assert "No provider available for openrouter/free right now" in response_html


def test_openrouter_429_returns_user_friendly_rate_limit_message(app_module, monkeypatch):
    monkeypatch.setattr(discover_service, "OPENROUTER_MAX_ATTEMPTS", 1)
    monkeypatch.setattr(discover_service, "OPENROUTER_MODEL_FALLBACKS", [])

    def fake_post(*_args, **_kwargs):
        return DummyOpenRouterErrorResponse(
            status_code=429,
            payload={"error": {"message": "Too many requests, please retry after 7s"}},
            headers={"Retry-After": "7"},
        )

    monkeypatch.setattr("services.recommendation_service.requests.post", fake_post)

    response_html = discover_service.get_ai_movie_recommendation("Need sci-fi", "History")

    assert "temporarily rate-limited" in response_html
    assert "about 7 seconds" in response_html


def test_openrouter_switches_to_fallback_model_on_primary_rate_limit(app_module, monkeypatch):
    from services import recommendation_service

    monkeypatch.setattr(
        recommendation_service,
        "tmdb_get_movie_details",
        lambda title, year, manual_director=None: {
            "poster": "https://image.tmdb.org/t/p/w200/test.jpg",
            "genre": "Sci-Fi",
            "director": manual_director or "Denis Villeneuve",
            "title": title,
            "rating": 8.1,
        },
    )

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(discover_service, "OPENROUTER_MAX_ATTEMPTS", 1)
    monkeypatch.setattr(discover_service, "OPENROUTER_MODEL_ID", "primary/free-model:free")
    monkeypatch.setattr(discover_service, "OPENROUTER_MODEL_FALLBACKS", ["fallback/free-model:free"])

    seen_models = []

    def fake_post(_url, headers=None, json=None, timeout=None):
        seen_models.append(json["model"])
        if len(seen_models) == 1:
            return DummyOpenRouterErrorResponse(
                status_code=429,
                payload={"error": {"message": "Too many requests"}},
                headers={"Retry-After": "1"},
            )

        return DummyOpenRouterResponse(
            {
                "choices": [
                    {
                        "message": {
                            "content": "1. **Arrival (2016) - Denis Villeneuve**\nGenre: Sci-Fi\nWhy I recommend it: fallback model succeeded."
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr("services.recommendation_service.requests.post", fake_post)

    response_html = discover_service.get_ai_movie_recommendation("Need sci-fi", "History")

    assert "movie-gallery" in response_html
    assert "Arrival" in response_html
    assert "2016" in response_html
    assert seen_models == ["primary/free-model:free", "fallback/free-model:free"]


def test_openrouter_missing_key_returns_config_error(app_module, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    response_html = discover_service.get_ai_movie_recommendation("Need sci-fi", "History")

    assert "OPENROUTER_API_KEY is not configured" in response_html


def test_format_response_adds_dedup_badge_for_strict_title_year_match(monkeypatch):
    monkeypatch.setattr("services.recommendation_service.tmdb_get_movie_details", lambda *args, **kwargs: {})
    source = "1. **Blade Runner (1982) - Ridley Scott**\nGenre: Sci-Fi\nWhy I recommend it: Classic sci-fi."
    html = discover_service.format_ai_response_to_html(
        source,
        watched_lookup={("blade runner", 1982)},
    )

    assert "already-watched-badge" in html


def test_format_response_does_not_add_dedup_badge_for_different_year(monkeypatch):
    monkeypatch.setattr("services.recommendation_service.tmdb_get_movie_details", lambda *args, **kwargs: {})
    source = "1. **Blade Runner (1982) - Ridley Scott**\nGenre: Sci-Fi\nWhy I recommend it: Classic sci-fi."
    html = discover_service.format_ai_response_to_html(
        source,
        watched_lookup={("blade runner", 1983)},
    )

    assert "already-watched-badge" not in html


def test_discover_cache_tracks_account_and_watch_history(app_module, monkeypatch):
    from unittest.mock import Mock

    provider = Mock(side_effect=["<p>First</p>", "<p>Second</p>", "<p>Updated</p>"])
    monkeypatch.setattr(discover_service, "_get_ai_movie_recommendation", provider)
    recommend = discover_service.get_ai_movie_recommendation

    with app_module.app.app_context():
        assert recommend("Sci-fi", "History", user_id=1) == "<p>First</p>"
        assert recommend("Sci-fi", "History", user_id=1) == "<p>First</p>"
        assert recommend("Sci-fi", "History", user_id=2) == "<p>Second</p>"
        assert recommend("Sci-fi", "New history", user_id=1) == "<p>Updated</p>"
    assert provider.call_count == 3


def test_gemini_response_uses_watched_title_lookup(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini")
    monkeypatch.setattr("services.recommendation_service.tmdb_get_movie_details", lambda *args, **kwargs: {})
    response = DummyOpenRouterResponse(
        {"choices": [{"message": {"content": "1. **Arrival (2016) - Denis Villeneuve**"}}]}
    )
    response.status_code = 200

    def fake_post(url, **kwargs):
        assert url.startswith("https://generativelanguage.googleapis.com/")
        return response

    monkeypatch.setattr("services.recommendation_service.requests.post", fake_post)
    rendered = discover_service.get_ai_movie_recommendation(
        "Sci-fi", "History", watched_lookup={("arrival", 2016)}
    )

    assert "Arrival" in rendered
    assert "already-watched-badge" in rendered


def test_discover_parses_candidate_array():
    from services.recommendation_service import _extract_json_array_from_text

    candidates = _extract_json_array_from_text(
        '<think>Working</think> Here are the results: '
        '[{"year": "2016", "title": "Arrival", "director": "Denis Villeneuve",}]'
    )
    assert candidates == [{"year": "2016", "title": "Arrival", "director": "Denis Villeneuve"}]


def test_discover_summary_supports_legacy_ratings():
    from services.recommendation_service import build_user_watch_history_summary

    summary = build_user_watch_history_summary(
        [{"movie": "Arrival", "p_year": 2016, "director": "Denis Villeneuve",
          "genre": "Sci-Fi", "rating": 9, "v_date": "2024-01-15"}]
    )
    assert "Masterpiece (5/5)" in summary
    assert "Average rating in this lens: 5.0/5 stars" in summary

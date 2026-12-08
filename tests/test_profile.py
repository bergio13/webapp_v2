"""Tests for profile stats calculation, profile rendering, and CSV export."""
import csv
import io
import pytest
from flask_login import login_user
from app import app
from utils import build_profile_stats
from routes.profile import export_csv, profile, profile_friend


class MockUser:
    is_authenticated = True
    id = 1
    username = "gio_cinephile"
    def is_active(self): return True
    def is_anonymous(self): return False
    def get_id(self): return "1"


def test_build_profile_stats_enriched_fields(monkeypatch):
    import datetime
    today = datetime.date.today()
    sample_movies = [
        {"movie": "Dune: Part Two", "p_year": 2024, "director": "Denis Villeneuve", "genre": "Sci-Fi", "rating": 5, "cinema": 1, "rewatch": 0, "tv_show": 0, "poster": "/static/icona1.png", "v_date": today},
        {"movie": "Arrival", "p_year": 2016, "director": "Denis Villeneuve", "genre": "Sci-Fi", "rating": 5, "cinema": 0, "rewatch": 1, "tv_show": 0, "poster": "/static/icona1.png", "v_date": datetime.date(2020, 1, 1)},
        {"movie": "Oppenheimer", "p_year": 2023, "director": "Christopher Nolan", "genre": "Drama, History", "rating": 4, "cinema": 1, "rewatch": 0, "tv_show": 0, "poster": "/static/icona1.png", "v_date": datetime.date(2023, 8, 1)},
    ]
    monkeypatch.setattr("utils.get_movies", lambda uid: sample_movies)

    stats = build_profile_stats(1)
    assert stats["length"] == 3
    assert stats["movie_count"] == 3
    assert stats["tv_count"] == 0
    assert stats["length_month"] == 1
    assert stats["yearly_count"] == 1
    assert stats["avg_rating"] == 4.67
    assert stats["positive_rate"] == 100.0
    assert stats["critic_temperament"] == "Generous enthusiast"
    assert stats["rewatch_count"] == 1
    assert stats["cinema_count"] == 2
    assert "cinephile_archetype" in stats
    assert "ratings_histogram" in stats
    assert len(stats["ratings_histogram"]) == 5
    assert len(stats["top_directors_ranked"]) >= 1
    assert stats["top_directors_ranked"][0]["director"] == "Denis Villeneuve"
    assert stats["top_directors_ranked"][0]["count"] == 2
    assert stats["top_directors_ranked"][0]["avg_rating"] == 5.0
    assert stats["crowned_canon"][0]["movie"] == "Dune: Part Two"
    assert stats["recent_diary"][0]["movie"] == "Dune: Part Two"
    assert stats["oldest_film"] == {"movie": "Arrival", "year": 2016}
    assert stats["median_release_year"] == 2023
    assert stats["peak_decade"]["decade"] == "2020s"
    assert stats["highest_rated_genre"]["genre"] == "Sci-Fi"
    assert len(stats["heatmap_weeks"]) == 53
    assert len(stats["weekday_distribution"]) == 7
    assert stats["longest_month_streak"] >= 1
    assert stats["record_month"]["count"] == 1
    assert "Denis Villeneuve" in stats["taste_bio"]


@pytest.mark.parametrize("friend_view", [False, True], ids=["personal", "friend"])
def test_profile_html_renders_editorial(monkeypatch, friend_view):
    import datetime
    today = datetime.date.today()
    sample_movies = [
        {"movie": "Blade Runner 2049", "p_year": 2017, "director": "Denis Villeneuve", "genre": "Sci-Fi", "rating": 5, "cinema": 1, "rewatch": 1, "tv_show": 0, "poster": "/static/icona1.png", "v_date": today},
    ]
    username = "other_cinephile" if friend_view else "gio_cinephile"

    def get_movies(user_id):
        assert user_id == (2 if friend_view else 1)
        return sample_movies

    monkeypatch.setattr("utils.get_movies", get_movies)
    monkeypatch.setattr("routes.profile.get_user_by_id", lambda uid: [{"id": uid, "username": username}])
    monkeypatch.setattr("routes.profile.get_user_id", lambda name: [{"id": 2}])
    monkeypatch.setattr(
        "routes.profile.get_taste_match",
        lambda uid, fid: {"match_percent": 86, "shared_count": 12},
    )

    with app.test_request_context(f"/profile/{username}" if friend_view else "/profile"):
        login_user(MockUser())
        html = profile_friend(username) if friend_view else profile()

    assert username in html
    assert "profile_page" in html
    assert "_profile.css" in html
    assert "Total watched" in html
    assert "Crowned canon" in html
    assert "Screening diary" not in html
    assert "Rating distribution" in html
    assert "Screening calendar" in html
    assert "Release decades" in html
    assert "sentiment-badge sentiment-level-5" in html
    assert "Masterpiece" in html
    assert "5★" not in html
    assert "Milestones" not in html
    assert "retro-window-title" not in html
    assert "hero-particles" not in html
    assert "Denis Villeneuve" in html
    assert "profile-level-badge" in html
    assert "LVL 1" in html
    assert "Personal archive" not in html
    assert "Friend archive" not in html
    assert "Silver Screen Devotee" not in html
    assert "Mostly drawn to" not in html
    assert "USER_PROFILE.db" not in html
    assert "FRIEND_PROFILE.db" not in html
    assert "╔═══" not in html
    assert ("86% taste sync" in html) == friend_view
    assert ('id="profile-username"' in html) == friend_view
    assert ('href="/api/export_csv"' in html) == (not friend_view)
    assert (f'href="/compare/{username}"' if friend_view else 'href="/lista"') in html


def test_profile_html_renders_cleanly_on_stats_fallback(monkeypatch):
    def boom(_user_id):
        raise RuntimeError("temporary db failure")

    monkeypatch.setattr("routes.profile.build_profile_stats", boom)
    monkeypatch.setattr("routes.profile.get_user_by_id", lambda uid: [{"id": uid, "username": "gio_cinephile"}])

    with app.test_request_context("/profile"):
        login_user(MockUser())
        html = profile()

    assert "gio_cinephile" in html
    assert "LVL 1" in html
    assert "No ratings logged yet" in html
    assert "Milestones" not in html


def test_export_csv_endpoint(monkeypatch):
    sample_movies = [
        {"movie": "Interstellar", "p_year": 2014, "director": "Christopher Nolan", "genre": "Sci-Fi", "rating": 5, "cinema": 1, "rewatch": 1, "tv_show": 0, "v_date": "2024-01-15"},
    ]
    monkeypatch.setattr("routes.profile.get_movies", lambda uid: sample_movies)

    with app.test_request_context("/api/export_csv"):
        login_user(MockUser())
        resp = export_csv()
        assert resp.status_code == 200
        assert resp.mimetype == "text/csv"
        assert "attachment; filename=gio_cinephile_kineto_library.csv" in resp.headers.get("Content-Disposition", "")
        
        csv_text = resp.get_data(as_text=True)
        reader = list(csv.reader(io.StringIO(csv_text)))
        assert reader[0] == ["Title", "Year", "Director", "Genre", "Rating", "Watched Date", "Cinema", "Rewatch", "TV Show"]
        assert reader[1][0] == "Interstellar"
        assert reader[1][1] == "2014"


def test_api_movies_rating_filter(monkeypatch):
    mock_db = [
        {"id": 1, "movie": "M1", "director": "D1", "genre": "G1", "p_year": 2020, "v_date": "2024-01-01", "rating": 3, "cinema": 0, "rewatch": 0, "tv_show": 0, "poster": ""},
        {"id": 2, "movie": "M2", "director": "D2", "genre": "G2", "p_year": 2021, "v_date": "2024-01-02", "rating": 2, "cinema": 0, "rewatch": 0, "tv_show": 0, "poster": ""},
        {"id": 3, "movie": "M3", "director": "D3", "genre": "G3", "p_year": 2022, "v_date": "2024-01-03", "rating": 5, "cinema": 0, "rewatch": 0, "tv_show": 0, "poster": ""},
    ]

    def mock_get_movies_paginated(user_id, **kwargs):
        req_rating = kwargs.get("rating")
        filtered = [m for m in mock_db if req_rating is None or m["rating"] == req_rating]
        return filtered, len(filtered)

    monkeypatch.setattr("routes.main.get_movies_paginated", mock_get_movies_paginated)

    with app.test_request_context("/api/movies?rating=3"):
        login_user(MockUser())
        from routes.main import api_movies
        resp = api_movies()
        data = resp.get_json()
        assert data["total_count"] == 1
        assert data["movies"][0]["rating"] == 3

    with app.test_request_context("/api/movies?rating=2"):
        login_user(MockUser())
        from routes.main import api_movies
        resp = api_movies()
        data = resp.get_json()
        assert data["total_count"] == 1
        assert data["movies"][0]["rating"] == 2



def test_public_profile_only_returns_public_fields(client, monkeypatch):
    monkeypatch.setattr("database._fetch_users_by", lambda *args: [
        {"id": 7, "username": "movie-fan", "email": "fan@example.com", "password": "stored-hash"},
    ])

    response = client.get("/users/movie-fan")

    assert response.status_code == 200
    assert response.get_json() == [{"id": 7, "username": "movie-fan"}]


def test_missing_friend_profile_returns_404(monkeypatch):
    from werkzeug.exceptions import NotFound

    monkeypatch.setattr("routes.profile.get_user_id", lambda username: [])
    with app.test_request_context("/profile/missing"):
        login_user(MockUser())
        with pytest.raises(NotFound):
            profile_friend("missing")

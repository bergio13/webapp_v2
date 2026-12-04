from app import app
from flask_login import login_user
from database import get_taste_match

class MockUser:
    is_authenticated = True
    id = 1
    username = 'gio'
    def is_active(self): return True
    def is_anonymous(self): return False
    def get_id(self): return '1'

def test_get_taste_match_structure():
    match = get_taste_match(1, 16)
    assert isinstance(match, dict)
    assert "match_percent" in match
    assert "shared_count" in match
    assert "shared_movies" in match
    assert "mutual_favorites" in match
    assert "biggest_debates" in match
    assert "recommendations_for_you" in match
    assert "recommendations_for_friend" in match
    assert "genre_comparison" in match
    assert "library_overlap" in match
    assert "rating_similarity" in match
    assert "agreement_rate" in match
    assert "harsher_critic" in match

def test_get_taste_match_shared_pair(monkeypatch):
    movie = {"movie": "Arrival", "director": "Denis Villeneuve", "p_year": 2016, "genre": "Sci-Fi"}
    libraries = {1: [dict(movie, rating=5)], 2: [dict(movie, rating=4)]}
    monkeypatch.setattr("database.get_movies", libraries.__getitem__)

    match = get_taste_match(1, 2)
    assert match["shared_count"] > 0
    assert len(match["shared_movies"]) == match["shared_count"]
    assert 0 <= match["match_percent"] <= 100
    assert 0 <= match["agreement_rate"] <= 100

def test_compare_route_renders(monkeypatch):
    monkeypatch.setattr("routes.social.get_user_name", lambda username: [{"id": 2, "username": username}])
    with app.test_request_context('/compare/film-fan'):
        login_user(MockUser())
        from routes.social import compare_taste
        html = compare_taste('film-fan')
        assert "TASTE_SYNC_PROTOCOL.db" in html
        assert "SYNC INDEX" in html
        assert "SHARED FILMS" in html
        assert "GENRE SYNERGY" in html
        assert "MUTUAL FAVORITES" not in html
        assert "RECOMMENDATIONS" not in html
        assert "CINEMATIC SOULMATES" not in html

def test_format_display_title():
    from utils import format_display_title, clean_and_format
    assert format_display_title("superstore, Season 4") == "Superstore, Season 4"
    assert format_display_title("superstore, Season 2") == "Superstore, Season 2"
    assert format_display_title("superstore") == "Superstore"
    assert format_display_title("marty supreme") == "Marty Supreme"
    assert format_display_title("Superstore, Season 4") == "Superstore, Season 4"
    assert clean_and_format("superstore") == "Superstore"
    assert clean_and_format("marty supreme") == "Marty Supreme"

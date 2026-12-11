"""Tests for the upgraded Edit Movie page and database helpers."""
from types import SimpleNamespace
from unittest.mock import Mock

from werkzeug.security import generate_password_hash

import database


def _login_user(client, monkeypatch, user_id=12):
    user = {
        "id": user_id,
        "username": "cinephile",
        "email": "cinephile@example.com",
        "password": generate_password_hash("test password"),
    }
    monkeypatch.setattr("auth.auth.load_users_from_email", lambda email: [user])
    monkeypatch.setattr("app.get_user_by_id", lambda uid: [user])
    res = client.post("/login", data={"email": user["email"], "password": "test password"})
    assert res.status_code == 302
    return user


def _sample_entry(**overrides):
    base = {
        "id": 42,
        "movie": "Arrival",
        "director": "Denis Villeneuve",
        "genre": "Drama, Science Fiction",
        "p_year": 2016,
        "v_date": "2025-11-10",
        "rating": 5,
        "rewatch": 1,
        "cinema": 1,
        "tv_show": 0,
        "poster": "https://image.tmdb.org/t/p/w500/arrival.jpg",
    }
    base.update(overrides)
    return base


def test_get_movie_by_id_filters_by_owner(monkeypatch):
    query = Mock()
    for method in ("select", "eq"):
        getattr(query, method).return_value = query
    query.execute.return_value = SimpleNamespace(data=[{
        "lista_id": 42,
        "movie": "Arrival",
        "director": "Denis Villeneuve",
        "genre": "Sci-Fi",
        "p_year": 2016,
        "v_date": "2025-11-10",
        "rating": 5,
        "rewatch": True,
        "cinema": 1,
        "tv_show": 0,
        "poster": "https://image.tmdb.org/t/p/w500/arrival.jpg",
    }])
    db_client = Mock()
    db_client.table.return_value = query
    monkeypatch.setattr(database, "client", db_client)

    entry = database.get_movie_by_id(42, 12)
    assert entry["id"] == 42
    assert entry["movie"] == "Arrival"
    assert entry["cinema"] == 1
    assert entry["rewatch"] == 1
    assert entry["tv_show"] == 0


def test_update_movie_includes_optional_extended_fields(monkeypatch):
    query = Mock()
    for method in ("update", "eq"):
        getattr(query, method).return_value = query
    query.execute.return_value = SimpleNamespace(data=[{"lista_id": 42}])
    db_client = Mock()
    db_client.table.return_value = query
    monkeypatch.setattr(database, "client", db_client)

    ok = database.update_movie(
        42, 12, "Arrival", "Denis Villeneuve", 2016, 5, "poster.jpg", "0",
        v_date="2025-11-12", genre="Sci-Fi, Drama", cinema=True, rewatch=False,
    )
    assert ok is True
    payload = query.update.call_args.args[0]
    assert payload["v_date"] == "2025-11-12"
    assert payload["genre"] == "Sci-Fi, Drama"
    assert payload["cinema"] == 1
    assert payload["rewatch"] == 0


def test_edit_movie_get_loads_full_entry_from_db(client, monkeypatch):
    _login_user(client, monkeypatch)
    monkeypatch.setattr("routes.movies.get_movie_by_id", lambda mid, uid: _sample_entry() if (mid, uid) == (42, 12) else None)

    res = client.get("/edit_movie?movie_id=42")
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert "Arrival" in html
    assert "Denis Villeneuve" in html
    assert "Drama, Science Fiction" in html
    assert "2025-11-10" in html
    assert "https://image.tmdb.org/t/p/w500/arrival.jpg" in html
    assert "_edit_movie.css" in html
    assert "[ EDIT_MOVIE ]" not in html


def test_edit_movie_get_returns_404_for_missing_entry(client, monkeypatch):
    _login_user(client, monkeypatch)
    monkeypatch.setattr("routes.movies.get_movie_by_id", lambda mid, uid: None)

    res = client.get("/edit_movie?movie_id=999")
    assert res.status_code == 404


def test_edit_movie_post_preserves_poster_without_tmdb_lookup(client, monkeypatch):
    _login_user(client, monkeypatch)
    monkeypatch.setattr("routes.movies.get_movie_by_id", lambda mid, uid: _sample_entry())
    tmdb_called = Mock(side_effect=AssertionError("TMDB should not be called on plain edit"))
    monkeypatch.setattr("routes.movies.tmdb_service.get_movie_details", tmdb_called)

    captured = {}

    def fake_update(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return True

    monkeypatch.setattr("routes.movies.update_movie", fake_update)

    res = client.post("/edit_movie", data={
        "edit_form": "1",
        "movie_id": "42",
        "movie": "Arrival",
        "director": "Denis Villeneuve",
        "year": "2016",
        "date": "2025-11-12",
        "rating": "4",
        "genre": "Drama, Sci-Fi",
        "tv": "0",
        "cinema": "1",
        "next": "/lista",
    })

    assert res.status_code == 303
    assert res.headers["Location"].endswith("/lista")
    assert captured["args"][5] == 4
    assert captured["args"][6] == "https://image.tmdb.org/t/p/w500/arrival.jpg"
    assert captured["kwargs"] == {
        "v_date": "2025-11-12",
        "genre": "Drama, Sci-Fi",
        "cinema": True,
        "rewatch": False,
    }


def test_edit_movie_post_uses_tmdb_rematch_poster_and_rejects_external_next(client, monkeypatch):
    _login_user(client, monkeypatch)
    monkeypatch.setattr("routes.movies.get_movie_by_id", lambda mid, uid: _sample_entry())
    monkeypatch.setattr(
        "routes.movies.tmdb_service.get_movie_details",
        lambda *args, **kwargs: {"genre": "Science Fiction, Mystery", "poster": "https://image.tmdb.org/t/p/w500/new.jpg"},
    )
    captured = {}

    def fake_update(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return True

    monkeypatch.setattr("routes.movies.update_movie", fake_update)

    res = client.post("/edit_movie", data={
        "edit_form": "1",
        "movie_id": "42",
        "movie": "Arrival",
        "director": "Denis Villeneuve",
        "year": "2016",
        "date": "2025-11-12",
        "rating": "5",
        "genre": "",
        "tv": "0",
        "tmdb_id": "329865",
        "poster_url": "https://image.tmdb.org/t/p/w500/rematched.jpg",
        "next": "//evil.example/phish",
    })

    assert res.status_code == 303
    assert res.headers["Location"].endswith("/home")
    assert captured["args"][6] == "https://image.tmdb.org/t/p/w500/rematched.jpg"
    assert captured["kwargs"]["genre"] == "Science Fiction, Mystery"


def test_edit_movie_post_validates_fields_and_preserves_inputs(client, monkeypatch):
    _login_user(client, monkeypatch)
    monkeypatch.setattr("routes.movies.get_movie_by_id", lambda mid, uid: _sample_entry())

    res = client.post("/edit_movie", data={
        "edit_form": "1",
        "movie_id": "42",
        "movie": "",
        "director": "Custom Director",
        "year": "99",
        "date": "not-a-date",
        "rating": "9",
        "genre": "Noir",
        "tv": "0",
    })

    assert res.status_code == 400
    html = res.get_data(as_text=True)
    assert "Enter a title." in html
    assert "Enter a four-digit release year" in html
    assert "Choose a rating from 1 to 5." in html
    assert "Enter a valid watch date." in html
    assert "Custom Director" in html
    assert "Noir" in html

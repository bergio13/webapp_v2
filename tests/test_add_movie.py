from unittest.mock import Mock

from werkzeug.security import generate_password_hash

from services import tmdb_service


def test_tv_series_seasons_uses_one_request_for_all_posters(monkeypatch):
    response = Mock()
    response.json.return_value = {
        "poster_path": "/show.jpg",
        "created_by": [{"name": "Creator"}],
        "genres": [{"name": "Drama"}],
        "seasons": [
            {"season_number": 0, "name": "", "air_date": None, "poster_path": None},
            {
                "season_number": 2, "name": "The Crossing", "air_date": "2021-08-05",
                "episode_count": 8, "poster_path": "/season.jpg",
            },
        ],
    }
    get = Mock(return_value=response)
    monkeypatch.setattr(tmdb_service.requests, "get", get)
    series = tmdb_service.get_tv_series_seasons(997451)
    assert tmdb_service.get_tv_series_seasons(997451) == series
    get.assert_called_once()
    assert get.call_args.args[0].endswith("/tv/997451")
    assert get.call_args.kwargs["params"]["append_to_response"] == "credits"
    assert series["director"] == "Creator"
    assert series["poster"] == "https://image.tmdb.org/t/p/w500/show.jpg"
    assert series["seasons"] == [
        {
            "number": 2, "name": "The Crossing", "year": "2021",
            "episode_count": 8, "poster": "https://image.tmdb.org/t/p/w500/season.jpg",
        },
        {"number": 0, "name": "Specials", "year": "", "episode_count": None, "poster": None},
    ]


def test_tv_series_uses_director_credit_when_no_creator_is_listed(monkeypatch):
    response = Mock()
    response.json.return_value = {"credits": {"crew": [
        {"job": "Executive Producer", "name": "Producer"},
        {"job": "Director", "name": "Director"},
    ]}}
    monkeypatch.setattr(tmdb_service.requests, "get", Mock(return_value=response))

    assert tmdb_service.get_tv_series_seasons(997453)["director"] == "Director"


def test_confirmed_movie_does_not_fall_back_to_another_match(monkeypatch):
    details = Mock(side_effect=RuntimeError("TMDB unavailable"))
    search = Mock()
    monkeypatch.setattr(tmdb_service.movie_api, "details", details)
    monkeypatch.setattr(tmdb_service.movie_api, "search", search)

    assert tmdb_service.get_movie_details("Confirmed title", tmdb_id=997452, exact_only=True) is None
    details.assert_called_once_with(997452)
    search.assert_not_called()


def test_add_movie_requires_explicit_rating_before_writing(client, monkeypatch):
    user = {
        "id": 12,
        "username": "movie-fan",
        "email": "fan@example.com",
        "password": generate_password_hash("test password"),
    }
    monkeypatch.setattr("auth.auth.load_users_from_email", lambda email: [user])
    monkeypatch.setattr("app.get_user_by_id", lambda user_id: [user])
    insert_movie = Mock()
    monkeypatch.setattr("routes.movies.insert_movies", insert_movie)
    assert client.post("/login", data={"email": user["email"], "password": "test password"}).status_code == 302

    response = client.post(
        "/add_movie",
        data={"mode": "manual", "title": "Manual film", "date": "2026-12-05", "tv": "0"},
    )

    assert response.status_code == 400
    assert b"Choose a rating." in response.data
    assert b'value="Manual film"' in response.data
    insert_movie.assert_not_called()


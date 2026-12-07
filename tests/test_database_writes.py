from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from werkzeug.security import generate_password_hash

import database


@pytest.fixture
def database_query(monkeypatch):
    query = Mock()
    for method in ("select", "update", "delete", "eq", "or_", "in_"):
        getattr(query, method).return_value = query
    client = Mock()
    client.table.return_value = query
    monkeypatch.setattr(database, "client", client)
    return client, query


def test_movie_removal_filters_by_owner(database_query):
    client, query = database_query
    query.execute.return_value = SimpleNamespace(data=[{"lista_id": 9}])

    assert database.remove_movie_by_id(9, 12) is True
    client.table.assert_called_once_with("lista")
    assert query.eq.call_args_list == [call("lista_id", 9), call("parent_id", 12)]


def test_movie_update_reports_no_matching_row(database_query):
    _, query = database_query
    query.execute.return_value = SimpleNamespace(data=[])

    assert database.update_movie(9, 12, "Arrival", "Villeneuve", 2016, 5, "poster", "1") is False
    assert query.eq.call_args_list == [call("lista_id", 9), call("parent_id", 12)]
    assert query.update.call_args.args[0]["tv_show"] == 1


def test_shared_watchlist_directory_loads_only_participants(database_query):
    client, query = database_query
    query.execute.side_effect = [
        SimpleNamespace(data=[
            {"user1_id": 12, "user2_id": None},
            {"user1_id": 12, "user2_id": 20},
            {"user1_id": 11, "user2_id": 12},
            {"user1_id": 20, "user2_id": 12},
            {"user1_id": 30, "user2_id": 40},
        ]),
        SimpleNamespace(data=[{"id": 11, "username": "Zoe"}, {"id": 20, "username": "ash"}]),
    ]

    assert database.get_shared_watchlist_partners("12") == [
        {"id": 20, "username": "ash"}, {"id": 11, "username": "Zoe"},
    ]
    assert client.table.call_args_list == [call("watchlists"), call("users")]
    assert query.select.call_args_list == [call("user1_id,user2_id"), call("id,username")]
    query.or_.assert_called_once_with("user1_id.eq.12,user2_id.eq.12")
    query.in_.assert_called_once_with("id", [11, 20])


def test_watchlist_removal_filters_by_membership(database_query):
    client, query = database_query
    query.execute.side_effect = [
        SimpleNamespace(data=[{"id": 20}, {"id": 21}]),
        SimpleNamespace(data=[{"id": 9}]),
    ]

    assert database.remove_from_watchlist(9, 12) is True
    assert client.table.call_args_list == [call("watchlists"), call("watchlist_items")]
    query.or_.assert_called_once_with("user1_id.eq.12,user2_id.eq.12")
    query.in_.assert_called_once_with("watchlist_id", [20, 21])


def test_watchlist_removal_skips_write_without_membership(database_query):
    _, query = database_query
    query.execute.return_value = SimpleNamespace(data=[])

    assert database.remove_from_watchlist(9, 12) is False
    query.delete.assert_not_called()


def test_empty_username_does_not_query_all_users(database_query):
    client, _ = database_query

    assert database.get_user_name("") == []
    client.table.assert_not_called()


@pytest.mark.parametrize("removed, status", [(True, 200), (False, 404)])
def test_movie_removal_reports_database_result(client, monkeypatch, removed, status):
    user = {
        "id": 12,
        "username": "movie-fan",
        "email": "fan@example.com",
        "password": generate_password_hash("test password"),
    }
    monkeypatch.setattr("auth.auth.load_users_from_email", lambda email: [user])
    monkeypatch.setattr("app.get_user_by_id", lambda user_id: [user])
    remove_movie = Mock(return_value=removed)
    monkeypatch.setattr("routes.movies.remove_movie_by_id", remove_movie)

    login = client.post("/login", data={"email": user["email"], "password": "test password"})
    assert login.status_code == 302

    response = client.post("/remove_movie", json={"movie_id": 9})

    assert response.status_code == status
    assert response.get_json()["success"] is removed
    remove_movie.assert_called_once_with(9, 12)

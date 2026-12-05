from datetime import date
import re
from threading import Thread
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, unquote, urlsplit

import dotenv
import pytest
import supabase
from playwright.sync_api import Page, expect
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

EMAIL = "viewer@example.com"
PASSWORD = "browser-only-password"
FRIEND_NAME = "O'Neil <Film>"
RESULT_TITLE = 'A Trip <North> & "Home"'
RESULT_DIRECTOR = "Jo O'Neil <Director>"
MOVIE = {
    "id": 101,
    "title": "Arrival",
    "director": "Denis Villeneuve",
    "year": 2016,
    "type": "movie",
    "genre": "Science Fiction",
    "poster": "/static/icona1.png",
}


class InMemoryQuery:
    def __init__(self, rows, id_column):
        self.rows = rows
        self.id_column = id_column
        self.filters = []
        self.payload = None
        self.sort = None
        self.window = slice(None)

    def select(self, columns, *, count=None):
        return self

    def insert(self, payload):
        self.payload = payload
        return self

    def eq(self, column, value):
        self.filters.append(lambda row: str(row.get(column)) == str(value))
        return self

    def is_(self, column, value):
        assert value == "null"
        self.filters.append(lambda row: row.get(column) is None)
        return self

    def gte(self, column, value):
        self.filters.append(lambda row: row[column] >= value)
        return self

    def lt(self, column, value):
        self.filters.append(lambda row: row[column] < value)
        return self

    def order(self, column, *, desc=False):
        self.sort = (column, desc)
        return self

    def range(self, start, end):
        self.window = slice(start, end + 1)
        return self

    def execute(self):
        if self.payload is not None:
            row = {**self.payload, self.id_column: len(self.rows) + 1}
            self.rows.append(row)
            return SimpleNamespace(data=[row])

        matching = [row for row in self.rows if all(match(row) for match in self.filters)]
        if self.sort:
            column, desc = self.sort
            matching.sort(key=lambda row: row[column], reverse=desc)
        return SimpleNamespace(data=matching[self.window], count=len(matching))


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    return {**browser_context_args, "service_workers": "block"}


@pytest.fixture
def app_url(monkeypatch):
    tables = {
        "users": [
            {"id": 1, "email": EMAIL, "username": "viewer",
             "password": generate_password_hash(PASSWORD)},
            {"id": 2, "email": "friend@example.com", "username": FRIEND_NAME},
        ],
        "lista": [],
        "friends": [],
        "watchlists": [],
        "watchlist_items": [],
    }

    def table(name):
        return InMemoryQuery(tables[name], "lista_id" if name == "lista" else "id")

    monkeypatch.setenv("SUPABASEURL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASEKEY", "browser-test-key")
    monkeypatch.setenv("FLASK_SECRET_KEY", "browser-test-secret")
    monkeypatch.delenv("TMDB_API_KEY", raising=False)
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.setattr(supabase, "create_client", lambda *args: SimpleNamespace(table=table))

    import database
    from app import create_app
    from services import tmdb_service

    monkeypatch.setattr(database, "client", SimpleNamespace(table=table))

    monkeypatch.setattr(
        tmdb_service,
        "search_titles",
        lambda query, is_tv=False: [MOVIE] if not is_tv and query.lower() in "arrival" else [],
    )
    monkeypatch.setattr(tmdb_service, "get_movie_details", lambda *args, **kwargs: MOVIE)
    monkeypatch.setattr(tmdb_service, "get_director_by_id", lambda *args: MOVIE["director"])

    app = create_app()
    app.config.update(TESTING=True, MAIL_SUPPRESS_SEND=True)
    with make_server("127.0.0.1", 0, app) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def signed_in_page(page: Page, app_url):
    def local_requests_only(route):
        if route.request.url.startswith(app_url + "/"):
            route.continue_()
        else:
            route.abort()

    page.route("**/*", local_requests_only)
    page.add_locator_handler(
        page.get_by_role("button", name="Close Announcement"),
        lambda button: button.click(),
    )

    page.goto(f"{app_url}/login")
    page.locator("input[name=email]").fill(EMAIL)
    page.locator("input[name=password]").fill(PASSWORD)
    page.get_by_role("button", name="Login", exact=True).click()
    expect(page).to_have_url(f"{app_url}/home")
    return page


def test_signed_in_viewer_can_add_a_movie(signed_in_page, app_url):
    page = signed_in_page
    page.goto(f"{app_url}/add_movie")
    page.get_by_label("Title", exact=True).fill(MOVIE["title"][:3])
    page.locator("#autocomplete-list").get_by_text(MOVIE["title"], exact=False).click()
    expect(page.get_by_label("Director (optional)")).to_have_value(MOVIE["director"])
    page.get_by_label("Watch Date").fill(date.today().isoformat())
    page.get_by_role("radio", name="Masterpiece").click()
    page.get_by_role("button", name="[ SUBMIT ]", exact=True).click()
    expect(page.get_by_text("Movie added", exact=True)).to_be_visible()

    page.get_by_role("link", name="Library", exact=True).click()
    expect(page).to_have_url(f"{app_url}/lista")

    page.get_by_role("button", name="Table View").click()
    movie = page.get_by_role("link", name=re.compile(r"^Arrival$", re.IGNORECASE))
    movie_row = page.get_by_role("row").filter(has=movie)
    expect(movie_row).to_have_count(1)
    expect(movie_row).to_be_visible()
    expect(movie_row).to_contain_text(str(MOVIE["year"]))
    expect(movie_row).to_contain_text(MOVIE["director"].upper())


@pytest.mark.parametrize("friend_view", [False, True], ids=["personal", "friend"])
def test_filtered_library_displays_movie_fields_as_text(
    signed_in_page, app_url, monkeypatch, friend_view
):
    page = signed_in_page
    movie = {
        "id": 41,
        "movie": RESULT_TITLE,
        "director": RESULT_DIRECTOR,
        "genre": "Drama",
        "p_year": 2016,
        "v_date": "2026-01-15",
        "rating": 9,
        "rewatch": 1,
        "tv_show": 0,
        "cinema": 1,
        "poster": "/static/icona1.png",
    }
    initial_movie = {**movie, "movie": "Initial Title", "v_date": date(2026, 1, 15)}
    monkeypatch.setattr(
        "routes.main.get_movies_paginated", lambda *args, **kwargs: ([initial_movie], 1)
    )
    missing_poster_movie = {
        **movie, "id": 42, "movie": "Missing Poster", "poster": "ftp://example.invalid/poster"
    }
    page.route(
        "**/api/movies?*",
        lambda route: route.fulfill(json={
            "movies": [movie, missing_poster_movie], "total_count": 2, "has_next": False
        }),
    )
    path = "/list/" + quote(FRIEND_NAME, safe="") if friend_view else "/lista"
    assert page.goto(f"{app_url}{path}").ok

    navigation = page.locator(".cyber-deck-heading")
    initial_card = page.locator(".library-card").filter(has_text="INITIAL TITLE")
    expect(initial_card).to_be_visible()
    expect(page.locator(".table-lista1 tbody tr")).to_contain_text("INITIAL TITLE")
    expect(initial_card.get_by_title("Remove Movie")).to_have_count(int(not friend_view))
    expect(page.get_by_title("Add New Entry")).to_have_count(int(not friend_view))
    if friend_view:
        expect(page.locator(".meta-dbname")).to_have_text(f"{FRIEND_NAME.upper()}_LIST.db")
        expect(page.locator("body")).to_have_class(re.compile(r"\blist_page_friend_theme\b"))
        expect(page.locator("canvas#canvas")).to_have_count(1)
        expect(navigation.get_by_role("link", name="PROFILE")).to_have_count(1)
        expect(navigation.get_by_role("link", name="COMPARE")).to_have_count(1)
        expect(navigation.get_by_role("link", name="WATCHLIST")).to_have_count(0)
    else:
        expect(page.locator(".meta-dbname")).to_have_text("WATCHED_LIST.db")
        expect(page.locator("canvas#canvas")).to_have_count(0)
        expect(navigation.get_by_role("link", name="WATCHLIST")).to_have_attribute("href", "/watchlist")

    with page.expect_request(lambda request: "/api/movies?" in request.url) as request:
        page.locator("#movie-search-input").fill("Trip")
    params = parse_qs(urlsplit(request.value.url).query)
    assert params["search"] == ["Trip"]
    assert params.get("username") == ([FRIEND_NAME] if friend_view else None)

    title = RESULT_TITLE.upper()
    card = page.locator(".library-card").filter(has_text=title)
    expect(card.locator(".card-title")).to_have_text(title)
    expect(card.locator(".card-meta")).to_contain_text(RESULT_DIRECTOR.upper())
    expect(card.locator("img")).to_have_attribute("alt", RESULT_TITLE)
    expect(card.locator("img")).to_have_attribute("src", app_url + "/static/icona1.png")
    missing_poster = page.locator(".library-card").filter(has_text="MISSING POSTER").locator("img")
    expect(missing_poster).to_have_attribute("src", re.compile(r"^https://placehold\.co/"))
    expect(card.get_by_title("Masterpiece")).to_be_visible()
    expect(card.get_by_title("Cinema")).to_have_count(1)
    expect(card.get_by_title("Rewatch")).to_have_count(1)
    href = card.locator(".card-title").get_attribute("href")
    assert parse_qs(urlsplit(href).query)["title"] == [RESULT_TITLE]

    page.get_by_role("button", name="Table View").click()
    row = page.get_by_role("row").filter(has_text=title)
    expect(row.get_by_role("link", name=title, exact=True)).to_be_visible()
    expect(row).to_contain_text(RESULT_DIRECTOR.upper())
    expect(row.get_by_title("Masterpiece")).to_be_visible()

    if friend_view:
        expect(row.get_by_role("button", name="X", exact=True)).to_have_count(0)
    else:
        page.route("**/remove_movie", lambda route: route.fulfill(json={"success": True}))
        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_request(lambda request: request.url.endswith("/remove_movie")) as removal:
            row.get_by_role("button", name="X", exact=True).click()
        assert removal.value.post_data_json == {"movie_id": 41}
        assert removal.value.headers["x-csrftoken"]
        expect(row).to_have_count(0)


def test_friend_search_renders_names_and_search_terms_as_text(signed_in_page, app_url):
    page = signed_in_page

    def search(route):
        query = parse_qs(urlsplit(route.request.url).query)["q"][0]
        users = [
            {
                "id": 2, "username": FRIEND_NAME, "film_count": 4,
                "cinephile_level": 1, "is_following": False,
            },
            {
                "id": 3, "username": "Already Followed", "film_count": 12,
                "cinephile_level": 1, "is_following": True,
            },
        ]
        route.fulfill(json=users if query == "Cinema" else [])

    page.route("**/api/users/search?*", search)
    page.route("**/api/follow_ajax", lambda route: route.fulfill(json={"success": True}))
    assert page.goto(f"{app_url}/friends").ok
    page.get_by_role("tab", name=re.compile("CONNECTIONS")).click()
    search_box = page.locator("#liveSearchInput")
    query = 'Missing <Name> & "Friends"'
    search_box.fill(query)
    expect(page.locator(".search-no-match")).to_have_text(f'> No cinephiles matching "{query}"')
    search_box.fill("Cinema")

    item = page.locator(".search-live-item").filter(has_text=FRIEND_NAME)
    expect(item.locator(".search-user-name")).to_have_text(FRIEND_NAME)
    profile_href = item.get_by_role("link").get_attribute("href")
    assert unquote(urlsplit(profile_href).path) == f"/profile/{FRIEND_NAME}"
    following_item = page.locator(".search-live-item").filter(has_text="Already Followed")
    expect(following_item).to_contain_text("[ FOLLOWING ]")

    with page.expect_request(lambda request: request.url.endswith("/api/follow_ajax")) as follow:
        item.get_by_role("button", name="[ + FOLLOW ]", exact=True).click()
    assert follow.value.post_data_json == {"user_id": "2", "username": FRIEND_NAME}
    expect(item.locator(".btn-live-following")).to_contain_text("FOLLOWING")


def test_friend_activity_uses_literal_fields_in_actions(signed_in_page, app_url, monkeypatch):
    page = signed_in_page
    movie = {
        "movie": RESULT_TITLE,
        "director": RESULT_DIRECTOR,
        "p_year": 2016,
        "rating": 4,
        "poster": "/static/icona1.png",
        "cinema": 0,
        "rewatch": 0,
        "tv_show": 1,
        "f_username": FRIEND_NAME,
    }
    friend = {"user_id": 2, "f_username": FRIEND_NAME, "sync_score": None, "last_log": movie}
    monkeypatch.setattr("routes.social.get_friend_activity", lambda *args, **kwargs: [movie])
    monkeypatch.setattr("routes.social.get_enriched_friends", lambda user_id: [friend])
    page.route("**/api/media_details?*", lambda route: route.fulfill(json={"success": False}))
    page.route("**/api/watchlist/add_ajax", lambda route: route.fulfill(json={"success": True}))
    page.route("**/api/unfollow_ajax", lambda route: route.fulfill(json={"success": True}))
    assert page.goto(f"{app_url}/friends").ok

    activity = page.locator(".activity-card-item")
    activity.hover()
    with page.expect_request(lambda request: "/api/media_details?" in request.url) as drawer:
        activity.get_by_role("heading", name=RESULT_TITLE.upper(), exact=True).click()
    drawer_params = parse_qs(urlsplit(drawer.value.url).query)
    assert drawer_params["title"] == [RESULT_TITLE]
    assert drawer_params["is_tv"] == ["1"]
    page.keyboard.press("Escape")

    activity.hover()
    with page.expect_request(lambda request: request.url.endswith("/api/watchlist/add_ajax")) as add:
        activity.get_by_role("button", name="[ + WATCHLIST ]", exact=True).click()
    assert add.value.post_data_json == {
        "title": RESULT_TITLE, "director": RESULT_DIRECTOR, "year": "2016", "media_type": "tv"
    }
    expect(activity.get_by_role("button", name=re.compile("IN WATCHLIST"))).to_be_visible()

    page.get_by_role("tab", name=re.compile("CONNECTIONS")).click()
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_request(lambda request: request.url.endswith("/api/unfollow_ajax")) as unfollow:
        page.get_by_role("button", name=f"Unfollow {FRIEND_NAME}", exact=True).click()
    assert unfollow.value.post_data_json == {"user_id": "2", "username": FRIEND_NAME}
    expect(page.locator(".friend-dossier-card")).to_have_count(0)

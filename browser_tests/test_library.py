from datetime import date, datetime, timezone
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


SHOW = {
    "id": 202, "title": "Northbound", "year": 2018, "type": "tv", "poster": "/static/icona1.png",
}
SOLO = {
    "id": 203, "title": "One Season", "year": 2020, "type": "tv", "poster": "/static/icona1.png",
}
UNAVAILABLE = {
    "id": 204, "title": "No Seasons Available", "year": 2021, "type": "tv", "poster": "/static/icona1.png",
}
SEASON_POSTER = "/static/icons/icon-192x192.png"
SEASONS = [
    {"number": 1, "name": "Season 1", "year": "2018", "episode_count": 8, "poster": None},
    {"number": 2, "name": "The Crossing", "year": "2019", "episode_count": 9, "poster": SEASON_POSTER},
    {"number": 0, "name": "Specials", "year": "2020", "episode_count": 2, "poster": None},
]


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
            # Exercise sign-in with Werkzeug 2.3's default hash format.
            {"id": 1, "email": EMAIL, "username": "viewer",
             "password": generate_password_hash(PASSWORD, method="pbkdf2:sha256:600000")},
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
        lambda query, **kwargs: [
            item for item in (MOVIE, SHOW, SOLO, UNAVAILABLE) if query.lower() in item["title"].lower()
        ],
    )

    def series_seasons(series_id):
        if series_id in (SHOW["id"], SOLO["id"]):
            return {
                "poster": SHOW["poster"],
                "director": "A Director" if series_id == SHOW["id"] else None,
                "genre": "Drama",
                "seasons": SEASONS if series_id == SHOW["id"] else SEASONS[:1],
            }
        return None

    monkeypatch.setattr(tmdb_service, "get_tv_series_seasons", series_seasons)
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
    # Start these flows as a viewer who has already dismissed the release announcement.
    page.add_init_script("""
        document.addEventListener("DOMContentLoaded", () => {
            window.closeWhatsNew?.();
        }, { once: true });
    """)

    page.goto(f"{app_url}/login")
    page.locator("input[name=email]").fill(EMAIL)
    page.locator("input[name=password]").fill(PASSWORD)
    page.get_by_role("button", name="Login", exact=True).click()
    expect(page).to_have_url(f"{app_url}/home")
    return page


def test_fullscreen_menu_keeps_focus_and_theme_controls(signed_in_page, app_url):
    page = signed_in_page
    page.emulate_media(color_scheme="light", reduced_motion="reduce")
    page.set_viewport_size({"width": 1280, "height": 720})
    trigger = page.get_by_role("button", name="MENU", exact=True)
    menu = page.get_by_role("dialog", name="Navigation menu")

    expect(menu).to_be_hidden()
    expect(page.get_by_role("navigation", name="Primary")).to_be_hidden()
    expect(page.get_by_role("link", name="Kineto landing page")).to_have_attribute("href", "/")
    page.evaluate("window.scrollTo(0, 300)")
    scroll_before_open = page.evaluate("window.scrollY")
    assert scroll_before_open > 0

    expect(trigger).to_be_enabled()
    trigger.press("Enter")
    expect(page.locator("#site-menu-open")).to_have_attribute("aria-expanded", "true")
    expect(menu.get_by_role("button", name="CLOSE", exact=True)).to_be_focused()
    expect(menu).to_have_css("background-color", "rgb(16, 16, 17)")
    expect(page.locator("html")).to_have_css("overflow", "hidden")
    assert menu.bounding_box() == {"x": 0, "y": 0, "width": 1280, "height": 720}
    assert page.evaluate("window.scrollY") == scroll_before_open

    theme_toggle = menu.locator(".site-nav-bar").get_by_role("button", name="Switch to dark mode")
    expect(theme_toggle).to_be_in_viewport(ratio=1)
    page.keyboard.press("Shift+Tab")
    expect(theme_toggle).to_be_focused()
    page.keyboard.press("Tab")
    expect(menu.get_by_role("button", name="CLOSE", exact=True)).to_be_focused()
    page.keyboard.press("Tab")
    home = menu.get_by_role("link", name=re.compile(r"^home$", re.I))
    expect(home).to_be_focused()
    expect(home).to_have_attribute("aria-current", "page")
    expect(menu.get_by_role("link", name="Profile")).to_have_attribute("href", "/profile")

    theme_toggle.click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(menu).to_have_css("background-color", "rgb(16, 16, 17)")
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(trigger).to_have_attribute("aria-expanded", "false")
    expect(trigger).to_be_focused()
    assert page.evaluate("window.scrollY") == scroll_before_open

    page.goto(f"{app_url}/watchlist")
    trigger.click()
    library = menu.get_by_role("link", name="Library")
    expect(library).to_have_attribute("aria-current", "page")
    library.click()
    expect(page).to_have_url(f"{app_url}/lista")
    expect(menu).to_be_hidden()


def test_landing_defaults_to_dark_and_honors_saved_light_theme(page: Page, app_url):
    page.route(re.compile(r"^https://"), lambda route: route.abort())
    page.emulate_media(color_scheme="light", reduced_motion="reduce")

    page.goto(f"{app_url}/")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(page.locator(".glass-gate")).to_have_css("background-color", "rgba(20, 25, 35, 0.4)")
    expect(page.get_by_text("Private Archive", exact=True)).to_have_count(0)

    page.evaluate("localStorage.setItem('kineto_theme', 'light')")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    expect(page.locator(".glass-gate")).to_have_css("background-color", "rgb(252, 249, 255)")

    page.evaluate("localStorage.removeItem('kineto_theme')")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")


def test_fullscreen_menu_fits_mobile_and_short_viewports(page: Page, app_url):
    page.route(re.compile(r"^https://"), lambda route: route.abort())
    page.emulate_media(reduced_motion="reduce")
    page.set_viewport_size({"width": 320, "height": 640})
    page.clock.install()
    page.goto(f"{app_url}/")
    trigger = page.get_by_role("button", name="MENU", exact=True)
    expect(trigger).to_have_count(0)
    page.goto(f"{app_url}/login")
    trigger.click()

    menu = page.get_by_role("dialog", name="Navigation menu")
    theme_toggle = menu.get_by_role("button", name=re.compile(r"Switch to (light|dark) mode"))
    expect(theme_toggle).to_be_in_viewport(ratio=1)
    primary = menu.get_by_role("navigation", name="Primary")
    expect(primary.get_by_role("link")).to_have_text(
        ["Home", "Friends", "Library", "Discover", "Account"], ignore_case=True
    )
    assert primary.locator("a > svg").evaluate_all(
        "icons => icons.map(icon => icon.dataset.icon)"
    ) == ["space-station-moon-alt", "cat", "sunglasses", "space-shuttle", "alien-monster"]
    account = primary.get_by_role("link", name="Account")
    expect(account).to_have_attribute("href", "/login")
    expect(account).to_have_attribute("aria-current", "page")
    expect(account).to_be_in_viewport(ratio=1)
    assert menu.bounding_box() == {"x": 0, "y": 0, "width": 320, "height": 640}

    page.clock.run_for(1300)
    expect(page.locator("#whats-new-overlay")).to_be_hidden()
    menu.get_by_role("button", name="CLOSE", exact=True).click()
    expect(menu).to_be_hidden()
    trigger.click()
    expect(menu).to_be_visible()

    page.set_viewport_size({"width": 680, "height": 240})
    account.focus()
    expect(account).to_be_in_viewport(ratio=1)
    assert menu.locator(".site-menu-scroll").evaluate("element => element.scrollTop") > 0
    expect(theme_toggle).to_be_in_viewport(ratio=1)
    menu.get_by_role("button", name="CLOSE", exact=True).click()
    expect(trigger).to_be_focused()
    trigger.click()
    expect(primary.get_by_role("link", name="Home")).to_be_in_viewport(ratio=1)


def test_offline_fallback_can_open_the_fullscreen_menu(browser, app_url):
    with browser.new_context(service_workers="allow") as context:
        context.route(re.compile(r"^https://"), lambda route: route.abort())
        page = context.new_page()
        page.goto(f"{app_url}/offline")
        page.wait_for_function("navigator.serviceWorker.controller !== null")

        context.set_offline(True)
        page.goto(f"{app_url}/home")
        expect(page.get_by_role("heading", name="Signal Interrupted")).to_be_visible()
        page.get_by_role("button", name="MENU", exact=True).click()
        menu = page.get_by_role("dialog", name="Navigation menu")
        expect(menu).to_have_css("background-color", "rgb(16, 16, 17)")
        expect(menu.get_by_role("link", name="Account")).to_be_visible()


def test_signed_in_viewer_can_add_a_movie_and_find_it_in_discover(signed_in_page, app_url):
    page = signed_in_page
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{app_url}/add_movie")
    search = page.get_by_role("combobox", name="Title", exact=True)
    search.fill(MOVIE["title"][:3])
    expect(page.get_by_role("option", name=re.compile(MOVIE["title"]))).to_be_visible()
    search.press("ArrowDown")
    with page.expect_response(lambda response: "/api/director?" in response.url) as lookup:
        search.press("Enter")
    assert lookup.value.json()["director"] == MOVIE["director"]
    expect(page.get_by_role("heading", name=MOVIE["title"])).to_be_visible()
    expect(page.get_by_label("Watch date")).to_have_value(
        page.evaluate("new Date().toLocaleDateString('sv-SE')")
    )
    expect(page.get_by_role("radio", name="Mid")).to_have_attribute("aria-checked", "false")
    expect(page.get_by_text("Add director", exact=True)).to_be_hidden()
    controls = [
        page.get_by_role("radiogroup"),
        page.get_by_label("Watch date"),
        page.get_by_role("group", name="Media type"),
        page.get_by_label("Rewatch"),
        page.get_by_role("button", name="Save watch"),
    ]
    positions = [control.bounding_box()["y"] for control in controls]
    assert positions == sorted(positions) and len(set(positions)) == len(positions)
    expect(page.locator("#add-watch-form")).to_have_css("background-color", "rgba(0, 0, 0, 0)")
    expect(page.locator("#watch-title")).to_have_css("font-family", re.compile("VT323"))
    assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")
    page.get_by_role("button", name="Save watch").click()
    expect(page.get_by_text("Choose a rating.")).to_be_visible()

    page.get_by_role("radio", name="Masterpiece").click()
    page.get_by_role("button", name="Save watch").click()
    expect(page.get_by_text("Saved Arrival.", exact=True)).to_be_visible()
    expect(page.get_by_role("combobox", name="Title", exact=True)).to_have_value("")
    page.reload()

    page.goto(f"{app_url}/lista")
    page.get_by_role("button", name="Table View").click()
    movie = page.get_by_role("link", name=re.compile(r"^Arrival$", re.IGNORECASE))
    movie_row = page.get_by_role("row").filter(has=movie)
    expect(movie_row).to_have_count(1)
    expect(movie_row).to_be_visible()
    expect(movie_row).to_contain_text(str(MOVIE["year"]))
    expect(movie_row).to_contain_text(MOVIE["director"].upper())

    with page.expect_response(lambda response: "/api/discover/map?" in response.url) as reply:
        page.goto(f"{app_url}/discover")
    assert reply.value.ok
    expect(page.get_by_text("Follow your curiosity", exact=True)).to_have_count(0)
    page.get_by_role("button", name="Grid", exact=True).click()
    watched_card = page.get_by_role("article").filter(
        has=page.get_by_role("button", name="View Arrival details")
    )
    expect(watched_card.get_by_text("Watched", exact=True)).to_be_visible()


def choose_watch_title(page, query, result):
    page.get_by_role("combobox", name="Title", exact=True).fill(query)
    page.get_by_role("option", name=re.compile(result)).click()


@pytest.mark.parametrize(
    ("season_option", "poster"), [("The Crossing", SEASON_POSTER), ("Specials", SHOW["poster"])]
)
def test_tv_season_updates_preview_and_saved_library(signed_in_page, app_url, season_option, poster):
    page = signed_in_page
    page.goto(f"{app_url}/add_movie")
    choose_watch_title(page, "North", SHOW["title"])
    page.get_by_role("button", name=re.compile(r"Season 1.*2018.*8 episodes")).click()
    expect(page.locator("#watch-preview-poster")).to_have_attribute("src", SHOW["poster"])

    page.get_by_role("button", name="Change season").click()
    page.get_by_role("button", name=re.compile(season_option)).click()
    expect(page.locator("#watch-preview-season")).to_have_text(season_option)
    expect(page.locator("#watch-preview-poster")).to_have_attribute("src", poster)
    expect(page.get_by_label("Season number")).to_be_hidden()
    expect(page.get_by_text("Add director", exact=True)).to_be_hidden()

    page.get_by_role("radio", name="Great").click()
    page.get_by_role("button", name="Save watch").click()
    title = f"{SHOW['title']}, {season_option}"
    expect(page.get_by_text(f"Saved {title}.", exact=True)).to_be_visible()
    page.goto(f"{app_url}/lista")
    page.get_by_role("button", name="Table View").click()
    link = page.get_by_role("link", name=title.upper(), exact=True)
    row = page.get_by_role("row").filter(has=link)
    expect(row.get_by_role("img", name=title)).to_have_attribute("src", poster)
    expect(row).to_contain_text(str(SHOW["year"]))


def test_season_picker_ignores_response_for_previous_title(signed_in_page, app_url):
    page = signed_in_page
    page.add_init_script("""
        const fetchNormally = window.fetch.bind(window);
        window.fetch = (url, options) => {
            if (String(url).endsWith('/api/tv/202/seasons')) {
                return new Promise(resolve => {
                    window.finishOldSeasons = () => resolve(new Response(JSON.stringify({
                        seasons: [{number: 7, name: 'Old choice'}],
                        director: 'A Director',
                    })));
                });
            }
            return fetchNormally(url, options);
        };
    """)
    page.goto(f"{app_url}/add_movie")
    choose_watch_title(page, "North", SHOW["title"])
    page.wait_for_function("() => typeof window.finishOldSeasons === 'function'")
    page.get_by_role("button", name="Change title").click()
    choose_watch_title(page, "One Season", SOLO["title"])
    expect(page.locator("#watch-preview-season")).to_have_text("Season 1")
    page.evaluate("async () => { finishOldSeasons(); await new Promise(requestAnimationFrame); }")
    expect(page.locator("#watch-preview-season")).to_have_text("Season 1")
    expect(page.get_by_role("button", name="Change season")).to_be_hidden()
    add_director = page.get_by_text("Add director", exact=True)
    expect(add_director).to_be_visible()
    assert (
        page.get_by_label("Rewatch").bounding_box()["y"]
        < add_director.bounding_box()["y"]
        < page.get_by_role("button", name="Save watch").bounding_box()["y"]
    )
    expect(page.get_by_label("Director")).to_be_hidden()
    add_director.click()
    expect(page.get_by_label("Director")).to_be_visible()


def test_unavailable_seasons_can_be_entered_manually(signed_in_page, app_url):
    page = signed_in_page
    page.goto(f"{app_url}/add_movie")
    choose_watch_title(page, "No Seasons", UNAVAILABLE["title"])
    expect(page.get_by_text("Could not load seasons.", exact=False)).to_be_visible()
    expect(page.get_by_text("Add director", exact=True)).to_be_visible()
    page.get_by_label("Season number").fill("3")
    expect(page.locator("#watch-preview-season")).to_have_text("Season 3")
    page.get_by_role("radio", name="Great").click()
    page.get_by_role("button", name="Save watch").click()
    expect(page.get_by_text(f"Saved {UNAVAILABLE['title']}, Season 3.", exact=True)).to_be_visible()


@pytest.mark.browser_context_args(timezone_id="America/Los_Angeles")
def test_manual_entry_survives_failed_save(signed_in_page, app_url, monkeypatch):
    from routes import movies

    insert = movies.insert_movies
    attempts = []

    def fail_once(*args):
        attempts.append(args)
        if len(attempts) == 1:
            raise RuntimeError("Simulated unavailable database")
        return insert(*args)

    monkeypatch.setattr(movies, "insert_movies", fail_once)
    page = signed_in_page
    page.clock.set_fixed_time(datetime(2026, 12, 5, 0, 30, tzinfo=timezone.utc))
    page.goto(f"{app_url}/add_movie")
    expect(page.get_by_label("Watch date")).to_have_value("2026-12-04")
    page.get_by_role("button", name="Add manually").click()
    expect(page.get_by_text("Add director", exact=True)).to_be_hidden()
    page.get_by_label("Title", exact=True).fill("An Unlisted Film")
    page.get_by_label("Release year").fill("1995")
    expect(page.get_by_label("Director")).to_be_hidden()
    page.get_by_text("Add director", exact=True).click()
    expect(page.get_by_label("Director")).to_be_visible()
    page.get_by_label("Director").fill("A Director")
    page.get_by_label("Rewatch").check()
    page.get_by_role("radio", name="Great").click()
    page.get_by_role("button", name="Save watch").click()
    expect(page.get_by_role("alert").filter(has_text="Could not save this watch.")).to_be_visible()
    expect(page.get_by_label("Title", exact=True)).to_have_value("An Unlisted Film")
    expect(page.get_by_label("Release year")).to_have_value("1995")
    expect(page.get_by_label("Director")).to_have_value("A Director")
    expect(page.get_by_label("Rewatch")).to_be_checked()
    expect(page.get_by_role("radio", name="Great")).to_have_attribute("aria-checked", "true")
    page.get_by_role("button", name="Save watch").click()
    expect(page.get_by_text("Saved An Unlisted Film.", exact=True)).to_be_visible()
    assert attempts[0] == attempts[1]
    assert attempts[1][:5] == ("An Unlisted Film", "A Director", "Unknown", 1995, "2026-12-04")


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

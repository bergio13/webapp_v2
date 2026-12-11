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
    expect(page.get_by_role("group", name="Media type")).to_have_count(0)
    expect(page.locator("#add-live-type")).to_have_text("Movie")
    expect(page.locator("#watch-season-fields")).to_be_hidden()
    controls = [
        page.get_by_role("radiogroup"),
        page.get_by_label("Watch date"),
        page.get_by_label("Rewatch"),
        page.get_by_role("button", name="Save watch"),
    ]
    positions = [control.bounding_box()["y"] for control in controls]
    assert positions == sorted(positions) and len(set(positions)) == len(positions)
    expect(page.locator("#add-watch-form")).to_have_css("background-color", "rgba(0, 0, 0, 0)")
    expect(page.locator("#watch-title")).to_have_css("font-family", re.compile("Inter"))
    expect(page.locator("#watch-search")).to_have_css("border-bottom-style", "dashed")
    assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")
    page.get_by_role("button", name="Save watch").click()
    expect(page.get_by_text("Choose a rating.")).to_be_visible()

    page.get_by_role("radio", name="Masterpiece").click()
    page.get_by_role("button", name="Save watch").click()
    expect(page.get_by_text("Saved Arrival.", exact=True)).to_be_visible()
    expect(page.get_by_role("combobox", name="Title", exact=True)).to_have_value("")
    page.reload()

    page.goto(f"{app_url}/lista")
    page.get_by_role("button", name="Filters", exact=True).click()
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
    map_payload = reply.value.json()
    arrival_node = next(node for node in map_payload["nodes"] if node["title"] == MOVIE["title"])
    assert arrival_node["is_watched"] is True
    expect(page.get_by_text("Follow your curiosity", exact=True)).to_have_count(0)
    page.locator("#discover-search").fill(MOVIE["title"])
    expect(page.locator("#discover-count")).to_contain_text("1 watched")
    page.get_by_role("button", name="Recommendations", exact=True).click()
    expect(
        page.get_by_role("article").filter(
            has=page.get_by_role("button", name="View Arrival details")
        )
    ).to_have_count(0)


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
    expect(page.locator("#add-live-type")).to_have_text("TV Series")
    assert (
        page.locator("#watch-selected").bounding_box()["y"]
        < page.get_by_role("region", name="Season", exact=True).bounding_box()["y"]
        < page.get_by_role("radiogroup").bounding_box()["y"]
    )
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
    page.get_by_role("button", name="Filters", exact=True).click()
    page.get_by_role("button", name="Table View").click()
    link = page.get_by_role("link", name=title.upper(), exact=True)
    row = page.get_by_role("row").filter(has=link)
    expect(row.get_by_role("img", name=title)).to_have_attribute("src", poster)
    expect(row).to_contain_text(str(SHOW["year"]))


@pytest.mark.parametrize("match", [MOVIE, SHOW], ids=["movie", "series"])
def test_edit_movie_detects_format_from_rematch(signed_in_page, app_url, monkeypatch, match):
    from routes import movies

    original_is_tv = match["type"] == "movie"
    original_format = "TV Series" if original_is_tv else "Movie"
    match_is_tv = match["type"] == "tv"
    match_format = "TV Series" if match_is_tv else "Movie"
    entry = {
        "id": 42,
        "movie": "Original title",
        "p_year": 2017,
        "v_date": "2026-01-15",
        "rating": 4,
        "tv_show": int(original_is_tv),
    }
    updates = []

    def update_movie(*args, **kwargs):
        updates.append(args)
        return True

    monkeypatch.setattr(movies, "get_movie_by_id", lambda *args: entry)
    monkeypatch.setattr(movies, "update_movie", update_movie)

    page = signed_in_page
    page.goto(f"{app_url}/edit_movie?movie_id=42")
    expect(page.get_by_role("radiogroup", name="Format")).to_have_count(0)
    expect(page.locator("#edit-preview-type")).to_have_text(original_format)
    page.get_by_role("button", name="Re-match on TMDB").click()
    page.get_by_role("searchbox", name="Search TMDB titles").fill(match["title"])
    page.get_by_role("button", name=re.compile(f"{match['title']}.*{match_format}")).click()
    expect(page.locator("#edit-preview-type")).to_have_text(match_format)
    expect(page.get_by_role("searchbox", name="Search TMDB titles")).to_be_hidden()

    title = match["title"]
    seasons = page.get_by_role("group", name="Season", exact=True)
    if match_is_tv:
        season = seasons.get_by_role("button", name="Season 1", exact=True)
        season.click()
        expect(season).to_have_attribute("aria-pressed", "true")
        assert (
            page.get_by_label("Title", exact=True).bounding_box()["y"]
            < seasons.bounding_box()["y"]
            < page.get_by_role("region", name="Sentiment rating").bounding_box()["y"]
        )
        title += ", Season 1"
    else:
        expect(seasons).to_be_hidden()
        expect(page.get_by_label("Director")).to_have_value(MOVIE["director"])
    expect(page.get_by_label("Title", exact=True)).to_have_value(title)
    with page.expect_response(
        lambda response: response.url == f"{app_url}/edit_movie" and response.request.method == "POST"
    ) as save:
        page.get_by_role("button", name="Save changes").click()
    assert save.value.status == 303
    assert updates[0][2] == title
    assert updates[0][7] == str(int(match_is_tv))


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
@pytest.mark.parametrize("season", ["", "0"], ids=["movie", "specials"])
def test_manual_entry_survives_failed_save(signed_in_page, app_url, monkeypatch, season):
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
    title = "An Unlisted Series" if season else "An Unlisted Film"
    page.get_by_label("Title", exact=True).fill(title)
    page.get_by_label("Release year").fill("1995")
    page.get_by_label("Season number").fill(season)
    assert (
        page.get_by_label("Title", exact=True).bounding_box()["y"]
        < page.get_by_label("Season number").bounding_box()["y"]
        < page.get_by_label("Release year").bounding_box()["y"]
    )
    expect(page.locator("#add-live-type")).to_have_text("TV Series" if season else "Movie")
    expect(page.get_by_label("Director")).to_be_hidden()
    page.get_by_text("Add director", exact=True).click()
    expect(page.get_by_label("Director")).to_be_visible()
    page.get_by_label("Director").fill("A Director")
    page.get_by_label("Rewatch").check()
    page.get_by_role("radio", name="Great").click()
    page.get_by_role("button", name="Save watch").click()
    expect(page.get_by_role("alert").filter(has_text="Could not save this watch.")).to_be_visible()
    expect(page.get_by_label("Title", exact=True)).to_have_value(title)
    expect(page.get_by_label("Season number")).to_have_value(season)
    expect(page.get_by_label("Release year")).to_have_value("1995")
    expect(page.get_by_label("Director")).to_have_value("A Director")
    expect(page.get_by_label("Rewatch")).to_be_checked()
    expect(page.get_by_role("radio", name="Great")).to_have_attribute("aria-checked", "true")
    page.get_by_role("button", name="Save watch").click()
    saved_title = f"{title}, Specials" if season else title
    genre = "TV Series" if season else "Unknown"
    expect(page.get_by_text(f"Saved {saved_title}.", exact=True)).to_be_visible()
    assert attempts[0] == attempts[1]
    assert attempts[1][:5] == (saved_title, "A Director", genre, 1995, "2026-12-04")
    assert attempts[1][7] is bool(season)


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
    long_title = ("Missing Poster: A Very Long Title " * 8).strip()
    movies = [{**movie}, {
        **movie, "id": 42, "movie": long_title, "poster": "ftp://example.invalid/poster"
    }]
    page.route(
        "**/api/movies?*",
        lambda route: route.fulfill(json={
            "movies": movies, "total_count": len(movies), "has_next": False
        }),
    )
    path = "/list/" + quote(FRIEND_NAME, safe="") if friend_view else "/lista"
    assert page.goto(f"{app_url}{path}").ok

    navigation = page.locator(".cyber-deck-heading")
    initial_card = page.locator(".library-card").filter(has_text="INITIAL TITLE")
    expect(initial_card).to_be_visible()
    expect(page.locator(".table-lista1 tbody tr")).to_contain_text("INITIAL TITLE")
    card_actions = initial_card.get_by_role("button", name="Actions for Initial Title")
    expect(card_actions).to_have_count(int(not friend_view))
    expect(page.locator("#total-entries-badge")).to_have_text("(1)")
    expect(page.get_by_title("Add New Entry")).to_have_count(int(not friend_view))
    shared_tab = navigation.get_by_role("link", name="SHARED WATCHLISTS", exact=True)
    if friend_view:
        expect(shared_tab).to_have_count(0)
        expect(navigation).to_have_attribute("aria-label", f"{FRIEND_NAME}'s library")
        expect(page.locator("body")).to_have_class(re.compile(r"\blist_page_friend_theme\b"))
        expect(page.locator("canvas#canvas")).to_have_count(1)
        expect(navigation.get_by_role("link", name="PROFILE")).to_have_count(1)
        expect(navigation.get_by_role("link", name="COMPARE")).to_have_count(1)
        expect(navigation.get_by_role("link", name="WATCHLIST")).to_have_count(0)
    else:
        expect(page.locator("canvas#canvas")).to_have_count(0)
        expect(navigation.get_by_role("link", name="WATCHLIST", exact=True)).to_have_attribute("href", "/watchlist")
        expect(shared_tab).to_have_attribute("href", "/watchlist/shared")

    panel = page.locator(".list_list.app-panel")
    expect(panel).to_have_css("border-top-left-radius", "0px")
    expect(panel).to_have_css("border-top-right-radius", "0px")
    panel_color = "rgba(26, 47, 47, 0.95)" if friend_view else "rgba(42, 42, 55, 0.95)"
    expect(panel).to_have_css("background-color", panel_color)
    expect(page.locator("#total-entries-badge")).to_have_css("color", "rgb(196, 169, 109)")

    search = page.get_by_role("searchbox", name="Search title, director, or year")
    filters = page.get_by_role("button", name="Filters", exact=True)
    page.locator("#total-entries-badge").evaluate('badge => badge.textContent = "(1295)"')
    for width in (320, 358, 381, 390, 441, 621, 768, 769, 1024, 1025, 1280, 1838):
        page.set_viewport_size({"width": width, "height": 720})
        bounds = page.evaluate("""() => {
            const rect = (selector) => document.querySelector(selector)?.getBoundingClientRect().toJSON();
            const grid = document.querySelector(".library-grid");
            const gridStyle = getComputedStyle(grid);
            return {
                panel: rect(".list_list.app-panel"),
                toolbar: rect(".library-toolbar"),
                wordmark: rect(".site-header .site-wordmark"),
                tabs: rect(".library-toolbar .cyber-deck-heading"),
                tabLinks: Array.from(document.querySelectorAll(".library-toolbar .cyber-deck-tab"), tab => ({
                    bounds: tab.getBoundingClientRect().toJSON(),
                    fontSize: getComputedStyle(tab).fontSize,
                    markers: ["::before", "::after"].map(pseudo => {
                        const style = getComputedStyle(tab, pseudo);
                        return {
                            content: style.content.slice(1, -1).trim(),
                            visible: style.display !== "none",
                            gap: parseFloat(pseudo === "::before" ? style.marginInlineEnd : style.marginInlineStart),
                            fontSize: style.fontSize,
                        };
                    }),
                })),
                count: rect(".library-entry-count"),
                search: rect(".library-toolbar .filter-search-box"),
                filters: rect("#filter-toggle-btn"),
                add: rect(".library-toolbar .btn-add-cyber"),
                poster: rect(".library-card img"),
                badge: rect(".library-card .sentiment-badge"),
                gridWidth: grid.getBoundingClientRect().width,
                viewportWidth: document.documentElement.clientWidth,
                columnGap: parseFloat(gridStyle.columnGap),
                columns: gridStyle.gridTemplateColumns.split(" ").map(parseFloat),
                fitsViewport: document.documentElement.scrollWidth <= innerWidth,
            };
        }""")
        search_bounds = bounds["search"]
        filters_bounds = bounds["filters"]
        tabs = bounds["tabs"]
        assert abs(filters_bounds["y"] - search_bounds["y"]) < 2
        assert 0 < filters_bounds["left"] - search_bounds["right"] <= 16
        if not friend_view:
            add_bounds = bounds["add"]
            assert abs(add_bounds["y"] - search_bounds["y"]) < 2
            assert 0 < add_bounds["left"] - filters_bounds["right"] <= 16
        last_control = bounds.get("add") or filters_bounds
        assert abs(last_control["right"] - bounds["toolbar"]["right"]) < 2, width
        two_rows = not friend_view and width <= 768
        assert 0 < search_bounds["width"] <= (width if two_rows else 304)
        assert bounds["fitsViewport"]
        shared_header_gutter = min(44, max(16, 0.035 * width))
        assert abs(bounds["wordmark"]["left"] - shared_header_gutter) < 1
        poster = bounds["poster"]
        assert abs(poster["left"] - bounds["toolbar"]["left"]) < 2
        assert 7 <= bounds["badge"]["top"] - poster["top"] <= 9
        viewport_width = bounds["viewportWidth"]
        gutter = 10 if width <= 768 else viewport_width * 0.01
        grid_width = viewport_width - 2 * (gutter + 1)
        gap, min_card_width = (12, 140) if width <= 600 else (22, 200)
        expected_columns = int((grid_width + gap) // (min_card_width + gap))
        assert abs(bounds["gridWidth"] - grid_width) < 1
        assert bounds["columnGap"] == gap
        assert len(bounds["columns"]) == expected_columns
        expected_card_width = (grid_width - gap * (expected_columns - 1)) / expected_columns
        assert abs(poster["width"] + 2 - expected_card_width) < 1
        if two_rows:
            assert tabs["bottom"] <= search_bounds["top"]
            assert abs(bounds["toolbar"]["left"] - search_bounds["left"]) < 2
        else:
            assert abs(tabs["y"] - search_bounds["y"]) < 2
            assert tabs["right"] < search_bounds["left"], (
                width, [(tab["bounds"]["width"], tab["fontSize"]) for tab in bounds["tabLinks"]],
                tabs["width"], search_bounds["width"], bounds["toolbar"]["width"]
            )
        if width <= 600:
            tab_links = bounds["tabLinks"]
            tab_boxes = [tab["bounds"] for tab in tab_links]
            if two_rows:
                tab_center = (tab_boxes[0]["left"] + tab_boxes[-1]["right"]) / 2
                toolbar_center = (bounds["toolbar"]["left"] + bounds["toolbar"]["right"]) / 2
                assert abs(tab_center - toolbar_center) < 1
            else:
                assert abs(tab_boxes[0]["left"] - bounds["toolbar"]["left"]) < 1
            assert all(0 < right["left"] - left["right"] <= 6.1
                       for left, right in zip(tab_boxes, tab_boxes[1:]))
            if not two_rows:
                assert tab_boxes[-1]["right"] < search_bounds["left"]
                assert search_bounds["width"] == 30
            assert bounds["toolbar"]["top"] - bounds["panel"]["top"] <= 16
            assert filters_bounds["width"] == 30
            assert bounds["count"]["width"] == 1
            if not friend_view:
                assert add_bounds["width"] >= 62
            assert [[marker["content"] for marker in tab["markers"]] for tab in tab_links] == (
                [[">", "<"], ["[", "]"], ["[", "]"]]
            )
            for tab in tab_links:
                assert all(
                    marker["visible"] and 4 <= marker["gap"] <= 5
                    and marker["fontSize"] == tab["fontSize"]
                    for marker in tab["markers"]
                )
            assert 30 <= poster["top"] - search_bounds["bottom"] <= 38

    page.set_viewport_size({"width": 320, "height": 720})
    expect(page.locator(".library-filter-glyph")).to_be_visible()
    watched_tab = navigation.get_by_role("link", name=re.compile("WATCHED"))
    expect(watched_tab).to_have_css("font-family", re.compile("VT323"))
    expect(watched_tab).to_have_css("font-size", "15.5px")
    if not friend_view:
        add_link = page.get_by_role("link", name="+ ADD", exact=True)
        expect(add_link).to_be_visible()
        expect(add_link).to_have_css("font-family", re.compile("VT323"))
        expect(add_link).to_have_css("font-size", "15px")
        expect(add_link.locator(".library-add-bracket").first).to_be_visible()
        expect(add_link.locator(".library-add-bracket").last).to_be_visible()
    search_box = page.locator(".library-toolbar .filter-search-box")
    search_box.click()
    expect(search).to_be_focused()
    assert search_box.bounding_box()["width"] >= 160
    search.press("Tab")
    expect(filters).to_be_focused()
    page.set_viewport_size({"width": 1280, "height": 720})

    if not friend_view:
        expect(card_actions).to_have_css("opacity", "1")
        card_actions.press("Enter")
        expect(page.get_by_role("button", name="Remove entry")).to_be_focused()
        page.keyboard.press("Escape")
        expect(page.get_by_role("button", name="Remove entry")).to_be_hidden()
        expect(card_actions).to_be_focused()

    with page.expect_request(lambda request: "/api/movies?" in request.url) as request:
        search.fill("Trip")
    params = parse_qs(urlsplit(request.value.url).query)
    assert params["search"] == ["Trip"]
    assert params.get("username") == ([FRIEND_NAME] if friend_view else None)

    title = RESULT_TITLE.upper()
    card = page.locator(".library-card").filter(has_text=title)
    expect(card.locator(".card-title")).to_have_text(title)
    expect(card.locator(".card-meta")).to_contain_text(RESULT_DIRECTOR.upper())
    for selector in (".card-title", ".card-meta", ".card-date"):
        expect(card.locator(selector)).to_have_css("font-family", re.compile("VT323"))
    expect(card.locator(".card-footer")).to_have_css("border-top-width", "1px")
    expect(card.locator(".card-date")).to_have_text("Jan 2026")
    expect(card.locator("img")).to_have_attribute("alt", RESULT_TITLE)
    expect(card.locator("img")).to_have_attribute("src", app_url + "/static/icona1.png")
    long_card = page.locator(".library-card").filter(has_text="MISSING POSTER")
    expect(long_card.locator("img")).to_have_attribute("src", re.compile(r"^https://placehold\.co/"))
    long_card_title = long_card.locator(".card-title")
    expect(long_card_title).to_have_attribute("title", long_title)
    expect(long_card_title).to_have_css("-webkit-line-clamp", "2")
    assert long_card_title.evaluate("(element) => element.scrollHeight > element.clientHeight")
    badge = card.get_by_title("Masterpiece")
    expect(badge).to_be_visible()
    expect(badge).to_have_text("")
    expect(badge).to_have_css("background-color", "rgba(13, 22, 33, 0.85)")
    expect(page.locator("#total-entries-badge")).to_have_text("(2)")
    expect(card.get_by_title("Cinema")).to_have_count(1)
    expect(card.get_by_title("Rewatch")).to_have_count(1)
    href = card.locator(".card-title").get_attribute("href")
    assert parse_qs(urlsplit(href).query)["title"] == [RESULT_TITLE]

    filters.click()
    expect(filters).to_have_attribute("aria-expanded", "true")
    expect(page.get_by_label("Sort", exact=True)).to_be_visible()
    page.get_by_role("button", name="Table View").click()
    filters.click()
    row = page.get_by_role("row").filter(has_text=title)
    expect(row.get_by_role("link", name=title, exact=True)).to_be_visible()
    expect(row).to_contain_text(RESULT_DIRECTOR.upper())
    expect(row.get_by_title("Masterpiece")).to_be_visible()

    actions = row.get_by_role("button", name=f"Actions for {RESULT_TITLE}", exact=True)
    if friend_view:
        expect(actions).to_have_count(0)
    else:
        def remove_movie(route):
            movies[:] = [item for item in movies if item["id"] != 41]
            route.fulfill(json={"success": True})

        page.route("**/remove_movie", remove_movie)
        remove_entry = page.get_by_role("button", name="Remove entry")

        actions.click()
        expect(remove_entry).to_be_visible()
        page.once("dialog", lambda dialog: dialog.dismiss())
        remove_entry.click()
        expect(remove_entry).to_be_hidden()
        expect(row).to_be_visible()
        assert len(movies) == 2

        actions.click()
        expect(remove_entry).to_be_visible()
        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_request(lambda request: request.url.endswith("/remove_movie")) as removal:
            remove_entry.click()
        assert removal.value.post_data_json == {"movie_id": 41}
        assert removal.value.headers["x-csrftoken"]
        expect(page.locator("#total-entries-badge")).to_have_text("(1)")
        expect(row).to_have_count(0)
        expect(card).to_have_count(0)


def test_shared_watchlists_tab_opens_directory(signed_in_page, app_url, monkeypatch):
    page = signed_in_page
    page.set_viewport_size({"width": 320, "height": 720})
    partners = []
    monkeypatch.setattr("routes.watchlist.get_shared_watchlist_partners", lambda _: partners)
    assert page.goto(f"{app_url}/lista").ok

    tab = page.get_by_role("navigation", name="Your library").get_by_role(
        "link", name="SHARED WATCHLISTS", exact=True
    )
    expect(tab).to_be_visible()
    expect(tab.locator(".library-shared-tab-short")).to_be_visible()
    tab.click()
    expect(page).to_have_url(f"{app_url}/watchlist/shared")
    expect(tab).to_have_attribute("aria-current", "page")
    expect(page.get_by_role("navigation", name="Your library")).to_have_css("justify-content", "center")
    expect(page.get_by_role("link", name="Friends", exact=True)).to_have_attribute("href", "/friends")

    partners.append({"id": 2, "username": FRIEND_NAME})
    page.reload()
    directory = page.get_by_role("region", name="Shared watchlists")
    partner = directory.get_by_role("link", name=FRIEND_NAME, exact=True)
    expect(partner).to_have_attribute("href", "/watchlist/shared/2")
    partner.click()
    expect(page).to_have_url(f"{app_url}/watchlist/shared/2")
    expect(page.get_by_text(f"Shared with {FRIEND_NAME}", exact=True)).to_be_visible()
    current_tab = page.get_by_role("link", name="SHARED WATCHLISTS", exact=True)
    expect(current_tab).to_have_attribute("aria-current", "location")
    current_tab.click()
    expect(page).to_have_url(f"{app_url}/watchlist/shared")


@pytest.mark.parametrize("shared", [False, True], ids=["personal", "shared"])
def test_watchlist_uses_library_layout_and_controls(signed_in_page, app_url, monkeypatch, shared):
    page = signed_in_page
    items = [
        {"id": 31, "title": "Arrival", "director": "Denis Villeneuve", "p_year": 2016,
         "poster": "/static/icona1.png", "created_at": "2026-11-15T10:00:00+00:00",
         "added_by_name": FRIEND_NAME},
        {"id": 32, "title": "Coraline", "director": "Henry Selick", "p_year": 2009,
         "poster": "/static/icona1.png", "created_at": "2026-11-10T10:00:00+00:00",
         "added_by_name": "viewer"},
    ]

    def add_item(watchlist_id, user_id, title, director, year, poster):
        items.append({"id": 33, "title": title, "director": director, "p_year": year,
                      "poster": poster, "added_by_name": "viewer"})

    def remove_item(item_id, user_id):
        items[:] = [item for item in items if item["id"] != item_id]
        return True

    monkeypatch.setattr("routes.watchlist.get_watchlist_items", lambda _: items)
    monkeypatch.setattr("routes.watchlist.add_to_watchlist", add_item)
    monkeypatch.setattr("routes.watchlist.remove_from_watchlist", remove_item)
    monkeypatch.setattr("services.tmdb_service.get_tv_details", lambda *args, **kwargs: {
        "title": SHOW["title"], "poster": SHOW["poster"], "director": "A Director",
    })

    path = "/watchlist/shared/2" if shared else "/watchlist"
    assert page.goto(f"{app_url}{path}").ok
    panel = page.locator("#watchlist-panel")
    nav = panel.get_by_role("navigation")
    active = nav.get_by_role("link", name="SHARED WATCHLISTS" if shared else "WATCHLIST", exact=True)
    expect(nav.get_by_role("link", name="WATCHED")).to_have_attribute("href", "/lista")
    expect(active).to_have_attribute("aria-current", "location" if shared else "page")
    expect(panel.locator("#total-entries-badge")).to_have_text("(2)")
    expected_color = "rgba(26, 47, 47, 0.95)" if shared else "rgba(42, 42, 55, 0.95)"
    expect(panel).to_have_css("background-color", expected_color)
    grid = panel.locator(".library-grid")
    arrival = grid.locator(".library-card").filter(has_text="ARRIVAL")
    expect(arrival.locator(".card-meta")).to_contain_text("DENIS VILLENEUVE")
    expect(arrival.locator("time")).to_have_text("Nov 2026")
    if shared:
        expect(panel.get_by_text(f"Shared with {FRIEND_NAME}", exact=True)).to_be_visible()
        expect(arrival.get_by_text(f"Added by {FRIEND_NAME}", exact=True)).to_be_visible()

    toggle = panel.get_by_role("button", name="+ ADD", exact=True)
    for width in (320, 390, 1280):
        page.set_viewport_size({"width": width, "height": 720})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        active_bounds = active.bounding_box()
        search_bounds = panel.locator(".library-toolbar .filter-search-box").bounding_box()
        if width <= 768:
            expect(nav).to_have_css("justify-content", "center")
            assert active_bounds["y"] + active_bounds["height"] <= search_bounds["y"]
        else:
            watched_bounds = nav.get_by_role("link", name="WATCHED", exact=True).bounding_box()
            assert abs(watched_bounds["x"] - nav.bounding_box()["x"]) < 1
            assert active_bounds["x"] + active_bounds["width"] <= search_bounds["x"]
        assert abs(arrival.bounding_box()["x"] - panel.locator(".library-toolbar").bounding_box()["x"]) < 2
        expect(grid).to_have_css("column-gap", "12px" if width <= 600 else "22px")

    search = panel.get_by_role("searchbox", name="Search title, director, or year")
    search.fill("selick")
    expect(arrival).to_be_hidden()
    expect(panel.locator("#total-entries-badge")).to_have_text("(1)")
    search.fill("missing")
    expect(panel.get_by_text("No matches in your watchlist.")).to_be_visible()
    search.fill("")
    expect(arrival).to_be_visible()

    toggle.click()
    lookup = panel.get_by_role("searchbox", name="Find a movie or TV show to add")
    expect(lookup).to_be_focused()
    lookup.fill("North")
    suggestion = panel.get_by_role("button", name="Northbound TV series")
    expect(suggestion).to_be_visible()
    lookup.press("ArrowDown")
    expect(suggestion).to_be_focused()
    suggestion.press("Enter")
    expect(lookup).to_have_value("Northbound")

    with page.expect_request(lambda request: request.method == "POST"
                             and request.url.endswith("/watchlist/add")) as added:
        panel.get_by_role("button", name="Save", exact=True).click()
    data = parse_qs(added.value.post_data)
    assert data["tmdb_id"] == [str(SHOW["id"])]
    assert data["tv"] == ["1"]
    assert data.get("friend_id") == (["2"] if shared else None)
    expect(page).to_have_url(f"{app_url}{path}")
    expect(grid.get_by_role("heading", name="NORTHBOUND")).to_be_visible()

    actions = arrival.get_by_role("button", name="Actions for Arrival")
    menu = page.locator("#library-entry-menu")
    remove = menu.get_by_role("button", name="Remove entry")
    for width in (320, 1280):
        page.set_viewport_size({"width": width, "height": 720})
        actions.click()
        expect(remove).to_be_focused()
        expect(menu).to_have_css("width", "160px")
        bounds = menu.bounding_box()
        assert 0 < bounds["x"] < bounds["x"] + bounds["width"] <= width
        assert bounds["height"] <= 48
        if width == 320:
            page.keyboard.press("Escape")
            expect(menu).to_be_hidden()
            expect(actions).to_be_focused()

    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_request(lambda request: request.method == "POST"
                             and request.url.endswith("/watchlist/remove")) as removed:
        remove.click()
    data = parse_qs(removed.value.post_data)
    assert data["item_id"] == ["31"]
    assert data.get("friend_id") == (["2"] if shared else None)
    expect(arrival).to_have_count(0)


def test_library_groups_seasons_across_pages_and_after_filtering(signed_in_page, app_url, monkeypatch):
    page = signed_in_page
    page.set_viewport_size({"width": 390, "height": 720})

    def entry(entry_id, title, *, tv=1, **fields):
        return {
            "id": entry_id, "movie": title, "director": "A Director", "genre": "Drama",
            "p_year": 2018, "v_date": date(2026, 1, 15), "rating": 4,
            "rewatch": 0, "tv_show": tv, "cinema": 0, "poster": "/static/icona1.png", **fields,
        }

    movies = [
        entry(1, "Northbound, The Crossing", tmdb_id=202, season=2),
        entry(2, "Northbound, The Crossing", rewatch=1, tmdb_id=202),
        entry(3, "Northbound, Season 1", tv=0),
        entry(4, "One Season, Season 1"),
        entry(5, "Older Series, Season 1"),
        entry(6, "Older Series, The Return", director="Another Director"),
        *[entry(i, f"Film {i}", tv=0) for i in range(7, 51)],
        entry(51, "Northbound (Season 1)", tmdb_id=202),
        entry(52, "Northbound, Season 3", tmdb_id=202, v_date=date(2026, 4, 4)),
        entry(53, "Northbound, Season 1", tmdb_id=301),
    ]

    def get_movies(user_id, page, limit, search=None, media_type=None, **kwargs):
        matching = [
            movie for movie in movies
            if (not search or search.lower() in movie["movie"].lower())
            and (media_type != "tv" or movie["tv_show"])
        ]
        return matching[(page - 1) * limit:page * limit], len(matching)

    season_catalogs = {
        202: [(0, "Specials", "2017"), (1, "Season 1", "2018"), (2, "The Crossing", "2021"),
              (3, "Season 3", "2023"), (4, "Season 4", "2025")],
        501: [(1, "Season 1", "2018"), (2, "The Return", "2022"), (3, "Season 3", "2024")],
    }

    def get_seasons(series_id):
        return {"seasons": [
            {"number": number, "name": name, "year": year}
            for number, name, year in season_catalogs[series_id]
        ]}

    def search_titles(title, **kwargs):
        assert title == "Older Series"
        return [
            {"id": 502, "title": title, "year": "2021", "type": "tv"},
            {"id": 501, "title": title, "year": "2018", "type": "tv"},
        ]

    monkeypatch.setattr("routes.main.get_movies_paginated", get_movies)
    monkeypatch.setattr("services.tmdb_service.get_tv_series_seasons", get_seasons)
    monkeypatch.setattr("services.tmdb_service.search_titles", search_titles)
    assert page.goto(f"{app_url}/lista").ok

    grid = page.locator("#library-grid")
    tab = grid.get_by_role("button", name="3 seasons of Northbound")
    expect(tab).to_be_visible()
    expect(tab).to_have_text("3 SEASONS")
    expect(grid.get_by_role("link", name="NORTHBOUND", exact=True)).to_have_count(1)
    expect(grid.get_by_role("link", name="ONE SEASON, SEASON 1")).to_be_visible()
    expect(grid.get_by_role("button", name="2 seasons of Older Series")).to_be_visible()

    stack = grid.locator('.library-season-stack[data-entry-id="1"]')
    film = grid.locator('.library-card[data-entry-id="3"]')
    expect(stack.locator(".card-meta")).to_have_text("A DIRECTOR \u2022 2018\u20132023")
    expect(stack.locator(".card-footer")).to_contain_text("Last watched")
    expect(stack.locator("time")).to_have_text("Apr 2026")
    expect(stack.locator("time")).to_have_attribute("datetime", "2026-04-04")
    expect(stack.locator("[data-entry-actions]")).to_have_count(0)
    expect(grid.locator('[data-entry-id="5"] .card-meta')).to_have_text("2018\u20132022")
    for width in (390, 1280):
        page.set_viewport_size({"width": width, "height": 720})
        stack_bounds = stack.bounding_box()
        film_bounds = film.bounding_box()
        stack_title = stack.locator(".card-title").bounding_box()
        film_title = film.locator(".card-title").bounding_box()
        assert abs(stack_bounds["y"] - film_bounds["y"]) <= 1
        assert abs(stack_title["y"] - film_title["y"]) <= 1
        assert abs(stack_bounds["height"] - film_bounds["height"]) <= 1

    page.set_viewport_size({"width": 390, "height": 720})
    tab.press("Enter")
    dialog = page.get_by_role("dialog", name="Northbound")
    expect(dialog.get_by_role("button", name="Close")).to_be_focused()
    expect(dialog.locator(".card-title")).to_have_text([
        "NORTHBOUND (SEASON 1)", "NORTHBOUND, THE CROSSING",
        "NORTHBOUND, THE CROSSING", "NORTHBOUND, SEASON 3",
    ])
    assert dialog.bounding_box()["width"] <= 390
    dialog.get_by_role("button", name="Actions for Northbound, Season 3").click()
    expect(dialog.get_by_role("button", name="Remove entry")).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog.get_by_role("button", name="Remove entry")).to_be_hidden()
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(tab).to_be_focused()

    page.locator("#infinite-scroll-sensor").scroll_into_view_if_needed()
    expect(page.locator(".table-lista1 tbody tr")).to_have_count(len(movies))
    expect(grid.locator(".library-card")).to_have_count(len(movies) - 4)
    expect(tab).to_have_count(1)

    search = page.get_by_role("searchbox", name="Search title, director, or year")
    search.fill("Northbound")
    expect(grid.locator(".library-card")).to_have_count(3)
    expect(tab).to_be_visible()
    expect(stack.locator("time")).to_have_text("Apr 2026")
    expect(page.locator("#total-entries-badge")).to_have_text("(6)")

    search.fill("Northbound,")
    expect(grid.get_by_role("button", name="2 seasons of Northbound")).to_be_visible()
    expect(stack.locator(".card-meta")).to_have_text("A DIRECTOR \u2022 2021\u20132023")

    search.fill("The Crossing")
    expect(grid.locator(".library-card")).to_have_count(2)
    expect(tab).to_have_count(0)
    expect(page.locator("#total-entries-badge")).to_have_text("(2)")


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

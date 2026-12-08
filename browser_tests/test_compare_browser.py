from datetime import date
from threading import Thread
from types import SimpleNamespace

import dotenv
import pytest
import supabase
from playwright.sync_api import Page, expect
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

EMAIL = "compare-viewer@example.com"
PASSWORD = "browser-only-password"
FRIEND_USERNAME = "cinema_friend"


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
def compare_app_url(monkeypatch):
    today = date.today().isoformat()
    tables = {
        "users": [
            {
                "id": 1,
                "email": EMAIL,
                "username": "viewer",
                "password": generate_password_hash(PASSWORD, method="pbkdf2:sha256:600000"),
            },
            {
                "id": 2,
                "email": "friend@example.com",
                "username": FRIEND_USERNAME,
            },
        ],
        "lista": [
            # Shared Exact Match (5 vs 5)
            {
                "lista_id": 1,
                "parent_id": 1,
                "movie": "Arrival",
                "p_year": 2016,
                "director": "Denis Villeneuve",
                "genre": "Sci-Fi, Drama",
                "rating": 5,
                "v_date": today,
                "cinema": 1,
                "rewatch": 1,
                "tv_show": 0,
                "poster": "/static/icona1.png",
            },
            {
                "lista_id": 2,
                "parent_id": 2,
                "movie": "Arrival",
                "p_year": 2016,
                "director": "Denis Villeneuve",
                "genre": "Sci-Fi, Drama",
                "rating": 5,
                "v_date": today,
                "cinema": 1,
                "rewatch": 0,
                "tv_show": 0,
                "poster": "/static/icona1.png",
            },
            # Shared Close (5 vs 4)
            {
                "lista_id": 3,
                "parent_id": 1,
                "movie": "Dune: Part Two",
                "p_year": 2024,
                "director": "Denis Villeneuve",
                "genre": "Sci-Fi, Adventure",
                "rating": 5,
                "v_date": today,
                "cinema": 1,
                "rewatch": 0,
                "tv_show": 0,
                "poster": "/static/icona1.png",
            },
            {
                "lista_id": 4,
                "parent_id": 2,
                "movie": "Dune: Part Two",
                "p_year": 2024,
                "director": "Denis Villeneuve",
                "genre": "Sci-Fi, Adventure",
                "rating": 4,
                "v_date": today,
                "cinema": 1,
                "rewatch": 0,
                "tv_show": 0,
                "poster": "/static/icona1.png",
            },
            # Shared Debate (5 vs 2)
            {
                "lista_id": 5,
                "parent_id": 1,
                "movie": "Tenet",
                "p_year": 2020,
                "director": "Christopher Nolan",
                "genre": "Sci-Fi, Action",
                "rating": 5,
                "v_date": today,
                "cinema": 1,
                "rewatch": 0,
                "tv_show": 0,
                "poster": "/static/icona1.png",
            },
            {
                "lista_id": 6,
                "parent_id": 2,
                "movie": "Tenet",
                "p_year": 2020,
                "director": "Christopher Nolan",
                "genre": "Sci-Fi, Action",
                "rating": 2,
                "v_date": today,
                "cinema": 0,
                "rewatch": 0,
                "tv_show": 0,
                "poster": "/static/icona1.png",
            },
            # Blindspot for friend (user's 5*)
            {
                "lista_id": 7,
                "parent_id": 1,
                "movie": "Blade Runner 2049",
                "p_year": 2017,
                "director": "Denis Villeneuve",
                "genre": "Sci-Fi, Drama",
                "rating": 5,
                "v_date": today,
                "cinema": 1,
                "rewatch": 1,
                "tv_show": 0,
                "poster": "/static/icona1.png",
            },
            # Blindspot for user (friend's 5*)
            {
                "lista_id": 8,
                "parent_id": 2,
                "movie": "Past Lives",
                "p_year": 2023,
                "director": "Celine Song",
                "genre": "Drama, Romance",
                "rating": 5,
                "v_date": today,
                "cinema": 1,
                "rewatch": 0,
                "tv_show": 0,
                "poster": "/static/icona1.png",
            },
        ],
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

    monkeypatch.setattr(database, "client", SimpleNamespace(table=table))

    app = create_app()
    app.config.update(TESTING=True, MAIL_SUPPRESS_SEND=True)
    with make_server("127.0.0.1", 0, app) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", tables
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def signed_in_compare_page(page: Page, compare_app_url):
    base_url, _ = compare_app_url

    def local_requests_only(route):
        if route.request.url.startswith(base_url + "/"):
            route.continue_()
        else:
            route.abort()

    page.route("**/*", local_requests_only)
    page.add_init_script("""
        document.addEventListener("DOMContentLoaded", () => {
            window.closeWhatsNew?.();
        }, { once: true });
    """)

    page.goto(f"{base_url}/login")
    page.locator("input[name=email]").fill(EMAIL)
    page.locator("input[name=password]").fill(PASSWORD)
    page.get_by_role("button", name="Login", exact=True).click()
    expect(page).to_have_url(f"{base_url}/home")
    return page


def test_compare_editorial_layout_tabs_filters_drawer_and_theme(signed_in_compare_page, compare_app_url):
    base_url, tables = compare_app_url
    page = signed_in_compare_page
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.emulate_media(color_scheme="light", reduced_motion="reduce")
    page.set_viewport_size({"width": 1280, "height": 860})

    assert page.goto(f"{base_url}/compare/{FRIEND_USERNAME}").ok

    # 1. Light editorial surface & cover band
    expect(page.locator("body")).to_have_css("background-color", "rgb(252, 251, 254)")
    expect(page.locator("#compare-headline")).to_contain_text("viewer")
    expect(page.locator("#compare-headline")).to_contain_text(FRIEND_USERNAME)
    expect(page.locator(".compare-score-card")).to_contain_text("Taste sync")
    expect(page.locator(".compare-signal-row")).to_have_count(3)
    expect(page.locator(".compare-ledger-item")).to_have_count(4)

    # 2. Shared titles filter chips & sorting
    expect(page.locator(".compare-movie-row")).to_have_count(3)
    page.locator('.compare-chip[data-filter="debate"]').click()
    expect(page.locator(".compare-movie-row:not([hidden])")).to_have_count(1)
    expect(page.locator(".compare-movie-row:not([hidden])")).to_contain_text("Tenet")

    page.locator('.compare-chip[data-filter="all"]').click()
    expect(page.locator(".compare-movie-row:not([hidden])")).to_have_count(3)
    page.locator("#compare-sort-select").select_option("debate")
    expect(page.locator(".compare-movie-row").first).to_contain_text("Tenet")

    # 3. Clicking a shared film opens the global Movie Detail Drawer
    page.locator(".compare-movie-row").first.click()
    expect(page.locator("#movie-drawer-panel")).to_have_class("movie-drawer-panel is-open")
    page.locator("#drawer-close-btn").click()
    expect(page.locator("#movie-drawer-panel")).not_to_have_class("movie-drawer-panel is-open")

    # 4. Keyboard tab navigation: Shared titles -> Taste profile -> Blindspots
    shared_tab = page.locator("#tab-btn-shared")
    profile_tab = page.locator("#tab-btn-profile")
    blindspots_tab = page.locator("#tab-btn-blindspots")

    shared_tab.focus()
    page.keyboard.press("ArrowRight")
    expect(profile_tab).to_be_focused()
    expect(profile_tab).to_have_attribute("aria-selected", "true")
    expect(page.locator("#tab-profile")).to_be_visible()
    expect(page.locator("#tab-profile")).to_contain_text("Genre synergy")
    expect(page.locator("#tab-profile")).to_contain_text("Denis Villeneuve")
    expect(page.locator("#tab-profile")).to_contain_text("2010s")

    page.keyboard.press("ArrowRight")
    expect(blindspots_tab).to_be_focused()
    expect(blindspots_tab).to_have_attribute("aria-selected", "true")
    expect(page.locator("#tab-blindspots")).to_contain_text("Past Lives")
    expect(page.locator("#tab-blindspots")).to_contain_text("Blade Runner 2049")

    # 5. Inline + Shared watchlist button on Blindspots tab
    wl_btn = page.locator("#tab-blindspots .compare-watchlist-btn").first
    wl_btn.click()
    expect(wl_btn).to_contain_text("In shared watchlist")
    assert len(tables["watchlist_items"]) == 1

    # 6. Toggle dark mode via global header menu
    page.get_by_role("button", name="MENU", exact=True).click()
    page.get_by_role("button", name="Switch to dark mode").click()
    page.get_by_role("button", name="CLOSE", exact=True).click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(page.locator("body")).to_have_css("background-color", "rgb(19, 28, 39)")

    # 7. Zero horizontal overflow on desktop & mobile
    for width, height in ((1280, 860), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert overflow <= 1, f"Horizontal overflow {overflow}px at {width}x{height}"

    assert errors == []

from datetime import date
from threading import Thread
from types import SimpleNamespace

import dotenv
import pytest
import supabase
from playwright.sync_api import Page, expect
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

EMAIL = "profile-viewer@example.com"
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
def profile_app_url(monkeypatch):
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
                "rewatch": 0,
                "tv_show": 0,
                "poster": "/static/icona1.png",
            },
            {
                "lista_id": 2,
                "parent_id": 1,
                "movie": "Dune: Part Two",
                "p_year": 2024,
                "director": "Denis Villeneuve",
                "genre": "Sci-Fi, Adventure",
                "rating": 4,
                "v_date": today,
                "cinema": 1,
                "rewatch": 1,
                "tv_show": 0,
                "poster": "/static/icona1.png",
            },
            {
                "lista_id": 3,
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
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def signed_in_profile_page(page: Page, profile_app_url):
    def local_requests_only(route):
        if route.request.url.startswith(profile_app_url + "/"):
            route.continue_()
        else:
            route.abort()

    page.route("**/*", local_requests_only)
    page.add_init_script("""
        window.__chartRenders = [];
        window.ApexCharts = class MockApexCharts {
            constructor(el, options) {
                this.el = el;
                this.options = options;
            }
            render() {
                window.__chartRenders.push({
                    id: this.el.id,
                    tooltipTheme: this.options.tooltip?.theme,
                    foreColor: this.options.chart?.foreColor,
                });
                const marker = document.createElement("div");
                marker.className = "mock-apex-chart";
                marker.dataset.theme = this.options.tooltip?.theme || "";
                marker.textContent = "chart:" + this.el.id;
                this.el.appendChild(marker);
                return Promise.resolve();
            }
            destroy() {
                this.el.textContent = "";
            }
        };
        document.addEventListener("DOMContentLoaded", () => {
            window.closeWhatsNew?.();
        }, { once: true });
    """)

    page.goto(f"{profile_app_url}/login")
    page.locator("input[name=email]").fill(EMAIL)
    page.locator("input[name=password]").fill(PASSWORD)
    page.get_by_role("button", name="Login", exact=True).click()
    expect(page).to_have_url(f"{profile_app_url}/home")
    return page


def test_profile_editorial_layout_tabs_and_live_theme_sync(signed_in_profile_page, profile_app_url):
    page = signed_in_profile_page
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.emulate_media(color_scheme="light", reduced_motion="reduce")
    page.set_viewport_size({"width": 1280, "height": 800})

    assert page.goto(f"{profile_app_url}/profile").ok
    expect(page.locator("body")).to_have_css("background-color", "rgb(252, 251, 254)")
    expect(page.get_by_role("heading", name="viewer", exact=True)).to_be_visible()
    expect(page.locator(".profile-avatar-wrap .profile-level-badge")).to_have_text("LVL 1")
    expect(page.locator(".profile-cover")).not_to_contain_text("Personal archive")
    expect(page.locator(".profile-cover")).not_to_contain_text("Mostly drawn to")
    expect(page.locator(".profile-canon-col")).to_contain_text("Arrival")
    expect(page.locator(".profile-diary-section")).to_have_count(0)
    expect(page.locator(".profile-overview-side")).to_contain_text("Denis Villeneuve")
    expect(page.locator(".profile-ledger")).to_contain_text("Total watched")
    expect(page.locator("#tab-overview")).to_contain_text("Rating distribution")
    expect(page.locator(".profile-rating-list .sentiment-badge")).to_have_count(5)
    expect(page.locator(".profile-rating-list .sentiment-badge svg")).to_have_count(5)
    expect(page.locator(".profile-rating-list")).not_to_contain_text("★")
    expect(page.locator("#tab-overview")).not_to_contain_text("Milestones")

    # Keyboard tab navigation: Overview -> Taste & eras
    overview_tab = page.get_by_role("tab", name="Overview")
    genome_tab = page.get_by_role("tab", name="Taste & eras")
    habits_tab = page.get_by_role("tab", name="Rhythm & habits")
    data_tab = page.get_by_role("tab", name="Account & data")

    overview_tab.focus()
    page.keyboard.press("ArrowRight")
    expect(genome_tab).to_be_focused()
    expect(genome_tab).to_have_attribute("aria-selected", "true")
    expect(page.locator("#decades-chart .mock-apex-chart")).to_have_attribute("data-theme", "light")
    expect(page.locator("#radar-chart .mock-apex-chart")).to_have_attribute("data-theme", "light")

    # Toggle to dark mode via global menu and verify live chart re-theming
    page.get_by_role("button", name="MENU", exact=True).click()
    page.get_by_role("button", name="Switch to dark mode").click()
    page.get_by_role("button", name="CLOSE", exact=True).click()

    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(page.locator("body")).to_have_css("background-color", "rgb(19, 28, 39)")
    expect(page.locator("#decades-chart .mock-apex-chart")).to_have_attribute("data-theme", "dark")
    expect(page.locator("#radar-chart .mock-apex-chart")).to_have_attribute("data-theme", "dark")

    # Visit Rhythm & habits (heatmap + weekday bars + charts) & Account tabs
    habits_tab.click()
    expect(page.locator(".heatmap-week")).to_have_count(53)
    expect(page.locator(".weekday-col")).to_have_count(7)
    expect(page.locator("#line-chart .mock-apex-chart")).to_have_attribute("data-theme", "dark")
    data_tab.click()
    expect(page.get_by_role("link", name="Download CSV backup")).to_have_attribute("href", "/api/export_csv")

    # Responsive check: no horizontal overflow on desktop or mobile
    for width, height in ((1280, 800), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert overflow <= 1, f"Horizontal overflow {overflow}px at {width}x{height}"

    assert errors == []


def test_friend_profile_shows_compare_cta_and_hides_account_tab(signed_in_profile_page, profile_app_url):
    page = signed_in_profile_page
    page.emulate_media(color_scheme="light", reduced_motion="reduce")
    page.set_viewport_size({"width": 1280, "height": 800})

    assert page.goto(f"{profile_app_url}/profile/{FRIEND_USERNAME}").ok
    expect(page.locator("#profile-username")).to_have_text(FRIEND_USERNAME)
    expect(page.locator(".profile-sync-banner")).to_contain_text("taste sync")
    expect(page.get_by_role("link", name="Compare taste")).to_have_attribute("href", f"/compare/{FRIEND_USERNAME}")
    expect(page.get_by_role("link", name="View library")).to_have_attribute("href", f"/list/{FRIEND_USERNAME}")
    expect(page.get_by_role("tab", name="Account & data")).to_have_count(0)
    expect(page.locator(".profile-canon-col")).to_contain_text("Past Lives")
    expect(page.locator(".profile-overview-side")).to_contain_text("Celine Song")

from datetime import date
import re
from threading import Thread
from types import SimpleNamespace

import dotenv
import pytest
import supabase
from playwright.sync_api import Page, expect
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

EMAIL = "viewer@example.com"
PASSWORD = "browser-only-password"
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
        "users": [{"id": 1, "email": EMAIL, "username": "viewer",
                   "password": generate_password_hash(PASSWORD)}],
        "lista": [],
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

    from app import create_app
    from services import tmdb_service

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


def test_signed_in_viewer_can_add_a_movie(page: Page, app_url):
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

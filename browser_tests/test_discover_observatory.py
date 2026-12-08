import os
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import dotenv
import pytest
import supabase
from playwright.sync_api import Page, expect
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

EMAIL = "observatory@example.com"
PASSWORD = "browser-test-password"


class _Query:
    def __init__(self, rows):
        self.rows = rows
        self.filters = []

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, column, value):
        self.filters.append(lambda row: str(row.get(column)) == str(value))
        return self

    def is_(self, column, value):
        self.filters.append(lambda row: row.get(column) is None if value == "null" else True)
        return self

    def gte(self, column, value):
        self.filters.append(lambda row: row.get(column) is not None and str(row.get(column)) >= str(value))
        return self

    def lt(self, column, value):
        self.filters.append(lambda row: row.get(column) is not None and str(row.get(column)) < str(value))
        return self

    def insert(self, payload):
        row = {**payload, "id": len(self.rows) + 1}
        self.rows.append(row)
        self._inserted = [row]
        return self

    def order(self, *_args, **_kwargs):
        return self

    def range(self, start, end):
        self._slice = slice(start, end + 1)
        return self

    def limit(self, count):
        self._slice = slice(0, count)
        return self

    def execute(self):
        if hasattr(self, "_inserted"):
            return SimpleNamespace(data=self._inserted, count=len(self._inserted))
        out = [r for r in self.rows if all(fn(r) for fn in self.filters)]
        if hasattr(self, "_slice"):
            out = out[self._slice]
        return SimpleNamespace(data=out, count=len(out))


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    return {**browser_context_args, "service_workers": "block"}


def _sample_snapshot():
    films = [
        ("Solaris", 1972, "Andrei Tarkovsky", "Science Fiction, Drama", [0.95, 0.18, 0.12, 0.05], False),
        ("Blade Runner", 1982, "Ridley Scott", "Science Fiction, Thriller", [0.90, 0.35, 0.10, 0.05], False),
        ("Gattaca", 1997, "Andrew Niccol", "Science Fiction, Drama", [0.88, 0.25, 0.16, 0.08], False),
        ("Children of Men", 2006, "Alfonso Cuarón", "Science Fiction, Thriller", [0.84, 0.42, 0.12, 0.05], False),
        ("Arrival", 2016, "Denis Villeneuve", "Science Fiction, Drama", [0.93, 0.22, 0.14, 0.05], False),
        ("Dune", 2021, "Denis Villeneuve", "Science Fiction, Adventure", [0.89, 0.30, 0.12, 0.08], False),
        ("Dark", 2017, "Baran bo Odar", "Science Fiction, Mystery", [0.82, 0.48, 0.10, 0.06], True),
        ("Chinatown", 1974, "Roman Polanski", "Mystery, Thriller", [0.16, 0.94, 0.18, 0.05], False),
        ("Se7en", 1995, "David Fincher", "Crime, Thriller", [0.18, 0.92, 0.18, 0.06], False),
        ("Memories of Murder", 2003, "Bong Joon-ho", "Crime, Mystery", [0.12, 0.90, 0.24, 0.05], False),
        ("Zodiac", 2007, "David Fincher", "Crime, Mystery", [0.16, 0.93, 0.16, 0.05], False),
        ("Prisoners", 2013, "Denis Villeneuve", "Thriller, Crime", [0.22, 0.88, 0.20, 0.05], False),
        ("Anatomy of a Fall", 2023, "Justine Triet", "Mystery, Drama", [0.14, 0.84, 0.36, 0.08], False),
        ("Paris, Texas", 1984, "Wim Wenders", "Drama", [0.10, 0.15, 0.95, 0.10], False),
        ("In the Mood for Love", 2000, "Wong Kar-wai", "Drama, Romance", [0.10, 0.12, 0.94, 0.14], False),
        ("Moonlight", 2016, "Barry Jenkins", "Drama", [0.08, 0.14, 0.93, 0.12], False),
        ("Past Lives", 2023, "Celine Song", "Drama, Romance", [0.10, 0.10, 0.91, 0.22], False),
        ("Aftersun", 2022, "Charlotte Wells", "Drama", [0.09, 0.12, 0.92, 0.15], False),
        ("The Big Lebowski", 1998, "Joel Coen", "Comedy, Crime", [0.08, 0.20, 0.10, 0.94], False),
        ("The Grand Budapest Hotel", 2014, "Wes Anderson", "Comedy, Drama", [0.10, 0.12, 0.22, 0.93], False),
        ("Parasite", 2019, "Bong Joon-ho", "Comedy, Thriller", [0.12, 0.56, 0.20, 0.78], False),
        ("The Holdovers", 2023, "Alexander Payne", "Comedy, Drama", [0.06, 0.10, 0.32, 0.90], False),
    ]
    return {
        "version": "observatory-browser-v1",
        "dimensions": 4,
        "items": [
            {
                "tmdb_id": idx,
                "title": title,
                "year": year,
                "director": director,
                "genres": genres,
                "poster": "/static/icona1.png",
                "is_tv": is_tv,
                "embedding": vec,
                "vote_average": 8.1,
                "vote_count": 2400,
            }
            for idx, (title, year, director, genres, vec, is_tv) in enumerate(films, start=1)
        ],
    }


@pytest.fixture
def observatory_app_url(monkeypatch):
    tables = {
        "users": [
            {
                "id": 9,
                "username": "latent_researcher",
                "email": EMAIL,
                "password": generate_password_hash(PASSWORD, method="pbkdf2:sha256:600000"),
            }
        ],
        "lista": [
            {"lista_id": 1, "parent_id": 9, "movie": "Solaris", "p_year": 1972, "tmdb_id": 1, "director": "Andrei Tarkovsky", "genre": "Science Fiction, Drama", "rating": 5, "tv_show": 0, "cinema": 0, "rewatch": 0, "poster": "/static/icona1.png", "v_date": "2025-02-01"},
            {"lista_id": 2, "parent_id": 9, "movie": "Blade Runner", "p_year": 1982, "tmdb_id": 2, "director": "Ridley Scott", "genre": "Science Fiction, Thriller", "rating": 5, "tv_show": 0, "cinema": 1, "rewatch": 0, "poster": "/static/icona1.png", "v_date": "2025-02-10"},
            {"lista_id": 3, "parent_id": 9, "movie": "Se7en", "p_year": 1995, "tmdb_id": 9, "director": "David Fincher", "genre": "Crime, Thriller", "rating": 4, "tv_show": 0, "cinema": 0, "rewatch": 0, "poster": "/static/icona1.png", "v_date": "2025-02-14"},
            {"lista_id": 4, "parent_id": 9, "movie": "In the Mood for Love", "p_year": 2000, "tmdb_id": 15, "director": "Wong Kar-wai", "genre": "Drama, Romance", "rating": 5, "tv_show": 0, "cinema": 0, "rewatch": 0, "poster": "/static/icona1.png", "v_date": "2025-02-20"},
            {"lista_id": 5, "parent_id": 9, "movie": "The Big Lebowski", "p_year": 1998, "tmdb_id": 19, "director": "Joel Coen", "genre": "Comedy, Crime", "rating": 2, "tv_show": 0, "cinema": 0, "rewatch": 0, "poster": "/static/icona1.png", "v_date": "2025-02-25"},
        ],
        "watchlists": [{"id": 12, "owner_id": 9, "name": "Personal", "is_shared": False}],
        "watchlist_items": [
            {"id": 1, "watchlist_id": 12, "movie": "Arrival", "p_year": 2016, "tmdb_id": 5},
        ],
    }

    def table(name):
        return _Query(tables.get(name, []))

    monkeypatch.setenv("SUPABASEURL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASEKEY", "browser-test-key")
    monkeypatch.setenv("FLASK_SECRET_KEY", "browser-test-secret")
    monkeypatch.setenv("DISCOVERY_RANKING_STRATEGY", "weight_space")
    monkeypatch.delenv("TMDB_API_KEY", raising=False)
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.setattr(supabase, "create_client", lambda *args: SimpleNamespace(table=table))

    import database
    from app import create_app
    from extensions import cache

    monkeypatch.setattr(database, "client", SimpleNamespace(table=table))
    snapshot = _sample_snapshot()
    monkeypatch.setattr("services.discovery_service.load_snapshot", lambda: snapshot)

    app = create_app()
    app.config.update(TESTING=True, MAIL_SUPPRESS_SEND=True)
    cache.clear()
    with make_server("127.0.0.1", 0, app) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def test_observatory_projections_circuit_geodesic_and_themes(page: Page, observatory_app_url):
    console_errors = []
    page_errors = []
    page.on(
        "console",
        lambda msg: console_errors.append(msg.text)
        if msg.type == "error" and "ERR_FAILED" not in msg.text
        else None,
    )
    page.on("pageerror", lambda err: page_errors.append(str(err)))

    page.route(
        "**/*",
        lambda route: route.continue_()
        if route.request.url.startswith(observatory_app_url + "/")
        else route.abort(),
    )
    page.add_init_script(
        'localStorage.setItem("kineto_pwa_dismissed", "1");'
        'document.addEventListener("DOMContentLoaded", () => window.closeWhatsNew?.(), {once: true});'
    )

    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(f"{observatory_app_url}/login")
    page.locator("input[name=email]").fill(EMAIL)
    page.locator("input[name=password]").fill(PASSWORD)
    page.get_by_role("button", name="Login", exact=True).click()
    expect(page).to_have_url(f"{observatory_app_url}/home")

    # Open Discover in Light theme (Archival Paper / Distill.pub)
    page.evaluate('localStorage.setItem("kineto_theme", "light")')
    page.goto(f"{observatory_app_url}/discover")
    expect(page.locator("#discover-map")).to_be_visible(timeout=15000)
    expect(page.locator("#discover-count")).to_contain_text("22 titles")

    shot_dir = os.environ.get("OBSERVATORY_SCREENSHOT_DIR")
    if shot_dir:
        Path(shot_dir).mkdir(parents=True, exist_ok=True)
        page.wait_for_timeout(450)
        page.screenshot(path=str(Path(shot_dir) / "obs_light_overview.png"))

    # Click top recommendation in side rail to lock film & open Circuit Attribution + Counterfactual + SLERP
    page.locator("#discover-selection .discover-pick").first.click()
    expect(page.locator("#discover-panel-mode")).to_have_text("LOCKED FILM")
    circuit_summary = page.locator("#discover-selection .discover-circuit-panel summary")
    expect(circuit_summary).to_be_visible()
    circuit_summary.click()
    expect(page.locator("#discover-selection .discover-attr-row").first).to_be_visible()

    # Mute primary anchor for live counterfactual ablation
    page.locator("#discover-selection .discover-ablation-toggle").first.click()
    expect(page.locator("#discover-selection .discover-delta-banner")).to_be_visible()

    # Open SLERP Geodesic bridge film-strip
    page.get_by_role("button", name="Bridge to… ↔").click()
    page.locator(".discover-bridge-picker button", has_text="Go").click()
    expect(page.locator("#discover-geodesic-tray")).to_be_visible()
    expect(page.locator("#discover-geodesic-strip .discover-geo-card").first).to_be_visible()
    if shot_dir:
        page.wait_for_timeout(600)
        page.screenshot(path=str(Path(shot_dir) / "obs_light_circuit_geodesic.png"))

    # Switch to Dark theme + SemAxis projection
    page.evaluate('document.documentElement.dataset.theme = "dark"')
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.locator('button[data-projection="semaxis"]').click()
    expect(page.locator("#discover-semaxis-bar")).to_be_visible()
    expect(page.locator("#discover-semaxis-ortho")).to_contain_text("cos")
    if shot_dir:
        page.wait_for_timeout(650)
        page.screenshot(path=str(Path(shot_dir) / "obs_dark_semaxis.png"))

    # Switch to Preference Field and verify spread + screenshot
    page.locator("#discover-geodesic-close").click()
    page.locator("#discover-fit").click()
    page.locator('button[data-projection="preference"]').click()
    expect(page.locator("#discover")).to_have_attribute("data-projection", "preference")
    if shot_dir:
        page.wait_for_timeout(650)
        page.screenshot(path=str(Path(shot_dir) / "obs_dark_preference.png"))

    # Switch to Recommendations tab (strictly 17 unwatched recommendations, not 22)
    page.locator('button[data-view="grid"]').click()
    expect(page.locator("#discover-recommendations-view")).to_be_visible()
    expect(page.locator("#discover-scopes")).to_be_hidden()
    expect(page.locator("#discover-results .discover-card")).to_have_count(17)
    expect(page.locator("#discover-results .discover-card").first).to_contain_text("#1")
    if shot_dir:
        page.wait_for_timeout(300)
        page.screenshot(path=str(Path(shot_dir) / "obs_dark_recommendations.png"))
        page.evaluate('document.documentElement.dataset.theme = "light"')
        page.wait_for_timeout(200)
        page.screenshot(path=str(Path(shot_dir) / "obs_light_recommendations.png"))
        page.evaluate('document.documentElement.dataset.theme = "dark"')

    # Jump from a recommendation card right into the Observatory locked on that film
    page.locator("#discover-results .discover-card").first.locator(".discover-card-footer button").nth(1).click()
    expect(page.locator("#discover-map-workspace")).to_be_visible()
    expect(page.locator("#discover-panel-mode")).to_have_text("LOCKED FILM")

    # Mobile responsive check
    page.locator('button[data-projection="manifold"]').click()
    page.locator("#discover-fit").click()
    page.set_viewport_size({"width": 390, "height": 844})
    expect(page.locator("#discover-mobile-picks")).to_be_visible()
    expect(page.locator("#discover-map")).to_be_visible()
    if shot_dir:
        page.wait_for_timeout(450)
        page.screenshot(path=str(Path(shot_dir) / "obs_mobile_dark.png"))

    assert console_errors == []
    assert page_errors == []

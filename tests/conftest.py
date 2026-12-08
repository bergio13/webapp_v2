import socket
from types import SimpleNamespace

import pytest


class FakeQuery:
    def __init__(self, data=None):
        self._data = data or []

    def select(self, *args, **kwargs):
        return self

    def eq(self, *args, **kwargs):
        return self

    def gte(self, *args, **kwargs):
        return self

    def lt(self, *args, **kwargs):
        return self

    def order(self, *args, **kwargs):
        return self

    def insert(self, *args, **kwargs):
        return self

    def update(self, *args, **kwargs):
        return self

    def delete(self, *args, **kwargs):
        return self

    def ilike(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def range(self, start, end):
        return FakeQuery(self._data[start : end + 1])

    def single(self):
        return self

    def execute(self):
        return SimpleNamespace(data=self._data)


class FakeSupabaseClient:
    def table(self, _table_name):
        return FakeQuery()


def pytest_configure(config):
    # Configure the application before test modules import it during collection.
    import dotenv
    import supabase

    patch = pytest.MonkeyPatch()
    config.add_cleanup(patch.undo)
    patch.setenv("SUPABASEURL", "https://example.supabase.co")
    patch.setenv("SUPABASEKEY", "test-key")
    patch.setenv("FLASK_SECRET_KEY", "test-secret")
    patch.setenv("TMDB_API_KEY", "test-tmdb")
    patch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    patch.setenv("CINEMA_TRIVIA_LIVE_FETCH", "false")
    patch.delenv("GEMINI_API_KEY", raising=False)
    patch.delenv("OPENROUTER_SETTINGS_FILE", raising=False)
    patch.delenv("RENDER_EXTERNAL_URL", raising=False)
    patch.delenv("BASE_URL", raising=False)
    patch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    patch.setattr(supabase, "create_client", lambda *args, **kwargs: FakeSupabaseClient())

    def unexpected_network(*args, **kwargs):
        pytest.fail("Unexpected network access. Mock the external service in the test.")

    patch.setattr(socket, "getaddrinfo", unexpected_network)
    patch.setattr(socket.socket, "connect", unexpected_network)
    patch.setattr(socket.socket, "connect_ex", unexpected_network)


@pytest.fixture
def app_module():
    import app as webapp

    with webapp.app.app_context():
        webapp.cache.clear()
    return webapp


@pytest.fixture
def client(app_module, monkeypatch):
    app = app_module.app
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    with app.test_client() as test_client:
        yield test_client

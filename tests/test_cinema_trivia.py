from datetime import date
import re

import requests

from services import cinema_trivia


class DummyResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Error")

    def json(self):
        return self._payload


def test_curated_catalog_integrity():
    facts = cinema_trivia.FACTS
    assert len(facts) >= 60

    seen_texts = set()
    mmdd_re = re.compile(r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")

    for fact in facts:
        text = fact.get("text", "")
        source = fact.get("source", "")
        url = fact.get("url", "")

        assert isinstance(text, str) and len(text.strip()) >= 30
        assert len(text) <= cinema_trivia.MAX_FACT_LENGTH, f"Fact too long ({len(text)}): {text}"
        assert text not in seen_texts, f"Duplicate fact: {text}"
        seen_texts.add(text)

        assert isinstance(source, str) and source.strip()
        assert isinstance(url, str) and url.startswith("https://")

        if "date" in fact:
            assert mmdd_re.match(fact["date"]), f"Invalid date format: {fact['date']}"


def test_wikipedia_selects_film_event_and_prefers_film_page(app_module, monkeypatch):
    payload = {
        "events": [
            {
                "year": 1929,
                "text": "In Hollywood, the first Academy Awards ceremony takes place.",
                "pages": [
                    {
                        "titles": {"normalized": "Hollywood, Los Angeles"},
                        "description": "Neighborhood in Los Angeles, California, US",
                        "content_urls": {
                            "desktop": {
                                "page": "https://en.wikipedia.org/wiki/Hollywood%2C_Los_Angeles"
                            }
                        },
                    },
                    {
                        "titles": {"normalized": "1st Academy Awards"},
                        "description": "Award ceremony for films of 1927 and 1928",
                        "content_urls": {
                            "desktop": {
                                "page": "https://en.wikipedia.org/wiki/1st_Academy_Awards"
                            }
                        },
                    },
                ],
            }
        ]
    }

    monkeypatch.setattr(
        "services.cinema_trivia.requests.get",
        lambda *_args, **_kwargs: DummyResponse(payload),
    )

    with app_module.app.app_context():
        fact = cinema_trivia.get_daily_trivia(date(2026, 5, 16), allow_live=True)

    assert fact == {
        "text": "On this day in 1929: In Hollywood, the first Academy Awards ceremony takes place.",
        "source": "Wikipedia",
        "url": "https://en.wikipedia.org/wiki/1st_Academy_Awards",
    }


def test_wikipedia_prefers_specific_film_page_over_director_page(app_module, monkeypatch):
    payload = {
        "events": [
            {
                "year": 1927,
                "text": "Fritz Lang's futuristic film Metropolis is released in Germany.",
                "pages": [
                    {
                        "titles": {"normalized": "Fritz Lang"},
                        "description": "Austrian filmmaker (1890-1976)",
                        "content_urls": {
                            "desktop": {"page": "https://en.wikipedia.org/wiki/Fritz_Lang"}
                        },
                    },
                    {
                        "titles": {"normalized": "Metropolis (1927 film)"},
                        "description": "German silent science-fiction film",
                        "content_urls": {
                            "desktop": {
                                "page": "https://en.wikipedia.org/wiki/Metropolis_(1927_film)"
                            }
                        },
                    },
                ],
            }
        ]
    }

    monkeypatch.setattr(
        "services.cinema_trivia.requests.get",
        lambda *_args, **_kwargs: DummyResponse(payload),
    )

    with app_module.app.app_context():
        fact = cinema_trivia.get_daily_trivia(date(2026, 1, 10), allow_live=True)

    assert fact["source"] == "Wikipedia"
    assert fact["url"] == "https://en.wikipedia.org/wiki/Metropolis_(1927_film)"
    assert fact["text"].startswith("On this day in 1927: Fritz Lang's futuristic film Metropolis")


def test_wikipedia_rejects_violent_offtopic_and_overlong_events(app_module, monkeypatch):
    payload = {
        "events": [
            {
                "year": 2012,
                "text": (
                    "James Holmes opened fire at a movie theater in Aurora, Colorado, "
                    "killing 12 and injuring 70 others."
                ),
                "pages": [
                    {
                        "titles": {"normalized": "2012 Aurora theater shooting"},
                        "description": "Mass shooting in Colorado, U.S.",
                        "content_urls": {
                            "desktop": {
                                "page": "https://en.wikipedia.org/wiki/2012_Aurora_theater_shooting"
                            }
                        },
                    }
                ],
            },
            {
                "year": 1875,
                "text": (
                    "Pyotr Ilyich Tchaikovsky's Piano Concerto No. 1 premieres in Boston "
                    "with Hans von Bulow as soloist."
                ),
                "pages": [
                    {
                        "titles": {"normalized": "Pyotr Ilyich Tchaikovsky"},
                        "description": "Russian composer (1840-1893)",
                        "content_urls": {
                            "desktop": {
                                "page": "https://en.wikipedia.org/wiki/Pyotr_Ilyich_Tchaikovsky"
                            }
                        },
                    }
                ],
            },
            {
                "year": 1938,
                "text": (
                    "The United States Department of Justice files suit in New York City "
                    "against the motion picture industry charging violations of the Sherman "
                    "Antitrust Act in regards to the studio system."
                ),
                "pages": [
                    {
                        "titles": {"normalized": "Film"},
                        "description": "Visual art consisting of moving images",
                        "content_urls": {
                            "desktop": {"page": "https://en.wikipedia.org/wiki/Film"}
                        },
                    }
                ],
            },
        ]
    }

    monkeypatch.setattr(
        "services.cinema_trivia.requests.get",
        lambda *_args, **_kwargs: DummyResponse(payload),
    )

    with app_module.app.app_context():
        fact = cinema_trivia.get_daily_trivia(date(2026, 7, 20), allow_live=True)

    # All three Wikipedia entries must be rejected, falling back to the curated July 20 fact.
    assert "Spirited Away" in fact["text"]
    assert "date" not in fact


def test_curated_date_anniversary_and_evergreen_rotation():
    # Pinned December 8 anniversary (Georges Melies)
    dec8 = cinema_trivia.get_daily_trivia(date(2026, 12, 8), allow_live=False)
    assert "Méliès" in dec8["text"]
    assert set(dec8.keys()) == {"text", "source", "url"}

    # Non-pinned consecutive dates should yield distinct evergreen facts
    jan2 = cinema_trivia.get_daily_trivia(date(2026, 1, 2), allow_live=False)
    jan3 = cinema_trivia.get_daily_trivia(date(2026, 1, 3), allow_live=False)
    jan4 = cinema_trivia.get_daily_trivia(date(2026, 1, 4), allow_live=False)
    assert len({jan2["text"], jan3["text"], jan4["text"]}) == 3

    # Leap day works cleanly
    leap = cinema_trivia.get_daily_trivia(date(2024, 2, 29), allow_live=False)
    assert leap["text"] and leap["url"].startswith("https://")


def test_live_fetch_caches_success_for_24h_and_returns_copy(app_module, monkeypatch):
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append((url, headers, timeout))
        return DummyResponse({"events": []})

    monkeypatch.setattr("services.cinema_trivia.requests.get", fake_get)

    with app_module.app.app_context():
        first = cinema_trivia.get_daily_trivia(date(2026, 12, 8), allow_live=True)
        first["text"] = "mutated by caller"
        second = cinema_trivia.get_daily_trivia(date(2026, 12, 8), allow_live=True)

    assert len(calls) == 1
    assert "Kineto/1.0" in calls[0][1]["User-Agent"]
    assert second["text"] != "mutated by caller"
    assert "Méliès" in second["text"]


def test_live_fetch_failure_falls_back_and_uses_failure_cache_ttl(app_module, monkeypatch):
    calls = []
    cached_timeouts = []

    def fake_get(*_args, **_kwargs):
        calls.append(1)
        raise requests.Timeout("Wikipedia timed out")

    original_set = app_module.cache.set

    def spy_set(key, value, timeout=None):
        cached_timeouts.append((key, timeout))
        return original_set(key, value, timeout=timeout)

    monkeypatch.setattr("services.cinema_trivia.requests.get", fake_get)
    monkeypatch.setattr(app_module.cache, "set", spy_set)

    with app_module.app.app_context():
        first = cinema_trivia.get_daily_trivia(date(2026, 12, 28), allow_live=True)
        second = cinema_trivia.get_daily_trivia(date(2026, 12, 28), allow_live=True)

    assert len(calls) == 1
    assert "Lumière" in first["text"]
    assert first == second
    assert cached_timeouts == [
        ("cinema_trivia:v2:2026-12-28", cinema_trivia.FAILURE_CACHE_TTL)
    ]


def test_testing_mode_skips_live_network_calls(app_module, monkeypatch):
    monkeypatch.setitem(app_module.app.config, "TESTING", True)
    with app_module.app.app_context():
        # Must not trigger conftest's socket blocker
        fact = cinema_trivia.get_daily_trivia(date(2026, 5, 16))
    assert "Academy Awards" in fact["text"]

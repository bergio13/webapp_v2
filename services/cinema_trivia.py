"""Hybrid cinema facts: live Wikipedia 'On This Day' cinema events + curated fallback pool."""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path

import requests
from flask import current_app, has_app_context

from extensions import cache

logger = logging.getLogger(__name__)

_DATA_PATH = Path(__file__).resolve().parent / "data" / "cinema_facts.json"

WIKIPEDIA_ONTHISDAY_URL = (
    "https://en.wikipedia.org/api/rest_v1/feed/onthisday/events/{month:02d}/{day:02d}"
)
WIKIPEDIA_HEADERS = {
    "User-Agent": "Kineto/1.0 (cinema diary web app)",
    "Accept": "application/json",
}

MAX_FACT_LENGTH = 145
MIN_EVENT_TEXT_LENGTH = 20
DEFAULT_FETCH_TIMEOUT = 2.5
SUCCESS_CACHE_TTL = 86400  # 24 hours
FAILURE_CACHE_TTL = 1800  # 30 minutes
_CACHE_KEY_PREFIX = "cinema_trivia:v2:"

_BLOCKED_EVENT_RE = re.compile(
    r"\b("
    r"murder|murdered|murderer|shooting|shot dead|killed|killing|massacre|"
    r"bombing|bombed|assassination|assassinated|suicide|arrested|convicted|"
    r"guilty|rape|sexual assault|abuse|crash|fire|disaster|died|dies|death|"
    r"lawsuit|antitrust|riot|protest|war|battle|attack|terrorist|tragedy|"
    r"collapse|earthquake|flood|hurricane|scandal"
    r")\b",
    re.IGNORECASE,
)

_STRONG_CINEMA_PAGE_RE = re.compile(
    r"\b("
    r"animated film|silent film|documentary film|short film|feature film|"
    r"science-fiction film|horror film|comedy film|drama film|action film|"
    r"musical film|fantasy film|thriller film|western film|crime film|"
    r"biographical film|adventure film|film|films|cinema|motion picture|"
    r"academy awards?|award ceremony for films|film festival|film studio"
    r")\b",
    re.IGNORECASE,
)

_MEDIUM_CINEMA_PAGE_RE = re.compile(
    r"\b(filmmaker|film director|screenwriter|cinematographer|film producer|animator)\b",
    re.IGNORECASE,
)

_NON_CINEMA_ARTS_RE = re.compile(
    r"\b(composer|symphony|concerto|opera|ballet|album|song|band|musician|"
    r"stage play|novel|video game|television series|tv series)\b",
    re.IGNORECASE,
)

_CINEMA_TEXT_RE = re.compile(
    r"\b("
    r"film|films|movie|movies|cinema|motion picture|academy award|oscar|oscars|"
    r"film studio|film festival|cannes|sundance|box office|animated|animation|"
    r"screenplay|cinematograph|kinetoscope|technicolor|hollywood"
    r")\b",
    re.IGNORECASE,
)


def _load_curated_facts() -> tuple[dict[str, str], ...]:
    with _DATA_PATH.open("r", encoding="utf-8") as fh:
        raw_items = json.load(fh)
    return tuple(dict(item) for item in raw_items)


FACTS: tuple[dict[str, str], ...] = _load_curated_facts()

_DATE_FACTS: dict[str, tuple[dict[str, str], ...]] = {}
_EVERGREEN_FACTS: list[dict[str, str]] = []

for _fact in FACTS:
    _mmdd = _fact.get("date")
    if _mmdd:
        _DATE_FACTS.setdefault(_mmdd, []).append(_fact)  # type: ignore[arg-type]
    else:
        _EVERGREEN_FACTS.append(_fact)

_DATE_FACTS = {k: tuple(v) for k, v in _DATE_FACTS.items()}
_EVERGREEN_POOL: tuple[dict[str, str], ...] = tuple(_EVERGREEN_FACTS) or FACTS


def _public_fact(fact: dict[str, str]) -> dict[str, str]:
    return {
        "text": fact["text"],
        "source": fact["source"],
        "url": fact["url"],
    }


def _get_curated_trivia(day: date) -> dict[str, str]:
    mmdd = f"{day.month:02d}-{day.day:02d}"
    date_matches = _DATE_FACTS.get(mmdd)
    if date_matches:
        return _public_fact(date_matches[day.year % len(date_matches)])
    return _public_fact(_EVERGREEN_POOL[day.toordinal() % len(_EVERGREEN_POOL)])


def _score_wikipedia_page(page: dict) -> tuple[int, str | None]:
    url = ((page.get("content_urls") or {}).get("desktop") or {}).get("page")
    if not isinstance(url, str) or not url.startswith("https://"):
        return 0, None

    title = str((page.get("titles") or {}).get("normalized") or page.get("title") or "")
    description = str(page.get("description") or "")

    if _BLOCKED_EVENT_RE.search(description) or _BLOCKED_EVENT_RE.search(title):
        return 0, None

    has_strong = bool(
        _STRONG_CINEMA_PAGE_RE.search(description)
        or title.lower().endswith(" film)")
        or "academy award" in title.lower()
    )
    has_medium = bool(_MEDIUM_CINEMA_PAGE_RE.search(description))

    if not has_strong and not has_medium:
        return 0, None

    if _NON_CINEMA_ARTS_RE.search(description) and not has_strong:
        return 0, None

    score = 4 if has_strong else 2
    if title.lower().endswith(" film)"):
        score += 2
    elif "academy award" in description.lower() or "film studio" in description.lower():
        score += 1
    return score, url


def _format_wikipedia_text(year: int, raw_text: str) -> str:
    clean = " ".join(raw_text.split()).strip()
    if clean and clean[-1] not in ".!?":
        clean += "."
    if str(year) in clean:
        return clean
    return f"On this day in {year}: {clean}"


def _select_cinema_event(events: list[dict]) -> dict[str, str] | None:
    candidates: list[tuple[int, int, int, dict[str, str]]] = []

    for event in events:
        if not isinstance(event, dict):
            continue
        year = event.get("year")
        raw_text = event.get("text")
        pages = event.get("pages")
        if not isinstance(year, int) or year < 1880 or not isinstance(raw_text, str):
            continue
        if not isinstance(pages, list) or not pages:
            continue

        clean_text = " ".join(raw_text.split()).strip()
        if len(clean_text) < MIN_EVENT_TEXT_LENGTH:
            continue
        if _BLOCKED_EVENT_RE.search(clean_text):
            continue

        best_score = 0
        best_url: str | None = None
        for page in pages:
            if not isinstance(page, dict):
                continue
            score, url = _score_wikipedia_page(page)
            if score > best_score and url:
                best_score = score
                best_url = url

        if best_score < 2 or not best_url:
            continue
        if best_score < 6 and not _CINEMA_TEXT_RE.search(clean_text):
            continue

        formatted = _format_wikipedia_text(year, clean_text)
        if len(formatted) > MAX_FACT_LENGTH:
            continue

        candidates.append(
            (
                -best_score,
                len(formatted),
                year,
                {
                    "text": formatted,
                    "source": "Wikipedia",
                    "url": best_url,
                },
            )
        )

    if not candidates:
        return None

    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    return candidates[0][3]


def _fetch_wikipedia_cinema_event(
    day: date, timeout: float
) -> tuple[dict[str, str] | None, bool]:
    """Fetch Wikipedia On This Day events; returns (fact_or_None, fetch_succeeded)."""
    url = WIKIPEDIA_ONTHISDAY_URL.format(month=day.month, day=day.day)
    try:
        response = requests.get(url, headers=WIKIPEDIA_HEADERS, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Wikipedia cinema trivia fetch failed for %s: %s", day.isoformat(), exc)
        return None, False

    events = payload.get("events") if isinstance(payload, dict) else None
    if not isinstance(events, list):
        return None, False

    return _select_cinema_event(events), True


def _should_fetch_live(allow_live: bool | None) -> bool:
    if allow_live is not None:
        return bool(allow_live)
    if has_app_context():
        if current_app.config.get("TESTING") and not current_app.config.get(
            "CINEMA_TRIVIA_LIVE_FETCH_IN_TESTS", False
        ):
            return False
        return bool(current_app.config.get("CINEMA_TRIVIA_LIVE_FETCH", True))
    return os.environ.get("CINEMA_TRIVIA_LIVE_FETCH", "true").lower() in ("true", "1", "yes")


def _get_fetch_timeout() -> float:
    if has_app_context():
        return float(current_app.config.get("CINEMA_TRIVIA_TIMEOUT", DEFAULT_FETCH_TIMEOUT))
    try:
        return float(os.environ.get("CINEMA_TRIVIA_TIMEOUT", str(DEFAULT_FETCH_TIMEOUT)))
    except ValueError:
        return DEFAULT_FETCH_TIMEOUT


def get_daily_trivia(day: date | None = None, *, allow_live: bool | None = None) -> dict[str, str]:
    """Return a cinema fact for a date; production callers always use the current UTC day."""
    day = day if day is not None else datetime.now(timezone.utc).date()
    use_live = _should_fetch_live(allow_live)

    cache_key = f"{_CACHE_KEY_PREFIX}{day.isoformat()}"
    if use_live and has_app_context():
        cached = cache.get(cache_key)
        if isinstance(cached, dict):
            return cached.copy()

    if not use_live:
        return _get_curated_trivia(day)

    live_fact, succeeded = _fetch_wikipedia_cinema_event(day, timeout=_get_fetch_timeout())
    result = live_fact if live_fact is not None else _get_curated_trivia(day)

    if has_app_context():
        ttl = SUCCESS_CACHE_TTL if succeeded else FAILURE_CACHE_TTL
        cache.set(cache_key, result, timeout=ttl)

    return result.copy()

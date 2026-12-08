"""Shared utility functions and constants used across the application.

Keeping these separate avoids circular imports: blueprints import from here,
not from each other.
"""
import datetime
import logging
import math
import re

from flask import request
from flask_login import current_user

from database import get_movies
from services.recommendation_service import (
    build_user_watch_history_summary,
    build_watched_title_year_lookup,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Month constants
# ---------------------------------------------------------------------------

months = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]

dict_months = {
    1: "January", 2: "February", 3: "March", 4: "April",
    5: "May", 6: "June", 7: "July", 8: "August",
    9: "September", 10: "October", 11: "November", 12: "December",
}

# ---------------------------------------------------------------------------
# String helpers
# ---------------------------------------------------------------------------

def format_display_title(title: str) -> str:
    """
    Format a media title cleanly for display, capitalizing lowercased titles or TV show names
    (e.g., 'superstore, Season 4' -> 'Superstore, Season 4', 'marty supreme' -> 'Marty Supreme').
    """
    if not title or not isinstance(title, str):
        return title or ""
    
    t = title.strip()
    if not t:
        return ""

    if ',' in t:
        parts = t.split(',', 1)
        show_name = parts[0].strip()
        season_part = parts[1].strip()
        if show_name and show_name[0].islower():
            words = show_name.split()
            show_name = " ".join(
                w.capitalize() if not (w.lower() in {'a', 'an', 'the', 'of', 'in', 'on', 'at', 'to', 'for', 'and'} and i > 0) else w
                for i, w in enumerate(words)
            )
            if show_name:
                show_name = show_name[0].upper() + show_name[1:]
        return f"{show_name}, {season_part}"
    elif t[0].islower():
        words = t.split()
        res = " ".join(
            w.capitalize() if not (w.lower() in {'a', 'an', 'the', 'of', 'in', 'on', 'at', 'to', 'for', 'and'} and i > 0) else w
            for i, w in enumerate(words)
        )
        return (res[0].upper() + res[1:]) if res else t
    
    return t


def clean_and_format(word: str) -> str:
    """Normalise whitespace and clean a movie or TV title for storage."""
    if not word:
        return ""
    cleaned = " ".join(word.strip().split())
    if cleaned.islower():
        return format_display_title(cleaned)
    return cleaned


def clean_and_capitalize_name(name: str) -> str:
    """Trim, lowercase, then title-case each word of a person's name."""
    return " ".join(w.capitalize() for w in name.strip().lower().split())


def split_genres(genre_value) -> list:
    """Split a comma-separated genre string into a clean list."""
    if not genre_value:
        return []
    return [g.strip() for g in str(genre_value).split(",") if g.strip()]


def normalize_title_for_match(title) -> str:
    """Collapse whitespace and lowercase a title for deterministic matching."""
    if not title:
        return ""
    return re.sub(r"\s+", " ", str(title)).strip().lower()


def parse_year(year_value):
    """Parse a year value to int, returning None on failure."""
    try:
        return int(str(year_value).strip())
    except (TypeError, ValueError):
        return None


def extract_title_year_from_heading(heading):
    """Return ``(title, year)`` from an AI heading like ``'Movie (2023)'``."""
    if not heading:
        return None, None
    match = re.match(r"^(.*?)\s*\((\d{4})\)", heading.strip())
    if not match:
        return None, None
    return match.group(1).strip(), int(match.group(2))


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------

def get_current_year_month():
    """Return ``(year, month)`` for today, computed at call time."""
    today = datetime.date.today()
    return today.year, today.month


# ---------------------------------------------------------------------------
# Cache key helper
# ---------------------------------------------------------------------------

def make_user_cache_key() -> str:
    """Per-user cache key based on the authenticated user's ID and request path."""
    user_id = current_user.id if current_user.is_authenticated else "anonymous"
    return f"user_{user_id}_{request.path}"


# ---------------------------------------------------------------------------
# Profile statistics
# ---------------------------------------------------------------------------

_WEEKDAY_NAMES = [
    ("Mon", "Monday"),
    ("Tue", "Tuesday"),
    ("Wed", "Wednesday"),
    ("Thu", "Thursday"),
    ("Fri", "Friday"),
    ("Sat", "Saturday"),
    ("Sun", "Sunday"),
]


def _is_truthy_flag(val) -> bool:
    return val in (1, True) or str(val or "").strip().lower() in ("1", "true", "yes")


def _parse_watch_date(val) -> datetime.date | None:
    if isinstance(val, datetime.datetime):
        return val.date()
    if isinstance(val, datetime.date):
        return val
    if isinstance(val, str) and len(val.strip()) >= 10:
        try:
            return datetime.datetime.strptime(val.strip()[:10], "%Y-%m-%d").date()
        except ValueError:
            return None
    return None


def _normalize_rating(raw_rating) -> float | None:
    if raw_rating is None or str(raw_rating).strip() == "":
        return None
    try:
        r_val = float(raw_rating)
    except (ValueError, TypeError):
        return None
    if r_val > 5:
        r_val = float(math.ceil(r_val / 2.0))
    return max(1.0, min(5.0, r_val))


def _has_valid_poster(poster) -> bool:
    if not poster or not isinstance(poster, str):
        return False
    cleaned = poster.strip()
    return bool(cleaned) and cleaned.upper() != "N/A" and "placehold.co" not in cleaned


def _format_diary_date(d: datetime.date | None, current_year: int) -> str:
    if not d:
        return "—"
    short_month = months[d.month - 1][:3]
    if d.year == current_year:
        return f"{short_month} {d.day}"
    return f"{short_month} {d.day}, {d.year}"


def _build_heatmap(date_titles: dict[datetime.date, list[str]], today: datetime.date) -> tuple[list, list, int]:
    """Build a rolling 53-week Monday-to-Sunday screening calendar ending this week."""
    current_week_monday = today - datetime.timedelta(days=today.weekday())
    start_date = current_week_monday - datetime.timedelta(weeks=52)

    weeks = []
    month_labels = []
    seen_month_key = None
    last_label_col = -4
    total_year = 0

    for week_idx in range(53):
        week_days = []
        week_start = start_date + datetime.timedelta(weeks=week_idx)
        month_key = (week_start.year, week_start.month)
        if month_key != seen_month_key:
            seen_month_key = month_key
            if week_idx - last_label_col >= 3:
                month_labels.append({"col": week_idx, "label": months[week_start.month - 1][:3]})
                last_label_col = week_idx

        for day_offset in range(7):
            day = week_start + datetime.timedelta(days=day_offset)
            is_future = day > today
            titles = [] if is_future else date_titles.get(day, [])
            count = len(titles)
            total_year += count

            if is_future or count == 0:
                level = 0
            elif count == 1:
                level = 1
            elif count == 2:
                level = 2
            elif count == 3:
                level = 3
            else:
                level = 4

            date_label = f"{months[day.month - 1][:3]} {day.day}, {day.year}"
            if is_future:
                tooltip = ""
            elif count == 0:
                tooltip = f"{date_label} · No screenings"
            else:
                preview = ", ".join(titles[:3])
                extra = f" +{count - 3} more" if count > 3 else ""
                unit = "title" if count == 1 else "titles"
                tooltip = f"{date_label} · {count} {unit}: {preview}{extra}"

            week_days.append({
                "date": day.isoformat(),
                "count": count,
                "level": level,
                "is_future": is_future,
                "tooltip": tooltip,
            })
        weeks.append(week_days)

    return weeks, month_labels, total_year


def _compute_month_streaks(active_months: set[tuple[int, int]], year_now: int, month_now: int) -> tuple[int, int]:
    if not active_months:
        return 0, 0
    month_ordinals = sorted(y * 12 + (m - 1) for y, m in active_months)
    longest = 1
    run = 1
    for i in range(1, len(month_ordinals)):
        if month_ordinals[i] == month_ordinals[i - 1] + 1:
            run += 1
            longest = max(longest, run)
        else:
            run = 1

    now_ord = year_now * 12 + (month_now - 1)
    ordinal_set = set(month_ordinals)
    cursor = now_ord if now_ord in ordinal_set else (now_ord - 1 if (now_ord - 1) in ordinal_set else None)
    current = 0
    while cursor is not None and cursor in ordinal_set:
        current += 1
        cursor -= 1

    return longest, current


def get_default_profile_stats() -> dict:
    """Return a zeroed-out stats dict used as a safe fallback."""
    today = datetime.date.today()
    heatmap_weeks, heatmap_months, _ = _build_heatmap({}, today)
    return {
        "movies": [],
        "length": 0,
        "movie_count": 0,
        "tv_count": 0,
        "length_month": 0,
        "yearly_count": 0,
        "current_year": today.year,
        "avg_rating": 0,
        "positive_rate": 0,
        "critic_temperament": "Uncharted critic",
        "favorite_genre": "No movies added",
        "most_watched_genre": None,
        "highest_rated_genre": None,
        "rewatch_rate": 0,
        "rewatch_count": 0,
        "cinema_count": 0,
        "cinema_rate": 0,
        "unique_directors": 0,
        "unique_genres": 0,
        "avg_movies_per_month": 0,
        "top_directors_ranked": [],
        "total_hours_watched": 0,
        "total_days_watched": 0,
        "first_watch_year": None,
        "cinephile_level": 1,
        "cinephile_archetype": "NEOPHYTE LOG INITIATE",
        "taste_bio": "No screenings logged yet. Start logging films to build your personal cinema monograph.",
        "crowned_canon": [],
        "recent_diary": [],
        "cover_poster": None,
        "decades_distribution": [],
        "peak_decade": None,
        "oldest_film": None,
        "newest_film": None,
        "median_release_year": None,
        "heatmap_weeks": heatmap_weeks,
        "heatmap_months": heatmap_months,
        "heatmap_total_year": 0,
        "weekday_distribution": [
            {"short": short, "full": full, "count": 0, "pct": 0.0, "bar_pct": 0.0, "is_peak": False}
            for short, full in _WEEKDAY_NAMES
        ],
        "peak_weekday": None,
        "longest_month_streak": 0,
        "current_month_streak": 0,
        "record_month": None,
        "ratings_histogram": [
            {"stars": 5, "label": "5★", "count": 0, "pct": 0.0},
            {"stars": 4, "label": "4★", "count": 0, "pct": 0.0},
            {"stars": 3, "label": "3★", "count": 0, "pct": 0.0},
            {"stars": 2, "label": "2★", "count": 0, "pct": 0.0},
            {"stars": 1, "label": "1★", "count": 0, "pct": 0.0},
        ],
        "ratings_distribution": {
            "loved": 0, "liked": 0, "ok": 0, "disliked": 0, "hated": 0,
            "high": 0, "mid": 0, "low": 0
        },
        "milestone_badges": [
            {"id": "century", "name": "Century Club", "desc": "Logged 100+ titles", "icon": "💯", "earned": False, "progress": "0/100"},
            {"id": "cinema", "name": "Cinema Pioneer", "desc": "10+ theatre viewings", "icon": "🎟️", "earned": False, "progress": "0/10"},
            {"id": "rewatch", "name": "Rewatch Master", "desc": "15+ cherished rewatches", "icon": "🔄", "earned": False, "progress": "0/15"},
            {"id": "diverse", "name": "Genre Voyager", "desc": "Explored 8+ unique genres", "icon": "🪐", "earned": False, "progress": "0/8"},
        ],
    }


def build_profile_stats(user_id) -> dict:
    """Compute full profile statistics for *user_id*."""
    stats = get_default_profile_stats()
    today = datetime.date.today()
    year_now, month_now = get_current_year_month()
    movies = get_movies(user_id)

    stats["movies"] = movies
    stats["length"] = len(movies)
    stats["current_year"] = year_now

    month_movies_count = 0
    yearly_movies_count = 0
    tv_count = 0
    movie_count = 0

    ratings: list[float] = []
    genre_scores: dict[str, float] = {}
    genre_counts: dict[str, int] = {}
    genre_ratings: dict[str, list[float]] = {}
    unique_genres: set[str] = set()
    unique_directors: set[str] = set()
    active_months: set[tuple[int, int]] = set()
    month_bucket_counts: dict[tuple[int, int], int] = {}
    date_titles: dict[datetime.date, list[str]] = {}
    weekday_counts = [0] * 7
    watch_dates: list[datetime.date] = []
    release_years: list[int] = []
    decade_counts: dict[int, int] = {}
    oldest_entry = None
    newest_entry = None

    rewatch_count = 0
    cinema_count = 0

    director_counts: dict[str, int] = {}
    director_ratings: dict[str, list[float]] = {}
    director_best_film: dict[str, tuple[float, str]] = {}

    enriched_entries = []

    for idx, movie in enumerate(movies):
        title = str(movie.get("movie") or "").strip()
        r_val = _normalize_rating(movie.get("rating"))
        if r_val is not None:
            ratings.append(r_val)

        is_rewatch = _is_truthy_flag(movie.get("rewatch"))
        is_cinema = _is_truthy_flag(movie.get("cinema"))
        is_tv = _is_truthy_flag(movie.get("tv_show"))

        if is_rewatch:
            rewatch_count += 1
        if is_cinema:
            cinema_count += 1
        if is_tv:
            tv_count += 1
        else:
            movie_count += 1

        director = str(movie.get("director") or "").strip()
        if director and director.lower() != "unknown":
            unique_directors.add(director)
            director_counts[director] = director_counts.get(director, 0) + 1
            if r_val is not None:
                director_ratings.setdefault(director, []).append(r_val)
            best_score = r_val if r_val is not None else 0.0
            prev_best = director_best_film.get(director)
            if title and (prev_best is None or best_score > prev_best[0]):
                director_best_film[director] = (best_score, title)

        watched_date = _parse_watch_date(movie.get("v_date"))
        if watched_date is not None:
            watch_dates.append(watched_date)
            if watched_date.year == year_now:
                yearly_movies_count += 1
                if watched_date.month == month_now:
                    month_movies_count += 1
            ym = (watched_date.year, watched_date.month)
            active_months.add(ym)
            month_bucket_counts[ym] = month_bucket_counts.get(ym, 0) + 1
            date_titles.setdefault(watched_date, []).append(title or "Untitled")
            weekday_counts[watched_date.weekday()] += 1

        p_year = parse_year(movie.get("p_year"))
        if p_year is not None and 1888 <= p_year <= year_now + 2:
            release_years.append(p_year)
            bucket = 1960 if p_year < 1970 else (p_year // 10) * 10
            decade_counts[bucket] = decade_counts.get(bucket, 0) + 1
            if title:
                if oldest_entry is None or p_year < oldest_entry["year"]:
                    oldest_entry = {"movie": title, "year": p_year}
                if newest_entry is None or p_year > newest_entry["year"]:
                    newest_entry = {"movie": title, "year": p_year}

        for genre in split_genres(movie.get("genre")):
            if genre.lower() == "unknown":
                continue
            unique_genres.add(genre)
            genre_counts[genre] = genre_counts.get(genre, 0) + 1
            genre_scores[genre] = genre_scores.get(genre, 0) + 1
            if r_val is not None:
                genre_ratings.setdefault(genre, []).append(r_val)
                if r_val > 3:
                    genre_scores[genre] += (r_val - 3)

        poster = (movie.get("poster") or "").strip() if isinstance(movie.get("poster"), str) else ""
        enriched_entries.append({
            "id": movie.get("id", idx),
            "movie": title or "Untitled",
            "director": director if director and director.lower() != "unknown" else "",
            "p_year": p_year or movie.get("p_year") or "",
            "rating": int(round(r_val)) if r_val is not None else 3,
            "rating_float": r_val if r_val is not None else 0.0,
            "poster": poster,
            "has_poster": _has_valid_poster(poster),
            "cinema": is_cinema,
            "rewatch": is_rewatch,
            "tv_show": 1 if is_tv else 0,
            "tmdb_id": movie.get("tmdb_id") or "",
            "v_date": watched_date,
            "v_date_label": _format_diary_date(watched_date, year_now),
        })

    stats["length_month"] = month_movies_count
    stats["yearly_count"] = yearly_movies_count
    stats["movie_count"] = movie_count
    stats["tv_count"] = tv_count

    fav_genre = max(genre_scores, key=genre_scores.get) if genre_scores else "No movies added"
    stats["favorite_genre"] = fav_genre
    stats["avg_rating"] = round(sum(ratings) / len(ratings), 2) if ratings else 0
    stats["positive_rate"] = (
        round((sum(1 for r in ratings if round(r) >= 4) / len(ratings)) * 100, 1) if ratings else 0
    )

    if not ratings:
        stats["critic_temperament"] = "Uncharted critic"
    elif stats["avg_rating"] >= 4.25:
        stats["critic_temperament"] = "Generous enthusiast"
    elif stats["avg_rating"] >= 3.8:
        stats["critic_temperament"] = "Warm curator"
    elif stats["avg_rating"] >= 3.25:
        stats["critic_temperament"] = "Balanced critic"
    elif stats["avg_rating"] >= 2.6:
        stats["critic_temperament"] = "Selective eye"
    else:
        stats["critic_temperament"] = "Tough critic"

    if genre_counts:
        top_g = max(genre_counts.items(), key=lambda item: item[1])
        stats["most_watched_genre"] = {"genre": top_g[0], "count": top_g[1]}

    qualified_genres = [
        (g, sum(vals) / len(vals), len(vals))
        for g, vals in genre_ratings.items()
        if len(vals) >= 3
    ]
    if not qualified_genres:
        qualified_genres = [
            (g, sum(vals) / len(vals), len(vals))
            for g, vals in genre_ratings.items()
            if vals
        ]
    if qualified_genres:
        best_g = max(qualified_genres, key=lambda item: (item[1], item[2]))
        stats["highest_rated_genre"] = {
            "genre": best_g[0],
            "avg_rating": round(best_g[1], 2),
            "count": best_g[2],
        }

    stats["rewatch_rate"] = (
        round((rewatch_count / stats["length"]) * 100, 1) if stats["length"] else 0
    )
    stats["rewatch_count"] = rewatch_count
    stats["cinema_count"] = cinema_count
    stats["cinema_rate"] = (
        round((cinema_count / stats["length"]) * 100, 1) if stats["length"] else 0
    )
    stats["unique_directors"] = len(unique_directors)
    stats["unique_genres"] = len(unique_genres)
    stats["avg_movies_per_month"] = (
        round(stats["length"] / len(active_months), 2) if active_months else 0
    )

    # Top directors (enriched with per-director average rating & standout title)
    sorted_directors = sorted(
        director_counts.items(),
        key=lambda x: (
            x[1],
            (sum(director_ratings.get(x[0], [])) / len(director_ratings[x[0]])) if director_ratings.get(x[0]) else 0,
        ),
        reverse=True,
    )
    stats["top_directors_ranked"] = [
        {
            "director": d,
            "count": c,
            "avg_rating": round(sum(director_ratings[d]) / len(director_ratings[d]), 1)
            if director_ratings.get(d) else None,
            "top_film": director_best_film.get(d, (0, ""))[1],
        }
        for d, c in sorted_directors[:5]
    ]

    # Hours, Days, Archive Span & Level
    total_films = stats["length"]
    stats["total_hours_watched"] = round((total_films * 115) / 60)
    stats["total_days_watched"] = round(stats["total_hours_watched"] / 24.0, 1)
    stats["first_watch_year"] = min(d.year for d in watch_dates) if watch_dates else None
    stats["cinephile_level"] = max(1, total_films // 20)

    # Crowned Canon (4 top-rated distinct titles with posters preferred)
    canon_candidates = sorted(
        enriched_entries,
        key=lambda item: (
            item["rating"] == 5,
            item["has_poster"],
            item["rating_float"],
            item["v_date"] or datetime.date.min,
            item["id"],
        ),
        reverse=True,
    )
    crowned = []
    seen_canon = set()
    for entry in canon_candidates:
        key = (normalize_title_for_match(entry["movie"]), entry["p_year"])
        if key in seen_canon:
            continue
        seen_canon.add(key)
        crowned.append(entry)
        if len(crowned) == 4:
            break
    stats["crowned_canon"] = crowned

    # Recent Screening Diary (last 5 watches)
    recent_sorted = sorted(
        enriched_entries,
        key=lambda item: (item["v_date"] or datetime.date.min, item["id"]),
        reverse=True,
    )
    stats["recent_diary"] = recent_sorted[:5]

    cover_poster = next((item["poster"] for item in crowned if item["has_poster"]), None)
    if not cover_poster:
        cover_poster = next((item["poster"] for item in stats["recent_diary"] if item["has_poster"]), None)
    stats["cover_poster"] = cover_poster

    # Release Decades & Era Span
    if release_years:
        sorted_years = sorted(release_years)
        mid = len(sorted_years) // 2
        stats["median_release_year"] = sorted_years[mid]
        stats["oldest_film"] = oldest_entry
        stats["newest_film"] = newest_entry

        total_years = len(release_years)
        decades = []
        for bucket in sorted(decade_counts.keys()):
            label = "Pre-70s" if bucket == 1960 else f"{bucket}s"
            cnt = decade_counts[bucket]
            decades.append({
                "decade": label,
                "count": cnt,
                "pct": round((cnt / total_years) * 100, 1),
            })
        stats["decades_distribution"] = decades
        stats["peak_decade"] = max(decades, key=lambda item: item["count"])

    # 52-Week Screening Heatmap, Day-of-Week Ritual & Streaks
    heatmap_weeks, heatmap_months, heatmap_total = _build_heatmap(date_titles, today)
    stats["heatmap_weeks"] = heatmap_weeks
    stats["heatmap_months"] = heatmap_months
    stats["heatmap_total_year"] = heatmap_total

    total_dated = sum(weekday_counts)
    max_weekday = max(weekday_counts) if weekday_counts else 0
    peak_idx = weekday_counts.index(max_weekday) if max_weekday > 0 else None
    weekday_dist = []
    for i, (short, full) in enumerate(_WEEKDAY_NAMES):
        cnt = weekday_counts[i]
        weekday_dist.append({
            "short": short,
            "full": full,
            "count": cnt,
            "pct": round((cnt / total_dated) * 100, 1) if total_dated else 0.0,
            "bar_pct": round((cnt / max_weekday) * 100, 1) if max_weekday else 0.0,
            "is_peak": i == peak_idx,
        })
    stats["weekday_distribution"] = weekday_dist
    stats["peak_weekday"] = weekday_dist[peak_idx] if peak_idx is not None else None

    longest_streak, current_streak = _compute_month_streaks(active_months, year_now, month_now)
    stats["longest_month_streak"] = longest_streak
    stats["current_month_streak"] = current_streak

    if month_bucket_counts:
        rec_ym, rec_count = max(month_bucket_counts.items(), key=lambda item: (item[1], item[0]))
        stats["record_month"] = {
            "label": f"{months[rec_ym[1] - 1][:3]} {rec_ym[0]}",
            "count": rec_count,
        }

    # Cinephile Persona Archetype
    if total_films == 0:
        stats["cinephile_archetype"] = "NEOPHYTE LOG INITIATE"
    elif stats["cinema_rate"] >= 35:
        stats["cinephile_archetype"] = "SILVER SCREEN DEVOTEE"
    elif stats["rewatch_rate"] >= 25:
        stats["cinephile_archetype"] = "COMFORT CANON ARCHIVIST"
    elif fav_genre in ["Sci-Fi", "Fantasy"]:
        stats["cinephile_archetype"] = "WORLDBUILDER EXPLORER"
    elif fav_genre == "Horror":
        stats["cinephile_archetype"] = "MIDNIGHT DREAD SEEKER"
    elif fav_genre in ["Drama", "Crime", "Mystery"]:
        stats["cinephile_archetype"] = "AUTEUR SPECIALIST"
    elif fav_genre == "Animation":
        stats["cinephile_archetype"] = "ANIMA VISIONARY"
    elif fav_genre in ["Comedy", "Romance"]:
        stats["cinephile_archetype"] = "FEEL-GOOD CINETASTE"
    elif total_films >= 250:
        stats["cinephile_archetype"] = "CINEPHILE VETERAN"
    else:
        stats["cinephile_archetype"] = "CYBER CINEPHILE OPERATOR"

    # Editorial Taste Bio (1 natural sentence synthesized from real data)
    if total_films > 0:
        top_two_genres = [g for g, _ in sorted(genre_counts.items(), key=lambda x: x[1], reverse=True)[:2]]
        if len(top_two_genres) == 2:
            genre_phrase = f"{top_two_genres[0]} and {top_two_genres[1]}"
        elif len(top_two_genres) == 1:
            genre_phrase = top_two_genres[0]
        else:
            genre_phrase = "eclectic cinema"

        era_phrase = f" from the {stats['peak_decade']['decade']}" if stats["peak_decade"] else ""
        director_phrase = (
            f", with {stats['top_directors_ranked'][0]['director']} most revisited"
            if stats["top_directors_ranked"]
            else ""
        )
        title_word = "title" if total_films == 1 else "titles"
        stats["taste_bio"] = (
            f"Mostly drawn to {genre_phrase}{era_phrase}, averaging {stats['avg_rating']}/5 "
            f"across {total_films} logged {title_word}{director_phrase}."
        )

    # Rating distribution & histogram
    total_rated = len(ratings) or 1
    c5 = sum(1 for r in ratings if round(r) == 5)
    c4 = sum(1 for r in ratings if round(r) == 4)
    c3 = sum(1 for r in ratings if round(r) == 3)
    c2 = sum(1 for r in ratings if round(r) == 2)
    c1 = sum(1 for r in ratings if round(r) == 1)

    stats["ratings_histogram"] = [
        {"stars": 5, "label": "5★", "count": c5, "pct": round((c5 / total_rated) * 100, 1)},
        {"stars": 4, "label": "4★", "count": c4, "pct": round((c4 / total_rated) * 100, 1)},
        {"stars": 3, "label": "3★", "count": c3, "pct": round((c3 / total_rated) * 100, 1)},
        {"stars": 2, "label": "2★", "count": c2, "pct": round((c2 / total_rated) * 100, 1)},
        {"stars": 1, "label": "1★", "count": c1, "pct": round((c1 / total_rated) * 100, 1)},
    ]

    stats["ratings_distribution"] = {
        "loved": c5,
        "liked": c4,
        "ok": c3,
        "disliked": c2,
        "hated": c1,
        "high": c5,
        "mid": c3 + c4,
        "low": c1 + c2,
    }

    # Milestones (kept in payload for backwards compatibility)
    stats["milestone_badges"] = [
        {
            "id": "century",
            "name": "Century Club",
            "desc": "Logged 100+ titles",
            "icon": "💯",
            "earned": total_films >= 100,
            "progress": f"{min(100, total_films)}/100" if total_films < 100 else "UNLOCKED"
        },
        {
            "id": "cinema",
            "name": "Cinema Pioneer",
            "desc": "10+ theatre viewings",
            "icon": "🎟️",
            "earned": cinema_count >= 10,
            "progress": f"{min(10, cinema_count)}/10" if cinema_count < 10 else "UNLOCKED"
        },
        {
            "id": "rewatch",
            "name": "Rewatch Master",
            "desc": "15+ cherished rewatches",
            "icon": "🔄",
            "earned": rewatch_count >= 15,
            "progress": f"{min(15, rewatch_count)}/15" if rewatch_count < 15 else "UNLOCKED"
        },
        {
            "id": "diverse",
            "name": "Genre Voyager",
            "desc": "Explored 8+ unique genres",
            "icon": "🪐",
            "earned": len(unique_genres) >= 8,
            "progress": f"{min(8, len(unique_genres))}/8" if len(unique_genres) < 8 else "UNLOCKED"
        }
    ]

    return stats


# ---------------------------------------------------------------------------
# Watch-history helpers
# ---------------------------------------------------------------------------

def get_watched_title_year_lookup(user_id) -> set:
    """Return a ``{(normalized_title, year)}`` set for movies already watched."""
    try:
        from database import get_movies
        movies = get_movies(user_id)
    except Exception:
        logger.exception("Failed to build watched lookup for user %s", user_id)
        return set()
    return build_watched_title_year_lookup(movies)


def get_user_watch_history_summary(
    user_id,
    history_profile: str = "balanced",
    max_cap: int = 60,
    history_profile_labels: dict | None = None,
) -> str:
    """Return a formatted watch-history string for the AI prompt.

    *history_profile_labels* is injected by the caller (from ``services.discover_service``)
    to avoid a circular import at module load time.
    """
    if history_profile_labels is None:
        history_profile_labels = {
            "recent": "Recent Favorites",
            "balanced": "Balanced Mix",
            "all_time": "All-Time Profile",
        }
    try:
        from database import get_movies
        movies = get_movies(user_id)
        return build_user_watch_history_summary(
            movies,
            history_profile=history_profile,
            max_cap=max_cap,
            history_profile_labels=history_profile_labels,
        )
    except Exception:
        logger.exception("Error building watch history for user %s", user_id)
        return "Unable to retrieve watch history."

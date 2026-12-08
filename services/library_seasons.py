"""Collect the saved season entries for each show in the library grid."""

import re
from collections import defaultdict

from services import tmdb_service


_NUMBERED_SEASON = re.compile(
    r"(.+?)(?:\s*,\s*|\s*[-\u2013\u2014]\s*|\s*\(\s*|\s+)(?:season\s*|stagione\s*|s)(\d+)\)?",
    re.IGNORECASE,
)


def _title_key(title):
    return " ".join(title.casefold().split())


def _season_entry(movie):
    title = movie["movie"].strip()
    saved_number = movie.get("season")
    saved_number = int(saved_number) if str(saved_number).isdigit() else None
    match = _NUMBERED_SEASON.fullmatch(title)
    if match:
        series, label = match.groups()
        number = int(label)
    else:
        # The add form stores named seasons as "Series title, Season name".
        series, separator, label = title.rpartition(",")
        if not separator and saved_number is not None:
            series, label = title, str(saved_number)
        number = 0 if label.strip().casefold() == "specials" else None
    if not series.strip() or not label.strip():
        return None

    return series.strip(), saved_number if saved_number is not None else number, _title_key(label)


def build_season_stacks(movies):
    series_entries = defaultdict(list)
    for movie in movies:
        if movie["tv_show"] and (parsed := _season_entry(movie)):
            series, number, label = parsed
            series_entries[_title_key(series)].append((movie, series, number, label))

    stacks = []
    for entries in series_entries.values():
        known_ids = {str(movie["tmdb_id"]) for movie, *_ in entries if movie.get("tmdb_id")}
        fallback_id = next(iter(known_ids)) if len(known_ids) == 1 else None
        by_series = defaultdict(list)
        for movie, series, number, label in entries:
            series_id = str(movie["tmdb_id"]) if movie.get("tmdb_id") else fallback_id
            by_series[series_id].append((movie, series, number, label))

        for series_id, group in by_series.items():
            numbers_by_label = {label: number for _, _, number, label in group if number is not None}
            group = [
                (movie, series, number if number is not None else numbers_by_label.get(label), label)
                for movie, series, number, label in group
            ]
            seasons = dict.fromkeys(
                number if number is not None else label for _, _, number, label in group
            )
            if len(seasons) < 2:
                continue
            group.sort(key=lambda entry: (entry[2] is None, entry[2] or 0, entry[3]))
            stacks.append({
                "title": group[0][1],
                "count": len(seasons),
                "series_id": series_id,
                "seasons": list(seasons),
                "movies": [movie for movie, *_ in group],
            })
    return stacks


def get_season_air_years(series_id, title, year):
    if not series_id:
        title_key = _title_key(title)
        matches = {
            result["id"]: result for result in tmdb_service.search_titles(title, is_tv=True)
            if result.get("type") == "tv" and result.get("id")
            and _title_key(result["title"]) == title_key
        }
        by_year = {key for key, result in matches.items() if str(result.get("year")) == str(year)}
        candidates = by_year or matches
        if len(candidates) != 1:
            return []
        series_id = next(iter(candidates))

    series = tmdb_service.get_tv_series_seasons(series_id)
    return [
        {"number": season["number"], "name": _title_key(season["name"]), "year": int(season["year"])}
        for season in (series or {}).get("seasons", [])
        if re.fullmatch(r"[1-9][0-9]{3}", str(season.get("year")))
    ]

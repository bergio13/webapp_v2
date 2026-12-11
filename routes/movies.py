"""Movies blueprint — add, edit, and remove movie entries."""
import re
from datetime import date

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from database import get_movie_by_id, insert_movies, remove_movie_by_id, update_movie
from extensions import cache, limiter
from services import tmdb_service
from utils import clean_and_capitalize_name

movies_bp = Blueprint("movies", __name__)

_NO_POSTER = "https://via.placeholder.com/200x300?text=No+Poster"


def _clear_user_cache():
    """Invalidate all cached data (SimpleCache — clears everything)."""
    cache.clear()


# ---------------------------------------------------------------------------
# Add
# ---------------------------------------------------------------------------

_ADD_WATCH_FIELDS = (
    "mode", "title", "director", "year", "date", "rating", "rewatch", "tv", "season",
    "cinema", "tmdb_id", "poster_url", "season_name", "season_poster",
)


def _tmdb_poster(value):
    """Accept only TMDB image URLs as poster fallbacks submitted by the form."""
    if re.fullmatch(r"https://image\.tmdb\.org/t/p/(?:w[0-9]+|original)/[A-Za-z0-9._-]+", value):
        return value
    return None


def _watch_metadata(form, tmdb_id, season_number, is_tv):
    title = form["title"]
    director = clean_and_capitalize_name(form["director"]) if form["director"] else ""
    poster = _tmdb_poster(form["poster_url"]) if tmdb_id else None

    if is_tv:
        series = tmdb_service.get_tv_series_seasons(tmdb_id) if tmdb_id else None
        series = series or {}
        season = next(
            (item for item in series.get("seasons", []) if item["number"] == season_number),
            {},
        )
        default_name = "Specials" if season_number == 0 else f"Season {season_number}"
        season_name = season.get("name") or (form["season_name"] if tmdb_id else "") or default_name
        season_poster = _tmdb_poster(form["season_poster"]) if tmdb_id else None
        return (
            f"{title}, {season_name}",
            director or series.get("director") or "Unknown",
            series.get("genre") or "TV Series",
            season.get("poster") or season_poster or series.get("poster") or poster or _NO_POSTER,
        )

    details = {}
    if tmdb_id:
        details = tmdb_service.get_movie_details(
            title, form["year"], director, tmdb_id=tmdb_id, exact_only=True,
        ) or {}
    detail_poster = details.get("poster")
    if poster and detail_poster and ("placeholder" in detail_poster or "placehold.co" in detail_poster):
        detail_poster = None
    return (
        title,
        director or details.get("director") or "Unknown",
        details.get("genre") or "Unknown",
        detail_poster or poster or _NO_POSTER,
    )


@movies_bp.route("/add_movie", methods=["GET", "POST"])
@login_required
@limiter.limit("100 per hour")
def add_movie():
    if request.method == "GET":
        form = {field: "" for field in _ADD_WATCH_FIELDS}
        for key in ("title", "director", "year", "date", "tv"):
            val = request.args.get(key, "").strip()
            if val:
                form[key] = val
        if form["tv"] not in ("0", "1"):
            form["tv"] = "0"
        return render_template("library/add_movie.html", form=form, errors={})

    form = {field: request.form.get(field, "").strip() for field in _ADD_WATCH_FIELDS}

    errors = {}
    tmdb_id = request.form.get("tmdb_id", type=int) if form["mode"] == "search" else None
    if not form["title"]:
        errors["title"] = "Enter a title."
    elif form["mode"] != "manual" and (tmdb_id is None or tmdb_id <= 0):
        errors["title"] = "Select a search result or add the title manually."

    if form["rating"] not in {"1", "2", "3", "4", "5"}:
        errors["rating"] = "Choose a rating."
    try:
        watch_date = date.fromisoformat(form["date"]).isoformat()
        if watch_date != form["date"]:
            raise ValueError
    except ValueError:
        errors["date"] = "Enter a valid watch date."

    year = request.form.get("year", type=int)
    if form["year"] and (year is None or len(form["year"]) != 4 or year < 1000):
        errors["year"] = "Enter a four-digit year."

    season_number = request.form.get("season", type=int)
    is_tv = form["tv"] == "1" or (form["mode"] == "manual" and bool(form["season"]))
    if is_tv and (season_number is None or season_number < 0):
        errors["season"] = "Choose a season."

    if errors:
        return render_template("library/add_movie.html", form=form, errors=errors), 400

    try:
        title, director, genre, poster = _watch_metadata(form, tmdb_id, season_number, is_tv)
        insert_movies(
            title, director, genre, year, watch_date, int(form["rating"]),
            form["rewatch"] == "1", is_tv, poster, current_user.id, form["cinema"] == "1",
        )
    except Exception:
        current_app.logger.exception("Error adding movie")
        errors["save"] = "Could not save this watch. Try again."
        return render_template("library/add_movie.html", form=form, errors=errors), 500

    _clear_user_cache()
    flash(f"Saved {title}.", category="success")
    return redirect(url_for("movies.add_movie"), code=303)


@movies_bp.route("/search_tmdb", methods=["GET"])
@login_required
@limiter.limit("100 per hour")
def search_tmdb():
    query = request.args.get("q", "").strip()
    if len(query) < 2:
        return jsonify([])

    is_tv = request.args.get("tv") == "1"
    if request.args.get("feedback") != "1":
        return jsonify(tmdb_service.search_titles(query, is_tv=is_tv))

    try:
        return jsonify(tmdb_service.search_titles(query, is_tv=is_tv, raise_on_error=True))
    except Exception:
        current_app.logger.exception("TMDB title search failed")
        return jsonify({"error": "Could not search titles."}), 502


@movies_bp.route("/api/tv/<int:series_id>/seasons", methods=["GET"])
@login_required
@limiter.limit("100 per hour")
def tv_seasons(series_id):
    series = tmdb_service.get_tv_series_seasons(series_id)
    if series is None:
        return jsonify({"error": "Could not load seasons."}), 502
    return jsonify({
        "seasons": series["seasons"], "poster": series["poster"], "director": series["director"],
    })


@movies_bp.route("/api/director", methods=["GET"])
@login_required
@limiter.limit("200 per hour")
def api_director():
    media_id = request.args.get("id", type=int)
    media_type = request.args.get("type")
    if not media_id or media_id < 0 or media_type not in {"movie", "tv"}:
        return jsonify({"director": ""})
    director = tmdb_service.get_director_by_id(media_id, media_type)
    return jsonify({"director": director or ""})



# ---------------------------------------------------------------------------
# Remove
# ---------------------------------------------------------------------------

@movies_bp.route("/remove_movie", methods=["GET", "POST"])
@login_required
@limiter.limit("30 per hour")
def remove_movie():
    if request.method == "GET":
        return redirect("/home")

    data = request.get_json(silent=True) if request.is_json else request.form
    raw_id = data.get("movie_id") if hasattr(data, "get") else None
    try:
        movie_id = int(str(raw_id))
    except ValueError:
        movie_id = 0

    wants_json = request.is_json or request.accept_mimetypes.best == "application/json"
    status = 200
    if movie_id <= 0:
        message, status = "A valid movie ID is required", 400
    else:
        try:
            if remove_movie_by_id(movie_id, current_user.id):
                _clear_user_cache()
                message = "Movie removed"
            else:
                message, status = "Movie not found", 404
        except Exception:
            current_app.logger.exception("Error removing movie")
            message, status = "Could not remove movie", 500

    if wants_json:
        return jsonify({"success": status == 200, "message": message}), status
    flash(message, "success" if status == 200 else "error")
    return redirect("/home")


# ---------------------------------------------------------------------------
# Edit
# ---------------------------------------------------------------------------

def _safe_next_url(raw_next, fallback="/home"):
    if not raw_next or not isinstance(raw_next, str):
        return fallback
    candidate = raw_next.strip()
    if candidate.startswith("/") and not candidate.startswith("//"):
        return candidate
    return fallback


def _normalize_rating_5(raw_rating):
    try:
        value = int(float(raw_rating))
    except (TypeError, ValueError):
        return 3
    if value > 5:
        value = (value + 1) // 2
    return max(1, min(5, value))


def _iso_date_prefix(raw_date):
    if not raw_date:
        return ""
    text = str(raw_date).strip()
    return text[:10] if len(text) >= 10 else text


def _build_edit_form_from_entry(entry):
    return {
        "movie_id": str(entry.get("id") or ""),
        "movie": entry.get("movie") or "",
        "director": entry.get("director") or "",
        "year": str(entry.get("p_year") or ""),
        "date": _iso_date_prefix(entry.get("v_date")),
        "rating": str(_normalize_rating_5(entry.get("rating"))),
        "genre": entry.get("genre") or "",
        "tv": "1" if int(entry.get("tv_show") or 0) == 1 else "0",
        "cinema": "1" if int(entry.get("cinema") or 0) == 1 else "0",
        "rewatch": "1" if int(entry.get("rewatch") or 0) == 1 else "0",
        "poster": entry.get("poster") or "",
        "tmdb_id": "",
        "poster_url": "",
        "season_poster": "",
    }


def _resolve_edit_metadata(existing, title, p_year, tv_show, genre, tmdb_id, poster_url, season_poster, refresh_tmdb):
    poster = existing.get("poster") or ""
    resolved_genre = genre

    chosen_poster = _tmdb_poster(season_poster) or _tmdb_poster(poster_url)
    if tmdb_id and tmdb_id > 0:
        if chosen_poster:
            poster = chosen_poster
        if tv_show == "1":
            series = tmdb_service.get_tv_series_seasons(tmdb_id) or {}
            if not chosen_poster and series.get("poster"):
                poster = series["poster"]
            if not resolved_genre and series.get("genre"):
                resolved_genre = series["genre"]
        else:
            details = tmdb_service.get_movie_details(
                title, str(p_year), tmdb_id=tmdb_id, exact_only=True,
            ) or {}
            detail_poster = details.get("poster")
            if not chosen_poster and detail_poster and "placeholder" not in detail_poster and "placehold.co" not in detail_poster:
                poster = detail_poster
            if not resolved_genre and details.get("genre"):
                resolved_genre = details["genre"]
    elif refresh_tmdb:
        if tv_show == "1":
            details = tmdb_service.get_tv_details(title, str(p_year), 1) or {}
        else:
            details = tmdb_service.get_movie_details(title, str(p_year)) or {}
        fetched_poster = details.get("poster")
        if fetched_poster and "placeholder" not in fetched_poster and "placehold.co" not in fetched_poster:
            poster = fetched_poster
        if not resolved_genre and details.get("genre"):
            resolved_genre = details["genre"]

    return poster or _NO_POSTER, resolved_genre


@movies_bp.route("/edit_movie", methods=["GET", "POST"])
@login_required
@limiter.limit("60 per hour")
def edit_movie():
    next_url = _safe_next_url(request.values.get("next"), fallback="/home")

    if request.method == "GET":
        movie_id = request.args.get("movie_id", type=int)
        if movie_id is not None and movie_id > 0:
            entry = get_movie_by_id(movie_id, current_user.id)
            if not entry:
                abort(404)
            form = _build_edit_form_from_entry(entry)
        elif request.args.get("movie"):
            form = {
                "movie_id": request.args.get("movie_id", "").strip(),
                "movie": request.args.get("movie", "").strip(),
                "director": request.args.get("director", "").strip(),
                "year": request.args.get("year", "").strip(),
                "date": _iso_date_prefix(request.args.get("date", "")),
                "rating": str(_normalize_rating_5(request.args.get("rating", 3))),
                "genre": request.args.get("genre", "").strip(),
                "tv": "1" if request.args.get("tv") == "1" else "0",
                "cinema": "1" if request.args.get("cinema") == "1" else "0",
                "rewatch": "1" if request.args.get("rewatch") == "1" else "0",
                "poster": request.args.get("poster", "").strip(),
                "tmdb_id": "",
                "poster_url": "",
                "season_poster": "",
            }
        else:
            flash("Select a movie to edit.", category="error")
            return redirect(next_url)

        return render_template(
            "library/edit_movie.html",
            form=form,
            errors={},
            next_url=next_url,
            today_iso=date.today().isoformat(),
        )

    movie_id = request.form.get("movie_id", type=int)
    if movie_id is None or movie_id <= 0:
        abort(400, "A valid movie ID is required")

    existing = get_movie_by_id(movie_id, current_user.id)
    if not existing:
        abort(404)

    is_full_form = request.form.get("edit_form") == "1"
    title = request.form.get("movie", "").strip()
    director = request.form.get("director", "").strip()
    year_raw = request.form.get("year", "").strip()
    rating_raw = request.form.get("rating", "").strip()
    date_raw = request.form.get("date", "").strip()
    genre = request.form.get("genre", "").strip() if "genre" in request.form else (existing.get("genre") or "")
    tv_show = request.form.get("tv")
    if tv_show not in {"0", "1"}:
        tv_show = "1" if int(existing.get("tv_show") or 0) == 1 else "0"
    cinema_flag = (request.form.get("cinema") == "1") if is_full_form else bool(existing.get("cinema"))
    rewatch_flag = (request.form.get("rewatch") == "1") if is_full_form else bool(existing.get("rewatch"))
    tmdb_id = request.form.get("tmdb_id", type=int)
    poster_url = request.form.get("poster_url", "").strip()
    season_poster = request.form.get("season_poster", "").strip()
    refresh_tmdb = request.form.get("refresh_tmdb") == "1"

    submitted_form = {
        "movie_id": str(movie_id),
        "movie": title,
        "director": director,
        "year": year_raw,
        "date": date_raw or _iso_date_prefix(existing.get("v_date")),
        "rating": rating_raw or str(_normalize_rating_5(existing.get("rating"))),
        "genre": genre,
        "tv": tv_show,
        "cinema": "1" if cinema_flag else "0",
        "rewatch": "1" if rewatch_flag else "0",
        "poster": _tmdb_poster(season_poster) or _tmdb_poster(poster_url) or existing.get("poster") or "",
        "tmdb_id": str(tmdb_id or ""),
        "poster_url": poster_url,
        "season_poster": season_poster,
    }

    errors = {}
    if not title:
        errors["movie"] = "Enter a title."

    year_val = None
    try:
        year_val = int(year_raw)
        if len(year_raw) != 4 or year_val < 1880 or year_val > 2035:
            raise ValueError
    except ValueError:
        errors["year"] = "Enter a four-digit release year (1880–2035)."

    if rating_raw not in {"1", "2", "3", "4", "5"}:
        errors["rating"] = "Choose a rating from 1 to 5."

    v_date_val = None
    if date_raw:
        try:
            parsed_date = date.fromisoformat(date_raw).isoformat()
            if parsed_date != date_raw:
                raise ValueError
            v_date_val = parsed_date
        except ValueError:
            errors["date"] = "Enter a valid watch date."

    if errors:
        return render_template(
            "library/edit_movie.html",
            form=submitted_form,
            errors=errors,
            next_url=next_url,
            today_iso=date.today().isoformat(),
        ), 400

    poster, resolved_genre = _resolve_edit_metadata(
        existing, title, year_val, tv_show, genre, tmdb_id, poster_url, season_poster, refresh_tmdb,
    )

    try:
        updated = update_movie(
            movie_id,
            current_user.id,
            title,
            director,
            year_val,
            int(rating_raw),
            poster,
            tv_show,
            v_date=v_date_val,
            genre=resolved_genre if ("genre" in request.form or resolved_genre != existing.get("genre")) else None,
            cinema=cinema_flag if is_full_form else None,
            rewatch=rewatch_flag if is_full_form else None,
        )
    except Exception:
        current_app.logger.exception("Error updating movie")
        errors["save"] = "Could not save changes. Try again."
        return render_template(
            "library/edit_movie.html",
            form=submitted_form,
            errors=errors,
            next_url=next_url,
            today_iso=date.today().isoformat(),
        ), 500
    if not updated:
        abort(404)

    _clear_user_cache()
    flash(f"Updated {title}.", category="success")
    return redirect(next_url, code=303)

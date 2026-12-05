"""Movies blueprint — add, edit, and remove movie entries."""
import re
from datetime import date

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from database import insert_movies, remove_movie_by_id, update_movie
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


def _watch_metadata(form, tmdb_id, season_number):
    title = form["title"]
    director = clean_and_capitalize_name(form["director"]) if form["director"] else ""
    poster = _tmdb_poster(form["poster_url"]) if tmdb_id else None

    if form["tv"] == "1":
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
    form = {field: request.form.get(field, "").strip() for field in _ADD_WATCH_FIELDS}
    if request.method == "GET":
        return render_template("library/add_movie.html", form=form, errors={})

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
    if form["tv"] == "1" and (season_number is None or season_number < 0):
        errors["season"] = "Choose a season."

    if errors:
        return render_template("library/add_movie.html", form=form, errors=errors), 400

    try:
        title, director, genre, poster = _watch_metadata(form, tmdb_id, season_number)
        insert_movies(
            title, director, genre, year, watch_date, int(form["rating"]),
            form["rewatch"] == "1", form["tv"] == "1", poster, current_user.id, form["cinema"] == "1",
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

@movies_bp.route("/edit_movie", methods=["GET", "POST"])
@login_required
@limiter.limit("30 per hour")
def edit_movie():
    if request.method == "GET":
        return render_template("library/edit_movie.html")

    movie_id = request.form.get("movie_id", type=int)
    if movie_id is None or movie_id <= 0:
        abort(400, "A valid movie ID is required")

    title = request.form["movie"]
    director = request.form["director"]
    p_year = request.form["year"]
    rating = request.form["rating"]
    tv_show = request.form["tv"]

    if tv_show == "1":
        details = tmdb_service.get_tv_details(title, p_year, 1)
    else:
        details = tmdb_service.get_movie_details(title, p_year)

    poster = (details or {}).get("poster") or _NO_POSTER

    try:
        updated = update_movie(movie_id, current_user.id, title, director, p_year, rating, poster, tv_show)
    except Exception:
        current_app.logger.exception("Error updating movie")
        flash("Could not update movie", "error")
        return redirect("/home")
    if not updated:
        abort(404)

    _clear_user_cache()
    flash("Movie updated", category="success")
    return redirect("/home")

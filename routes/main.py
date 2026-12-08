"""Main blueprint — home, list, and API endpoints."""
import datetime
import math
import os

import requests as http_requests
from flask import (
    Blueprint,
    current_app,
    flash,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
)
from flask_login import current_user, login_required

from database import (
    get_movies_paginated,
    get_or_create_personal_watchlist,
    get_recent_movies,
    get_user_id,
    get_watchlist_items,
    get_yearly_cinema_count,
    get_yearly_movie_count,
)
from extensions import cache, limiter
from services import tmdb_service
from services.cinema_trivia import get_daily_trivia
from services.library_seasons import build_season_stacks, get_season_air_years
from utils import (
    get_watched_title_year_lookup,
    make_user_cache_key,
)

main_bp = Blueprint("main", __name__)

# ---------------------------------------------------------------------------
# Landing & home
# ---------------------------------------------------------------------------

@main_bp.route("/")
def animation():
    return render_template("animation.html", session=session)


def _home_movie_rating(value):
    try:
        numeric = float(value)
        if math.isfinite(numeric):
            return max(1, min(5, math.ceil(numeric / 2) if numeric > 5 else numeric))
    except (TypeError, ValueError):
        pass
    return 3


@main_bp.route("/home")
def hello():
    daily_trivia = get_daily_trivia()
    now = datetime.datetime.now()
    movies, watchlist_items, radar_movies = [], [], []
    yearly_count, yearly_cinema_count = 0, 0

    if current_user.is_authenticated:
        user_id = current_user.id
        try:
            movies = get_recent_movies(user_id, today=now.date())
        except Exception:
            current_app.logger.exception("Failed to load the recent movie log")
            flash("Something went wrong, please refresh the page", category="error")
        try:
            watchlist = get_or_create_personal_watchlist(user_id)
            if watchlist:
                watchlist_items = get_watchlist_items(watchlist["id"]) or []
        except Exception:
            current_app.logger.exception("Failed to load Home watchlist picks")
        yearly_count = get_yearly_movie_count(user_id, now.year) or 0
        yearly_cinema_count = get_yearly_cinema_count(user_id, now.year) or 0
        radar_movies = _get_now_playing()

    weekday = now.weekday()
    if weekday in (2, 3) and radar_movies:
        default_mode = "radar"
    elif watchlist_items or not current_user.is_authenticated:
        default_mode = "watchlist"
    elif radar_movies:
        default_mode = "radar"
    else:
        default_mode = "goal"

    average = (
        round(sum(_home_movie_rating(movie["rating"]) for movie in movies) / len(movies), 1)
        if movies
        else 0
    )
    current_week = now.isocalendar().week
    return render_template(
        "home.html",
        session=session,
        movies=movies,
        total=len(movies),
        avg_rating=average,
        cinema=sum(m["cinema"] == 1 for m in movies),
        hero_data={
            "default_mode": default_mode,
            "watchlist_items": watchlist_items,
            "radar_movies": radar_movies,
            "yearly_count": yearly_count,
            "yearly_pct": min(100, yearly_count * 100 // 52),
            "current_week": current_week,
            "pace_diff": yearly_count - current_week,
            "yearly_cinema_count": yearly_cinema_count,
            "cinema_pct": min(100, yearly_cinema_count * 100 // 12),
        },
        daily_trivia=daily_trivia,
    )


# ---------------------------------------------------------------------------
# Movie list views
# ---------------------------------------------------------------------------

def _serialize_library_movie(movie):
    watched_on = movie["v_date"]
    return dict(movie, v_date=watched_on.isoformat() if hasattr(watched_on, "isoformat") else watched_on)


def _library_season_stacks(user_id, movies, total_count, **filters):
    if filters.get("media_type") == "movie":
        return []
    if total_count <= len(movies):
        return build_season_stacks(movies)

    # A season on a later page still belongs on the stack when its first card appears.
    tv_filters = {**filters, "media_type": "tv", "order_column": "lista_id", "desc": True}
    tv_movies = []
    page = 1
    while True:
        batch, tv_count = get_movies_paginated(user_id, page=page, limit=500, **tv_filters)
        tv_movies.extend(batch)
        if not batch or len(tv_movies) >= tv_count:
            return build_season_stacks(tv_movies)
        page += 1


def _serialize_season_stacks(stacks):
    return [
        dict(stack, movies=[_serialize_library_movie(movie) for movie in stack["movies"]])
        for stack in stacks
    ]


def _render_library(user_id, friend_username=None):
    try:
        movies, total_count = get_movies_paginated(user_id, page=1, limit=50)
        season_stacks = _library_season_stacks(user_id, movies, total_count)
    except Exception:
        current_app.logger.exception("Failed to load library for user %s", user_id)
        movies = []
        total_count = 0
        season_stacks = []
        flash("Something went wrong, please refresh the page", category="error")
    return render_template(
        "library/index.html",
        movies=movies,
        total_count=total_count,
        friend_username=friend_username,
        season_stacks=_serialize_season_stacks(season_stacks),
    )


@main_bp.route("/lista")
@login_required
def lista():
    return _render_library(current_user.id)


@main_bp.route("/list/<username>")
def lista_user(username):
    user = get_user_id(username)
    if not user:
        current_app.logger.warning("Friend list requested for unknown user: %s", username)
        flash("User not found", category="error")
        return redirect("/friends" if current_user.is_authenticated else "/")

    return _render_library(user[0]["id"], friend_username=username)


# ---------------------------------------------------------------------------
# JSON / API endpoints
# ---------------------------------------------------------------------------

@main_bp.route("/api/movies")
@login_required
def api_movies():
    page = request.args.get("page", 1, type=int)
    limit = request.args.get("limit", 50, type=int)
    username = request.args.get("username")
    user_id = current_user.id

    if username:
        user_data = get_user_id(username)
        if user_data:
            user_id = user_data[0]["id"]
        else:
            return jsonify({"movies": [], "has_next": False, "total_count": 0}), 404

    search = request.args.get("search")
    year = request.args.get("year", type=int)
    rating = request.args.get("rating", type=int)
    media_type = request.args.get("media_type")
    cinema = request.args.get("cinema", type=int)
    rewatch = request.args.get("rewatch", type=int)
    sort_by = request.args.get("sort_by", "v_date")
    order = request.args.get("order", "desc")
    desc = (order.lower() != "asc")

    valid_sorts = {"v_date", "rating", "p_year", "movie"}
    if sort_by not in valid_sorts:
        sort_by = "v_date"

    filters = dict(
        order_column=sort_by,
        desc=desc,
        search=search,
        rating=rating,
        media_type=media_type,
        cinema=cinema,
        rewatch=rewatch,
        year=year,
    )
    movies, total_count = get_movies_paginated(user_id, page=page, limit=limit, **filters)

    results = {
        "movies": [_serialize_library_movie(movie) for movie in movies],
        "has_next": (page * limit) < total_count,
        "total_count": total_count,
    }
    if page == 1 and request.args.get("season_stacks") == "1":
        results["season_stacks"] = _serialize_season_stacks(
            _library_season_stacks(user_id, movies, total_count, **filters)
        )
    return jsonify(results)


@main_bp.get("/api/library/season_years")
@limiter.limit("3000 per hour")
def library_season_years():
    series_id = max(0, request.args.get("series_id", 0, type=int))
    title = request.args.get("title", "").strip()
    year = request.args.get("year", type=int)
    if not series_id and not title:
        return jsonify({"seasons": []}), 400
    return jsonify({"seasons": get_season_air_years(series_id, title, year)})


@main_bp.route("/api/watched_lookup")
@login_required
@cache.cached(timeout=300, key_prefix=make_user_cache_key)
def api_watched_lookup():
    watched_set = get_watched_title_year_lookup(current_user.id)
    return jsonify([{"title": t, "year": y} for t, y in watched_set])


@main_bp.route("/api/movie_details")
@login_required
@limiter.limit("3000 per hour")
def api_movie_details():
    title = (request.args.get("title") or "").strip()
    year_raw = (request.args.get("year") or "").strip()
    manual_director = (request.args.get("director") or "").strip() or None

    if not title:
        return jsonify({"error": "title is required"}), 400

    try:
        year = int(year_raw) if year_raw else None
    except ValueError:
        year = None

    details = tmdb_service.get_movie_details(title, year, manual_director)
    return jsonify(details or {
        "poster": "https://via.placeholder.com/200x300?text=No+Poster",
        "genre": "Unknown",
        "director": manual_director or "Unknown",
        "title": title,
        "rating": None,
    })


def _get_now_playing():
    """Share the latest cinema listings between the Home hero and release feed."""
    cache_key = "home_now_playing"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    api_key = os.environ.get("TMDB_API_KEY")
    if not api_key:
        return []
    try:
        url = "https://api.themoviedb.org/3/movie/now_playing"
        response = http_requests.get(
            url, params={"api_key": api_key, "language": "en-US", "page": 1}, timeout=3.5
        )
        response.raise_for_status()
        movies = []
        for movie in (response.json().get("results") or [])[:8]:
            poster_path = movie.get("poster_path")
            if not poster_path:
                continue
            poster = f"https://image.tmdb.org/t/p/w185{poster_path}"
            backdrop = movie.get("backdrop_path")
            movies.append({
                "id": movie.get("id"),
                "title": movie.get("title", ""),
                "poster": poster,
                "rating": round(movie.get("vote_average") or 0, 1),
                "year": (movie.get("release_date") or "")[:4],
                "backdrop": f"https://image.tmdb.org/t/p/w780{backdrop}" if backdrop else poster,
                "overview": movie.get("overview") or "",
            })
        cache.set(cache_key, movies, timeout=3600)
        return movies
    except (http_requests.RequestException, ValueError):
        return []


@main_bp.route("/api/now-playing")
@login_required
def api_now_playing():
    """Return up to 8 movies currently playing in cinemas."""
    fields = ("id", "title", "poster", "rating", "year")
    movies = [{field: movie[field] for field in fields} for movie in _get_now_playing()]
    return jsonify({"movies": movies})


@main_bp.route("/api/upcoming")
@login_required
@cache.cached(timeout=3600)
def api_upcoming():
    """Return up to 8 movies upcoming in cinemas (TMDB upcoming)."""
    api_key = os.environ.get("TMDB_API_KEY")
    if not api_key:
        return jsonify({"movies": []})
    try:
        import datetime
        today = datetime.datetime.today()
        today_str = today.strftime("%Y-%m-%d")
        next_year_str = (today + datetime.timedelta(days=365)).strftime("%Y-%m-%d")
        
        url = (
            f"https://api.themoviedb.org/3/discover/movie"
            f"?api_key={api_key}&language=en-US&sort_by=popularity.desc"
            f"&primary_release_date.gte={today_str}&primary_release_date.lte={next_year_str}&page=1"
        )
        resp = http_requests.get(url, timeout=5)
        data = resp.json()
        movies = []
        for m in (data.get("results") or []):
            poster = m.get("poster_path")
            if poster:
                movies.append({
                    "id": m.get("id"),
                    "title": m.get("title", ""),
                    "poster": f"https://image.tmdb.org/t/p/w185{poster}",
                    "rating": round(m.get("vote_average", 0), 1),
                    "year": (m.get("release_date") or "")[:4],
                })
            if len(movies) >= 8:
                break
        return jsonify({"movies": movies})
    except Exception:
        return jsonify({"movies": []})


@main_bp.route("/tmdb_redirect")
def tmdb_redirect():
    title = request.args.get("title")
    is_tv_str = str(request.args.get("tv", "")).strip().lower()
    is_tv = is_tv_str in ["1", "true", "t", "yes"]
    
    if not title:
        return redirect("https://www.themoviedb.org/")
        
    search_title = title
    if is_tv:
        import re
        # Remove suffixes like " Season 1", " (Season 2)", " - Season 3", " S4"
        search_title = re.sub(r'(?i)[\s\-\(]*(season\s*\d+|s\d+)[\)]*$', '', search_title).strip()
        
    try:
        results = tmdb_service.search_titles(search_title, is_tv)
        if results:
            match = results[0]
            media_type = match.get("type", "tv" if is_tv else "movie")
            tmdb_id = match.get("id")
            if tmdb_id:
                return redirect(f"https://www.themoviedb.org/{media_type}/{tmdb_id}")
    except Exception:
        pass
        
    import urllib.parse
    safe_title = urllib.parse.quote(search_title)
    return redirect(f"https://www.themoviedb.org/search?query={safe_title}")


@main_bp.route("/api/media_details")
def api_media_details():
    title = request.args.get("title")
    year = request.args.get("year")
    tmdb_id = request.args.get("tmdb_id")
    is_tv_str = str(request.args.get("tv") or request.args.get("is_tv") or "").strip().lower()
    is_tv = is_tv_str in ["1", "true", "t", "yes"]
    country = request.args.get("country", "IT").strip().upper()
    
    if not title and not tmdb_id:
        return jsonify({"success": False, "error": "Missing title or tmdb_id parameter"}), 400
        
    try:
        details = tmdb_service.get_full_media_details(
            tmdb_id=tmdb_id,
            title=title,
            year=year,
            is_tv=is_tv,
            country=country
        )
        
        # Keep per-request library status out of the cached TMDB details.
        details = details.copy()
        if details.get("success") and current_user.is_authenticated:
            try:
                watched_set = get_watched_title_year_lookup(current_user.id)
                m_title = (details.get("title") or title or "").strip().lower()
                m_year = str(details.get("year") or year or "").strip()
                
                is_watched = any(
                    wt.strip().lower() == m_title and (not m_year or not wy or str(wy) == m_year)
                    for wt, wy in watched_set
                )
                details["user_status"] = {
                    "is_watched": is_watched,
                    "is_authenticated": True
                }
            except Exception:
                details["user_status"] = {"is_watched": False, "is_authenticated": True}
        else:
            details["user_status"] = {"is_watched": False, "is_authenticated": bool(current_user.is_authenticated)}
            
        return jsonify(details)
    except Exception as e:
        current_app.logger.exception("Error in /api/media_details")
        return jsonify({"success": False, "error": str(e)}), 500


# ---------------------------------------------------------------------------
# PWA Endpoints
# ---------------------------------------------------------------------------

@main_bp.route("/manifest.json")
def manifest():
    """Serve the Web App Manifest."""
    response = make_response(
        send_from_directory(
            os.path.join(current_app.root_path, "static"),
            "manifest.json",
            mimetype="application/manifest+json",
        )
    )
    response.headers["Cache-Control"] = "public, max-age=3600"
    return response


@main_bp.route("/sw.js")
def service_worker():
    """Serve the Service Worker with root scope permissions."""
    response = make_response(
        send_from_directory(
            os.path.join(current_app.root_path, "static", "js"),
            "sw.js",
            mimetype="application/javascript",
        )
    )
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


@main_bp.route("/offline")
def offline():
    """Render the offline fallback view."""
    return render_template("offline.html")




"""Social blueprint — friends, follow/unfollow, compare, and AI discovery."""
import json
import os

from flask import (
    Blueprint, Response, flash, jsonify, redirect,
    render_template, request, session, stream_with_context,
)
from flask_login import current_user, login_required

from services.discover_service import (
    DISCOVER_AVAILABLE_GENRES,
    DISCOVER_HISTORY_PROFILE_LABELS,
    DISCOVER_MODE_LABELS,
    DISCOVER_MODE_PROMPTS,
    build_discover_config,
    build_openrouter_settings,
    get_ai_movie_recommendation,
)
from database import (
    get_friend_activity,
    get_friends,
    get_enriched_friends,
    get_movies,
    get_taste_match,
    get_user_name,
    insert_friends,
    remove_friend,
    search_users_by_query,
)
from flask_limiter.util import get_remote_address
from extensions import cache, limiter
from utils import get_user_watch_history_summary, get_watched_title_year_lookup

social_bp = Blueprint("social", __name__)


# ---------------------------------------------------------------------------
# Friends
# ---------------------------------------------------------------------------

@social_bp.route("/friends", methods=["GET", "POST"])
@login_required
def search_friends():
    friends = get_enriched_friends(current_user.id)

    if request.method == "POST":
        name = request.form["name"]
        users = get_user_name(name)
        if not users:
            flash("No user found", category="error")
        else:
            return render_template("social/friends.html", users=users, friends=friends, session=session)

    recent_activity = get_friend_activity(current_user.id, limit=30)
    return render_template("social/friends.html", friends=friends, activity=recent_activity, session=session)


@social_bp.route("/follow", methods=["GET", "POST"])
@login_required
def follow():
    if request.method == "POST":
        friend_id = request.form["user_id"]
        friend_username = request.form["username"]
        insert_friends(friend_id, friend_username, current_user.id)
        flash(f"You are now following {friend_username}", "success")
    return redirect("/friends")


@social_bp.route("/unfollow", methods=["POST"])
@login_required
def unfollow():
    friend_id = request.form.get("user_id")
    friend_username = request.form.get("username")
    if friend_id:
        try:
            friend_id = int(friend_id)
        except ValueError:
            pass
        remove_friend(current_user.id, friend_id)
        flash(f"You unfollowed {friend_username}", "success")
    return redirect("/friends")


@social_bp.route("/api/users/search", methods=["GET"])
@login_required
def search_users_ajax():
    q = request.args.get("q", "").strip()
    if len(q) < 1:
        return jsonify([])
    
    matching_users = search_users_by_query(q, limit=8)
    current_friends = get_friends(current_user.id)
    following_ids = {f["user_id"] for f in current_friends}
    
    results = []
    for u in matching_users:
        if u["id"] == current_user.id:
            continue
        u_movies = get_movies(u["id"])
        results.append({
            "id": u["id"],
            "username": u["username"],
            "film_count": len(u_movies),
            "cinephile_level": max(1, len(u_movies) // 20),
            "is_following": u["id"] in following_ids
        })
    return jsonify(results)


@social_bp.route("/api/follow_ajax", methods=["POST"])
@login_required
def follow_ajax():
    data = request.get_json() or {}
    friend_id = data.get("user_id")
    friend_username = data.get("username")
    if not friend_id or not friend_username:
        return jsonify({"error": "Missing user_id or username"}), 400
    insert_friends(friend_id, friend_username, current_user.id)
    return jsonify({"success": True, "username": friend_username, "user_id": friend_id})


@social_bp.route("/api/unfollow_ajax", methods=["POST"])
@login_required
def unfollow_ajax():
    data = request.get_json() or {}
    friend_id = data.get("user_id")
    friend_username = data.get("username")
    if not friend_id:
        return jsonify({"error": "Missing user_id"}), 400
    try:
        friend_id = int(friend_id)
    except ValueError:
        pass
    remove_friend(current_user.id, friend_id)
    return jsonify({"success": True, "username": friend_username, "user_id": friend_id})


@social_bp.route("/compare/<username>")
@login_required
def compare_taste(username):
    friend_data = get_user_name(username)
    if not friend_data:
        flash("User not found.", "error")
        return redirect("/friends")
    match_data = get_taste_match(current_user.id, friend_data[0]["id"])
    return render_template(
        "social/compare.html",
        friend_username=username,
        friend_user=friend_data[0],
        current_user=current_user,
        match_data=match_data,
        session=session
    )


def _get_limiter_user_key():
    if current_user and current_user.is_authenticated:
        return f"user:{current_user.id}"
    return get_remote_address()


# ---------------------------------------------------------------------------
# AI Discovery
# ---------------------------------------------------------------------------

@social_bp.route("/discover", methods=["GET", "POST"])
@login_required
@limiter.limit("5 per hour", key_func=_get_limiter_user_key, methods=["POST"])
def discover():
    if request.method == "GET":
        return render_template("discover_feed.html", session=session)

    ai_response = None
    user_request = ""
    recommendation_mode = "similar"
    history_profile = "balanced"
    selected_genres = []

    if request.method == "POST":
        user_request = request.form.get("user_request", "").strip()
        recommendation_mode = request.form.get("recommendation_mode", "similar").strip().lower()
        if recommendation_mode not in DISCOVER_MODE_PROMPTS:
            recommendation_mode = "similar"

        history_profile = request.form.get("history_profile", "balanced").strip().lower()
        if history_profile not in DISCOVER_HISTORY_PROFILE_LABELS:
            history_profile = "balanced"

        selected_genres = []
        for genre in request.form.getlist("preferred_genres"):
            cleaned = genre.strip()
            if cleaned in DISCOVER_AVAILABLE_GENRES and cleaned not in selected_genres:
                selected_genres.append(cleaned)

        if user_request:
            user_history = get_user_watch_history_summary(
                current_user.id,
                history_profile=history_profile,
                history_profile_labels=DISCOVER_HISTORY_PROFILE_LABELS,
            )
            watched_lookup = get_watched_title_year_lookup(current_user.id)
            ai_response = get_ai_movie_recommendation(
                user_request, user_history,
                recommendation_mode=recommendation_mode,
                preferred_genres=selected_genres,
                watched_lookup=watched_lookup,
                history_profile=history_profile,
                user_id=current_user.id,
            )
        else:
            flash("Please enter a request for movie recommendations", "error")

    return render_template(
        "discover.html",
        ai_response=ai_response,
        user_request=user_request,
        recommendation_mode=recommendation_mode,
        history_profile=history_profile,
        selected_genres=selected_genres,
        discover_mode_labels=DISCOVER_MODE_LABELS,
        discover_history_profile_labels=DISCOVER_HISTORY_PROFILE_LABELS,
        discover_available_genres=DISCOVER_AVAILABLE_GENRES,
        session=session,
    )


def _ranked_discover_items(snapshot, history, watch_items, media="all", genre=""):
    from services.discovery_service import fingerprint, rank_items
    from services.weight_space_ranker import model_version

    strategy = os.environ.get("DISCOVERY_RANKING_STRATEGY", "weight_space").lower()
    if strategy not in ("semantic", "hybrid", "graph", "weight_space"):
        strategy = "weight_space"
    ranking_version = model_version() if strategy == "weight_space" else strategy
    ranking_key = fingerprint(
        history, watch_items, [snapshot["version"], media, genre, strategy, ranking_version]
    )
    key = f"discover:v3:{current_user.id}:{ranking_key}"
    result = cache.get(key)
    if result is None:
        if strategy == "graph":
            from services.recommendation_graph import rank_graph

            result = rank_graph(snapshot, history, watch_items, media, genre)
        else:
            result = rank_items(snapshot, history, watch_items, media, genre, strategy=strategy)
        cache.set(key, result, timeout=600)
    return result, ranking_key


def _preview_discover_items(history, show_disliked=False):
    from pathlib import Path

    from services import discovery_feedback as feedback
    from services.discovery_service import rank_items

    if not feedback.enabled() or not feedback.assignments(current_user.id):
        return None
    path = Path(feedback.ROOT) / "instance/recommendation_preview_catalog.json"
    if not path.exists():
        return None
    items = json.loads(path.read_text(encoding="utf-8"))
    unwatched = rank_items({"items": items, "dimensions": 0}, history)
    return feedback.preview(current_user.id, unwatched, show_disliked)


def _discover_snapshot():
    from services.discovery_service import load_snapshot

    snapshot = load_snapshot()
    if snapshot is None:
        from services.corpus_service import CORE_CINEPHILE_MASTERWORKS

        snapshot = {
            "version": "curated-fallback",
            "dimensions": 0,
            "items": CORE_CINEPHILE_MASTERWORKS,
        }
    return snapshot


@social_bp.route("/api/discover/map")
@login_required
def discover_map():
    from database import get_or_create_personal_watchlist, get_watchlist_items
    from services.discovery_map import build_map
    from services.discovery_service import fingerprint

    snapshot = _discover_snapshot()
    history = get_movies(current_user.id) or []
    watchlist = get_or_create_personal_watchlist(current_user.id)
    watch_items = get_watchlist_items(watchlist["id"]) if watchlist else []
    candidates = _preview_discover_items(history, request.args.get("show_disliked") == "1")
    preview = candidates is not None
    if preview:
        ranking_key = fingerprint(history, watch_items, [snapshot["version"], candidates])
    else:
        candidates, ranking_key = _ranked_discover_items(snapshot, history, watch_items)
    key = f"discover-map:v10:{current_user.id}:{preview}:{ranking_key}"
    result = cache.get(key)
    if result is None:
        result = build_map(snapshot, history, candidates, watch_items)
        result["preview"] = preview
        cache.set(key, result, timeout=600)
    return jsonify(result)


@social_bp.route("/api/discover/geodesic")
@login_required
@limiter.limit("120 per hour", key_func=_get_limiter_user_key)
def discover_geodesic():
    from database import get_or_create_personal_watchlist, get_watchlist_items
    from services.latent_observatory import compute_geodesic

    source_id = (request.args.get("from") or "").strip()
    target_id = (request.args.get("to") or "").strip()
    if not source_id or not target_id:
        return jsonify(error="Both 'from' and 'to' film IDs are required"), 400
    try:
        steps = int(request.args.get("steps", 7))
    except ValueError:
        return jsonify(error="Invalid steps parameter"), 400

    snapshot = _discover_snapshot()
    history = get_movies(current_user.id) or []
    watchlist = get_or_create_personal_watchlist(current_user.id)
    watch_items = get_watchlist_items(watchlist["id"]) if watchlist else []
    result = compute_geodesic(snapshot, history, watch_items, source_id, target_id, steps=steps)
    if "error" in result:
        return jsonify(result), 400
    return jsonify(result)


@social_bp.route("/api/discover/semaxis", methods=["POST"])
@login_required
@limiter.limit("120 per hour", key_func=_get_limiter_user_key)
def discover_semaxis():
    from services.latent_observatory import project_semaxis

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Invalid JSON payload"), 400
    poles = [str(body.get(k) or "").strip() for k in ("x_neg", "x_pos", "y_neg", "y_pos")]
    if not all(poles):
        return jsonify(error="Four pole film IDs (x_neg, x_pos, y_neg, y_pos) are required"), 400
    node_ids = body.get("node_ids")
    if node_ids is not None and not isinstance(node_ids, list):
        return jsonify(error="node_ids must be a list"), 400

    snapshot = _discover_snapshot()
    result = project_semaxis(snapshot, node_ids, *poles)
    if "error" in result:
        return jsonify(result), 400
    return jsonify(result)


@social_bp.route("/api/discover/counterfactual", methods=["POST"])
@login_required
@limiter.limit("120 per hour", key_func=_get_limiter_user_key)
def discover_counterfactual():
    from services.latent_observatory import evaluate_counterfactual

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Invalid JSON payload"), 400
    focus_id = str(body.get("focus_id") or "").strip()
    if not focus_id:
        return jsonify(error="focus_id is required"), 400
    muted_anchors = body.get("muted_anchors") or []
    muted_features = body.get("muted_features") or []
    if not isinstance(muted_anchors, list) or not isinstance(muted_features, list):
        return jsonify(error="muted_anchors and muted_features must be lists"), 400

    snapshot = _discover_snapshot()
    history = get_movies(current_user.id) or []
    result = evaluate_counterfactual(
        snapshot, history, focus_id, muted_anchors=muted_anchors, muted_features=muted_features
    )
    if "error" in result:
        return jsonify(result), 400
    return jsonify(result)


@social_bp.route("/api/discover/quick_rate", methods=["POST"])
@login_required
@limiter.limit("120 per hour", key_func=_get_limiter_user_key)
def discover_quick_rate():
    from datetime import date

    from database import insert_movies, update_movie
    from services.discovery_service import identity, match_catalog
    from services.snapshot_index import get_snapshot_index

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Invalid JSON payload"), 400

    raw_rating = body.get("rating")
    if isinstance(raw_rating, bool) or not isinstance(raw_rating, int) or raw_rating not in (1, 2, 3, 4, 5):
        return jsonify(error="Rating must be an integer between 1 and 5"), 400

    snapshot = _discover_snapshot()
    index = get_snapshot_index(snapshot)
    node_id = str(body.get("id") or "").strip()
    catalog_item = index.by_id.get(node_id) if node_id else None

    if catalog_item is not None:
        title = str(catalog_item.get("title") or catalog_item.get("movie") or "").strip()
        director = str(catalog_item.get("director") or "Unknown").strip() or "Unknown"
        genre = str(catalog_item.get("genres") or catalog_item.get("genre") or "").strip()
        raw_year = catalog_item.get("year") or catalog_item.get("p_year")
        is_tv = identity(catalog_item).startswith("tv:")
        poster = str(catalog_item.get("poster") or "").strip()
        if not poster and str(catalog_item.get("poster_path") or "").startswith("/"):
            poster = f"https://image.tmdb.org/t/p/w500{catalog_item['poster_path']}"
        if not poster:
            poster = str(body.get("poster") or "").strip()
        resolved_id = identity(catalog_item)
    else:
        title = str(body.get("title") or "").strip()
        if not title:
            return jsonify(error="Title or valid catalog id is required"), 400
        director = str(body.get("director") or "Unknown").strip() or "Unknown"
        genre = str(body.get("genres") or body.get("genre") or "").strip()
        raw_year = body.get("year")
        is_tv = bool(body.get("is_tv"))
        poster = str(body.get("poster") or "").strip()
        resolved_id = node_id or identity({"title": title, "year": raw_year, "is_tv": is_tv})

    try:
        year_int = int(str(raw_year).strip()[:4]) if raw_year not in (None, "") else None
    except ValueError:
        year_int = None

    history = get_movies(current_user.id) or []
    existing_row = None
    for row in history:
        match = match_catalog(row, index.by_id, index.aliases)
        row_id = identity(match) if match else identity(row)
        if row_id == resolved_id:
            existing_row = row

    try:
        if existing_row is not None and existing_row.get("id") is not None:
            update_movie(
                existing_row["id"],
                current_user.id,
                existing_row.get("movie") or title,
                existing_row.get("director") or director,
                existing_row.get("p_year") or year_int,
                raw_rating,
                existing_row.get("poster") or poster or None,
                existing_row.get("tv_show") if existing_row.get("tv_show") is not None else is_tv,
            )
            action = "updated"
        else:
            insert_movies(
                title,
                director,
                genre,
                year_int,
                date.today().isoformat(),
                raw_rating,
                False,
                is_tv,
                poster or None,
                current_user.id,
                False,
            )
            action = "created"
    except Exception:
        return jsonify(error="Could not save rating right now"), 500

    cache.clear()
    return jsonify(
        success=True,
        action=action,
        id=resolved_id,
        title=title,
        rating=raw_rating,
    )


@social_bp.route("/api/discover/recommendations")
@login_required
def discover_recommendations():
    from database import get_or_create_personal_watchlist, get_watchlist_items

    media = request.args.get("media_type", "all")
    if media not in ("all", "movie", "tv"):
        return jsonify(error="Invalid media type"), 400
    try:
        limit = min(50, max(1, int(request.args.get("limit", 20))))
        offset = max(0, int(request.args.get("offset", 0)))
    except ValueError:
        return jsonify(error="Invalid pagination"), 400
    snapshot = _discover_snapshot()
    history = get_movies(current_user.id) or []
    watchlist = get_or_create_personal_watchlist(current_user.id)
    watch_items = get_watchlist_items(watchlist["id"]) if watchlist else []
    genre = request.args.get("genre", "").strip()
    result, _ = _ranked_discover_items(snapshot, history, watch_items, media, genre)
    return jsonify(
        items=result[offset : offset + limit],
        offset=offset,
        total=len(result),
        snapshot_version=snapshot["version"],
        has_more=offset + limit < len(result),
    )


@social_bp.route("/api/discover/local-preview", methods=["GET", "POST"])
@login_required
def local_discover_preview():
    from services import discovery_feedback as feedback

    if not feedback.enabled() or not feedback.assignments(current_user.id):
        return jsonify(error="Local preview unavailable"), 404
    if request.method == "POST":
        data = request.get_json(silent=True)
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("key"), str)
            or not feedback.save(current_user.id, data["key"], data.get("answer"))
        ):
            return jsonify(error="Invalid feedback"), 400
        return jsonify(success=True)
    result = _preview_discover_items(
        get_movies(current_user.id) or [], request.args.get("show_disliked") == "1"
    )
    if result is None:
        return jsonify(error="Local preview unavailable"), 404
    return jsonify(items=result)


@social_bp.route("/api/recommend_stream", methods=["POST"])
@login_required
@limiter.limit("5 per hour", key_func=_get_limiter_user_key)
def recommend_stream():
    from services.recommendation_service import get_ai_movie_recommendation_stream
    from database import get_movies

    data = request.get_json() or {}
    user_request = (data.get("user_request") or "").strip()
    recommendation_mode = (data.get("recommendation_mode") or "similar").strip().lower()
    history_profile = (data.get("history_profile") or "balanced").strip().lower()
    selected_genres = data.get("preferred_genres") or []

    media_type = (data.get("media_type") or "both").strip().lower()
    tone = data.get("tone") or 3
    pace = data.get("pace") or 3
    distance = data.get("distance") or 3
    mood_preset = (data.get("mood_preset") or "").strip()

    if not user_request:
        user_request = mood_preset or "Surprise me with top recommendations matching my vibe profile"

    active_titles = data.get("active_titles") or []

    user_history = get_user_watch_history_summary(
        current_user.id,
        history_profile=history_profile,
        history_profile_labels=DISCOVER_HISTORY_PROFILE_LABELS,
    )
    watched_lookup = get_watched_title_year_lookup(current_user.id)
    raw_movies = get_movies(current_user.id)
    settings = build_openrouter_settings()
    discover_config = build_discover_config()
    api_key = os.environ.get("OPENROUTER_API_KEY")

    def _generate():
        from flask import current_app
        try:
            for chunk in get_ai_movie_recommendation_stream(
                user_request, user_history,
                recommendation_mode=recommendation_mode,
                preferred_genres=selected_genres,
                watched_lookup=watched_lookup,
                history_profile=history_profile,
                media_type=media_type,
                tone=tone,
                pace=pace,
                distance=distance,
                mood_preset=mood_preset,
                active_titles=active_titles,
                raw_movies=raw_movies,
                api_key=api_key,
                app_base_url=os.environ.get("APP_BASE_URL", "http://localhost:5000"),
                settings=settings,
                discover_config=discover_config,
                logger=current_app.logger,
            ):
                if chunk.startswith("Error:"):
                    yield f"data: {json.dumps({'error': chunk})}\n\n"
                    return
                yield f"data: {json.dumps({'token': chunk})}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'error': str(exc)})}\n\n"

    return Response(stream_with_context(_generate()), mimetype="text/event-stream")


@social_bp.route("/api/recommend_swap", methods=["POST"])
@login_required
@limiter.limit("15 per minute")
def recommend_swap():
    from services.recommendation_service import get_single_card_replacement_stream
    from database import get_movies

    data = request.get_json() or {}
    user_request = (data.get("user_request") or "").strip()
    if not user_request:
        user_request = "Top recommendations matching my vibe profile"

    active_titles = data.get("active_titles") or []
    rejected_title = (data.get("rejected_title") or "").strip()
    media_type = (data.get("media_type") or "both").strip().lower()
    tone = data.get("tone") or 3
    pace = data.get("pace") or 3
    distance = data.get("distance") or 3
    history_profile = (data.get("history_profile") or "balanced").strip().lower()


    user_history = get_user_watch_history_summary(
        current_user.id,
        history_profile=history_profile,
        history_profile_labels=DISCOVER_HISTORY_PROFILE_LABELS,
    )
    watched_lookup = get_watched_title_year_lookup(current_user.id)
    raw_movies = get_movies(current_user.id)
    settings = build_openrouter_settings()
    discover_config = build_discover_config()
    api_key = os.environ.get("OPENROUTER_API_KEY")

    def _generate():
        from flask import current_app
        try:
            for chunk in get_single_card_replacement_stream(
                user_request,
                user_history,
                active_titles=active_titles,
                rejected_title=rejected_title,
                media_type=media_type,
                tone=tone,
                pace=pace,
                distance=distance,
                watched_lookup=watched_lookup,
                raw_movies=raw_movies,
                api_key=api_key,
                app_base_url=os.environ.get("APP_BASE_URL", "http://localhost:5000"),
                settings=settings,
                discover_config=discover_config,
                logger=current_app.logger,
            ):
                if chunk.startswith("Error:"):
                    yield f"data: {json.dumps({'error': chunk})}\n\n"
                    return
                yield f"data: {json.dumps({'token': chunk})}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'error': str(exc)})}\n\n"

    return Response(stream_with_context(_generate()), mimetype="text/event-stream")


@social_bp.route("/api/watchlist/add_ajax", methods=["POST"])
@login_required
def watchlist_add_ajax():
    from database import (
        add_to_watchlist,
        get_or_create_personal_watchlist,
        get_or_create_shared_watchlist,
        get_user_by_id,
    )
    from services import tmdb_service
    from utils import clean_and_format, clean_and_capitalize_name

    data = request.get_json() or {}
    title = clean_and_format(data.get("title") or "")
    manual_director = (data.get("director") or "").strip()
    year = data.get("year") or ""
    tv_show = "1" if (data.get("media_type") or "") == "tv" else "0"
    provided_poster = (data.get("poster") or "").strip()
    raw_friend_id = data.get("friend_id")

    if not title:
        return jsonify({"error": "Title required"}), 400

    if manual_director:
        manual_director = clean_and_capitalize_name(manual_director)

    friend_id = None
    if raw_friend_id not in (None, ""):
        try:
            friend_id = int(raw_friend_id)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid friend_id"}), 400
        if not get_user_by_id(friend_id):
            return jsonify({"error": "Friend not found"}), 404

    try:
        if provided_poster and "placeholder" not in provided_poster and "placehold.co" not in provided_poster:
            poster = provided_poster
            director = manual_director or "Unknown"
        else:
            if tv_show == "1":
                details = tmdb_service.get_tv_details(title, year, 1, manual_director)
            else:
                details = tmdb_service.get_movie_details(title, year, manual_director)

            if details:
                poster = details.get("poster") or provided_poster or "https://via.placeholder.com/200x300?text=No+Poster"
                director = details.get("director") or manual_director or "Unknown"
                title = details.get("title") or title
            else:
                poster = provided_poster or "https://via.placeholder.com/200x300?text=No+Poster"
                director = manual_director or "Unknown"

        if friend_id is not None:
            wl = get_or_create_shared_watchlist(current_user.id, friend_id)
        else:
            wl = get_or_create_personal_watchlist(current_user.id)
        if wl:
            add_to_watchlist(wl['id'], current_user.id, title, director, year, poster)
            return jsonify({"success": True, "title": title, "shared": friend_id is not None})
        return jsonify({"error": "Failed to access watchlist"}), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500


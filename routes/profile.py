"""Profile blueprint — user profile and raw data endpoints."""
from flask import Blueprint, abort, current_app, flash, jsonify, render_template
from flask_login import current_user, login_required

from database import get_movies, get_taste_match, get_user_by_id, get_user_id, get_user_name
from utils import build_profile_stats, get_default_profile_stats

profile_bp = Blueprint("profile", __name__)


# ---------------------------------------------------------------------------
# Raw data (JSON)
# ---------------------------------------------------------------------------

@profile_bp.route("/users/<name>")
def show_user_profile(name):
    return jsonify(get_user_name(name))


@profile_bp.route("/data")
@login_required
def list_about():
    return jsonify(get_movies(current_user.id))


@profile_bp.route("/data/<username>")
@login_required
def list_about_friend(username):
    users = get_user_id(username)
    if not users:
        return jsonify([])
    return jsonify(get_movies(users[0]["id"]))


# ---------------------------------------------------------------------------
# Profile pages
# ---------------------------------------------------------------------------

def _render_profile(user_id, username, is_friend_profile=False):
    try:
        profile_stats = build_profile_stats(user_id)
    except Exception:
        current_app.logger.exception("Failed to load profile for user %s", user_id)
        flash("Something went wrong, please refresh the page", category="error")
        profile_stats = get_default_profile_stats()

    taste_sync = None
    if is_friend_profile and current_user.is_authenticated and str(current_user.id) != str(user_id):
        try:
            match = get_taste_match(current_user.id, user_id)
            if match:
                taste_sync = {
                    "match_percent": match.get("match_percent", 0),
                    "shared_count": match.get("shared_count", 0),
                }
        except Exception:
            current_app.logger.warning("Unable to compute inline taste sync for friend %s", user_id)

    return render_template(
        "social/profile.html",
        profile_username=username,
        is_friend_profile=is_friend_profile,
        taste_sync=taste_sync,
        **profile_stats,
    )


@profile_bp.route("/profile")
@login_required
def profile():
    users = get_user_by_id(current_user.id)
    if not users:
        abort(404)

    return _render_profile(current_user.id, users[0]["username"])


@profile_bp.route("/profile/<username>")
@login_required
def profile_friend(username):
    users = get_user_id(username)
    if not users:
        abort(404)

    return _render_profile(users[0]["id"], username, is_friend_profile=True)


@profile_bp.route("/api/export_csv")
@login_required
def export_csv():
    """Export the user's full watched movie database as a CSV attachment."""
    import csv
    import io
    from flask import Response

    movies = get_movies(current_user.id)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Title", "Year", "Director", "Genre", "Rating", "Watched Date", "Cinema", "Rewatch", "TV Show"])

    for m in movies:
        writer.writerow([
            m.get("movie", ""),
            m.get("p_year", ""),
            m.get("director", ""),
            m.get("genre", ""),
            m.get("rating", ""),
            str(m.get("v_date", "")),
            1 if str(m.get("cinema") or "").strip() in ("1", "true", "True") or m.get("cinema") in (1, True) else 0,
            1 if str(m.get("rewatch") or "").strip() in ("1", "true", "True") or m.get("rewatch") in (1, True) else 0,
            1 if str(m.get("tv_show") or "").strip() in ("1", "true", "True") or m.get("tv_show") in (1, True) else 0,
        ])

    username = getattr(current_user, "username", "my")
    filename = f"{username}_kineto_library.csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


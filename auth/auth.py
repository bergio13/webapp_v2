"""Authentication blueprint — login, register, logout."""
from flask import Blueprint, flash, redirect, render_template, request, session
from flask_login import current_user, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from auth.models import User
from database import (
    insert_user,
    load_users_from_email,
    load_users_from_username,
)

auth = Blueprint("auth", __name__)


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------

@auth.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate an existing user."""
    if current_user.is_authenticated:
        return redirect("/home")

    if request.method == "POST":
        email = (request.form.get("email") or "").strip()
        password = request.form.get("password") or ""

        if not email or not password:
            return render_template(
                "auth/login.html",
                email=email,
                error="Email and password are required.",
            )

        try:
            users = load_users_from_email(email)
        except Exception:
            return render_template(
                "auth/login.html",
                email=email,
                error="Something went wrong, please try again.",
            )

        if users:
            user_data = users[0]
            if user_data["email"] == email and check_password_hash(user_data["password"], password):
                user_obj = User(id=user_data["id"], username=user_data["username"], email=user_data["email"])
                login_user(user_obj)
                session["loggedin"] = True
                session["id"] = user_data["id"]
                session["email"] = user_data["email"]
                flash("Logged in successfully!", category="success")
                return redirect("/home")
            return render_template(
                "auth/login.html",
                email=email,
                error="Incorrect email or password.",
            )
        return render_template(
            "auth/login.html",
            email=email,
            error="No account found for this email.",
        )

    return render_template("auth/login.html", email="")


# ---------------------------------------------------------------------------
# Register
# ---------------------------------------------------------------------------

@auth.route("/register", methods=["GET", "POST"])
def register():
    """Create a new user account."""
    if request.method == "POST":
        email = (request.form.get("email") or "").strip()
        name = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        if not email or len(email) < 4:
            return render_template(
                "auth/register.html",
                email=email,
                username=name,
                error="Please provide a valid email address (at least 4 characters).",
            )

        if not name or len(name) < 2:
            return render_template(
                "auth/register.html",
                email=email,
                username=name,
                error="Username must be at least 2 characters long.",
            )

        if not password or len(password) < 3:
            return render_template(
                "auth/register.html",
                email=email,
                username=name,
                error="Password must be at least 3 characters long.",
            )

        if password != confirm_password:
            return render_template(
                "auth/register.html",
                email=email,
                username=name,
                error="Passwords do not match.",
            )

        if load_users_from_email(email):
            return render_template(
                "auth/register.html",
                email=email,
                username=name,
                error="An account with this email already exists.",
            )

        if load_users_from_username(name):
            return render_template(
                "auth/register.html",
                email=email,
                username=name,
                error="Username is already taken, please choose a different one.",
            )

        try:
            hashed = generate_password_hash(password, method="scrypt")
            insert_user(name, email, password=hashed)

            users = load_users_from_email(email)
            if users:
                user_data = users[0]
                user_obj = User(id=user_data["id"], username=user_data["username"], email=user_data["email"])
                login_user(user_obj)
                session["loggedin"] = True
                session["id"] = user_data["id"]
                session["email"] = user_data["email"]

            flash("Your account has been created successfully!", category="success")
            return redirect("/home")
        except Exception:
            return render_template(
                "auth/register.html",
                email=email,
                username=name,
                error="An error occurred while creating your account. Please try again.",
            )

    return render_template("auth/register.html", email="", username="")


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------

@auth.route("/logout")
def logout():
    logout_user()
    session.clear()
    flash("You have been logged out", "success")
    return redirect("/login")

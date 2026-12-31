"""T07 인증 초기화 및 요청별 세션 검증."""

import os

from pathlib import Path

from flask import (
    redirect,
    request,
    session,
    url_for,
)

from flask_login import (
    LoginManager,
    current_user,
    logout_user,
)

from flask_wtf.csrf import CSRFProtect

from auth_store import get_user
from auth_routes import auth_bp
from session_store import validate_session


login_manager = LoginManager()
csrf = CSRFProtect()


@login_manager.user_loader
def load_user(user_id):
    token = session.get("auth_token")
    verified_id = validate_session(token)

    if verified_id is None:
        return None

    if str(verified_id) != str(user_id):
        return None

    return get_user(verified_id)


def init_auth(app):
    secret = os.environ.get("PDS_SECRET_KEY")

    if not secret:
        path = Path(app.instance_path) / "secret.key"

        if not path.is_file():
            raise RuntimeError("Flask secret key missing")

        secret = path.read_text(
            encoding="utf-8"
        ).strip()

    if len(secret) < 32:
        raise RuntimeError("Flask secret key too short")

    app.config.update(
        SECRET_KEY=secret,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=(
            os.environ.get("PDS_HTTPS") == "1"
        ),
        MAX_CONTENT_LENGTH=1024 * 1024,
    )

    login_manager.init_app(app)

    login_manager.login_view = "auth.login"

    app.register_blueprint(auth_bp)

    @app.before_request
    def require_authentication():

        token = session.get("auth_token")

        if token and not current_user.is_authenticated:
            logout_user()
            session.clear()

        public_endpoints = {
            "auth.login",
            "auth.register",
            "static",
        }

        if request.endpoint in public_endpoints:
            return None

        if not current_user.is_authenticated:
            return redirect(
                url_for("auth.login"),
                code=303
            )

        from ownership import check_resource
        check_resource()
        return None

    csrf.init_app(app)

    @app.after_request
    def protect_response(response):
        if request.endpoint != "static":
            response.headers["Cache-Control"] = (
                "private, no-store"
            )

        response.headers["X-Content-Type-Options"] = (
            "nosniff"
        )

        response.headers["X-Frame-Options"] = "DENY"

        return response

"""T07 회원가입, 로그인, 로그아웃 요청 처리."""

from flask import (
    Blueprint,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from flask_login import (
    current_user,
    login_user,
    logout_user,
    login_required,
)

from auth_store import (
    create_user,
    authenticate,
    LOGIN_ERROR,
)

from session_store import (
    create_session,
    revoke_session,
)


auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("home"))

    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")

        if password != confirm:
            return render_template(
                "register.html",
                error="비밀번호가 일치하지 않습니다."
            ), 400

        try:
            create_user(username, password)

        except ValueError as error:
            return render_template(
                "register.html",
                error=str(error)
            ), 400

        return redirect(
            url_for("auth.login", registered="1"),
            code=303
        )

    return render_template("register.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("home"))

    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")

        user = authenticate(username, password)

        if user is None:
            return render_template(
                "login.html",
                error=LOGIN_ERROR
            ), 401

        old_token = session.get("auth_token")

        if old_token:
            revoke_session(old_token)

        session.clear()

        token = create_session(user.id)

        session["auth_token"] = token

        login_user(user, remember=False)

        return redirect(
            url_for("home"),
            code=303
        )

    return render_template("login.html")


@auth_bp.post("/logout")
@login_required
def logout():
    token = session.get("auth_token")

    if token:
        revoke_session(token)

    logout_user()
    session.clear()

    return redirect(
        url_for("auth.login"),
        code=303
    )

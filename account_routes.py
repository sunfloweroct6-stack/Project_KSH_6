"""T07 계정 관리 화면과 비밀번호 변경."""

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
    login_required,
    logout_user,
)

from account_store import change_password


account_bp = Blueprint("account", __name__)


@account_bp.get("/account")
@login_required
def settings():
    return render_template("account.html")


@account_bp.post("/account/password")
@login_required
def password():

    current = request.form.get(
        "current_password", ""
    )

    new = request.form.get(
        "new_password", ""
    )

    confirm = request.form.get(
        "confirm_password", ""
    )

    if new != confirm:
        return render_template(
            "account.html",
            error="새 비밀번호가 일치하지 않습니다."
        ), 400

    try:
        change_password(
            current_user.id,
            current,
            new
        )

    except ValueError as error:
        return render_template(
            "account.html",
            error=str(error)
        ), 400

    logout_user()
    session.clear()

    return redirect(
        url_for("auth.login", changed="1"),
        code=303
    )

@account_bp.post("/account/delete")
@login_required
def remove_account():
    import sqlite3
    from account_store import delete_account

    if request.form.get("confirm_delete", "").strip() != "회원탈퇴":
        return render_template("account.html", error="확인란에 회원탈퇴를 입력하세요."), 400
    try:
        delete_account(current_user.id, request.form.get("password", ""),
                       session.get("auth_token"))
    except ValueError as exc:
        return render_template("account.html", error=str(exc)), 400
    except sqlite3.Error:
        return render_template("account.html", error="삭제에 실패하여 변경을 취소했습니다."), 409
    logout_user()
    session.clear()
    return redirect(url_for("auth.login", deleted="1"), code=303)

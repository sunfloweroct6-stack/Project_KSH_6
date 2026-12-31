"""T07 회원 비밀번호 변경 및 세션 전체 폐기."""

from contextlib import closing

from werkzeug.security import (
    generate_password_hash,
    check_password_hash,
)

from storage import connect
from auth_store import validate_password, now


def change_password(user_id, current_password, new_password):

    if (
        not isinstance(current_password, str)
        or not 1 <= len(current_password) <= 128
    ):
        raise ValueError(
            "현재 비밀번호를 확인하세요."
        )

    validate_password(new_password)

    with closing(connect()) as db:
        row = db.execute("""
            SELECT password_hash
            FROM users
            WHERE id = ?
        """, (user_id,)).fetchone()

    if row is None or not check_password_hash(
        row["password_hash"], current_password
    ):
        raise ValueError(
            "현재 비밀번호가 올바르지 않습니다."
        )

    if current_password == new_password:
        raise ValueError(
            "기존 비밀번호와 다른 비밀번호를 입력하세요."
        )

    new_hash = generate_password_hash(
        new_password,
        method="scrypt"
    )

    timestamp = now()

    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")

        result = db.execute("""
            UPDATE users
            SET password_hash = ?,
                password_changed_at = ?
            WHERE id = ?
              AND password_hash = ?
        """, (
            new_hash,
            timestamp,
            user_id,
            row["password_hash"]
        ))

        if result.rowcount != 1:
            raise ValueError(
                "계정 정보가 변경되었습니다. 다시 로그인하세요."
            )

        revoked = db.execute("""
            UPDATE sessions
            SET revoked_at = ?
            WHERE user_id = ?
              AND revoked_at IS NULL
        """, (
            timestamp,
            user_id
        ))

        return revoked.rowcount

def delete_account(user_id, password, token):
    """Delete only this authenticated owner's rows, in one transaction."""
    from session_store import token_hash

    if not password or len(password) > 128 or not token:
        raise ValueError("현재 비밀번호와 로그인 상태를 확인하세요.")
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""
            SELECT password_hash FROM users WHERE id=?
        """, (user_id,)).fetchone()
        if not row or not check_password_hash(row["password_hash"], password):
            raise ValueError("현재 비밀번호를 확인하세요.")
        if not db.execute("""
            SELECT 1 FROM sessions WHERE token_hash=? AND user_id=?
            AND revoked_at IS NULL AND expires_at>?
        """, (token_hash(token), user_id, now())).fetchone():
            raise ValueError("다시 로그인해 주세요.")
        plans = "SELECT id FROM plans WHERE user_id=?"
        tasks = f"SELECT id FROM tasks WHERE plan_id IN ({plans})"
        # Include soft-deleted tasks. All SQL identifiers are fixed here.
        for sql in (
            f"DELETE FROM execution_logs WHERE task_id IN ({tasks})",
            f"DELETE FROM task_completions WHERE task_id IN ({tasks})",
            f"DELETE FROM tasks WHERE plan_id IN ({plans})",
            f"DELETE FROM reviews WHERE plan_id IN ({plans})",
            f"DELETE FROM plan_versions WHERE plan_id IN ({plans})",
            "DELETE FROM plans WHERE user_id=?",
            "DELETE FROM sessions WHERE user_id=?",
        ):
            db.execute(sql, (user_id,))
        if db.execute("DELETE FROM users WHERE id=?", (user_id,)).rowcount != 1:
            raise RuntimeError("Account removal failed")

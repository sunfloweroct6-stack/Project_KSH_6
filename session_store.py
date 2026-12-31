"""T07 서버 측 세션 생성, 검증 및 폐기."""

import hashlib
import secrets

from contextlib import closing
from datetime import datetime, timedelta

from storage import connect, SEOUL


SESSION_HOURS = 8


def token_hash(token):
    return hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()


def create_session(user_id):
    token = secrets.token_urlsafe(32)

    now = datetime.now(SEOUL)
    expires = now + timedelta(hours=SESSION_HOURS)

    with closing(connect()) as db, db:
        db.execute("""
            INSERT INTO sessions (
                token_hash,
                user_id,
                created_at,
                expires_at
            )
            VALUES (?, ?, ?, ?)
        """, (
            token_hash(token),
            user_id,
            now.isoformat(timespec="seconds"),
            expires.isoformat(timespec="seconds")
        ))

    return token


def validate_session(token):
    if not isinstance(token, str):
        return None

    if not 1 <= len(token) <= 128:
        return None

    now = datetime.now(SEOUL).isoformat(
        timespec="seconds"
    )

    with closing(connect()) as db:
        row = db.execute("""
            SELECT user_id
            FROM sessions
            WHERE token_hash = ?
              AND revoked_at IS NULL
              AND expires_at > ?
        """, (
            token_hash(token),
            now
        )).fetchone()

    return row["user_id"] if row else None


def revoke_session(token):
    if not isinstance(token, str):
        return False

    if not 1 <= len(token) <= 128:
        return False

    now = datetime.now(SEOUL).isoformat(
        timespec="seconds"
    )

    with closing(connect()) as db, db:
        cursor = db.execute("""
            UPDATE sessions
            SET revoked_at = ?
            WHERE token_hash = ?
              AND revoked_at IS NULL
        """, (
            now,
            token_hash(token)
        ))

        return cursor.rowcount > 0


def revoke_all_sessions(user_id):
    now = datetime.now(SEOUL).isoformat(
        timespec="seconds"
    )

    with closing(connect()) as db, db:
        cursor = db.execute("""
            UPDATE sessions
            SET revoked_at = ?
            WHERE user_id = ?
              AND revoked_at IS NULL
        """, (
            now,
            user_id
        ))

        return cursor.rowcount

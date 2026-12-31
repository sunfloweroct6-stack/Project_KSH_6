"""T07 회원 정보 저장 및 인증."""

import re
import secrets
import sqlite3

from contextlib import closing
from datetime import datetime

from flask_login import UserMixin
from werkzeug.security import (
    generate_password_hash,
    check_password_hash,
)

from storage import connect, SEOUL


USERNAME_PATTERN = re.compile(
    r"[A-Za-z0-9_]{4,32}"
)

LOGIN_ERROR = "아이디 또는 비밀번호가 올바르지 않습니다."

DUMMY_HASH = generate_password_hash(
    secrets.token_urlsafe(32),
    method="scrypt"
)


class User(UserMixin):
    def __init__(self, user_id, username):
        self.id = user_id
        self.username = username


def now():
    return datetime.now(SEOUL).isoformat(
        timespec="seconds"
    )


def validate_username(username):
    if not isinstance(username, str):
        raise ValueError("아이디를 확인하세요.")

    username = username.strip()

    if not USERNAME_PATTERN.fullmatch(username):
        raise ValueError(
            "아이디는 영문, 숫자, 밑줄 4~32자로 입력하세요."
        )

    return username


def validate_password(password):
    if (
        not isinstance(password, str)
        or not 12 <= len(password) <= 128
    ):
        raise ValueError(
            "비밀번호는 12~128자로 입력하세요."
        )

    return password


def create_user(username, password):
    username = validate_username(username)
    password = validate_password(password)

    password_hash = generate_password_hash(
        password,
        method="scrypt"
    )

    timestamp = now()

    try:
        with closing(connect()) as db, db:
            cursor = db.execute("""
                INSERT INTO users (
                    username,
                    password_hash,
                    created_at,
                    password_changed_at
                )
                VALUES (?, ?, ?, ?)
            """, (
                username,
                password_hash,
                timestamp,
                timestamp
            ))

            return User(cursor.lastrowid, username)

    except sqlite3.IntegrityError:
        raise ValueError(
            "사용할 수 없는 아이디입니다."
        ) from None


def get_user(user_id):
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return None

    if not 1 <= user_id < 2**63:
        return None

    with closing(connect()) as db:
        row = db.execute("""
            SELECT id, username
            FROM users
            WHERE id = ?
        """, (user_id,)).fetchone()

    if row is None:
        return None

    return User(row["id"], row["username"])


def authenticate(username, password):
    if not isinstance(username, str):
        return None

    if not isinstance(password, str):
        return None

    if not 1 <= len(password) <= 128:
        return None

    username = username.strip()

    if not USERNAME_PATTERN.fullmatch(username):
        return None

    with closing(connect()) as db:
        row = db.execute("""
            SELECT id, username, password_hash
            FROM users
            WHERE username = ?
        """, (username,)).fetchone()

    stored_hash = (
        row["password_hash"]
        if row is not None
        else DUMMY_HASH
    )

    valid = check_password_hash(
        stored_hash,
        password
    )

    if row is None or not valid:
        return None

    return User(row["id"], row["username"])

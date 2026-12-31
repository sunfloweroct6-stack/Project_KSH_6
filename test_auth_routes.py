"""T07 웹 회원 인증 및 세션 통합 테스트."""

import re
import secrets
import sqlite3
import tempfile
import unittest

from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import storage

from app import app
from auth_store import LOGIN_ERROR


class AuthRouteTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.db_path = (
            Path(self.temp.name) / "auth_routes.sqlite3"
        )

        db_patch = patch.object(
            storage, "DB", self.db_path
        )

        db_patch.start()
        self.addCleanup(db_patch.stop)

        with closing(sqlite3.connect(self.db_path)) as db:
            db.executescript(
                Path("schema.sql").read_text(
                    encoding="utf-8"
                )
            )

        config_patch = patch.dict(
            app.config,
            {
                "TESTING": True,
                "SECRET_KEY": secrets.token_hex(32),
                "SESSION_COOKIE_SECURE": False,
                "WTF_CSRF_ENABLED": True,
            }
        )

        config_patch.start()
        self.addCleanup(config_patch.stop)

        self.client = app.test_client()
        self.username = "test_member"
        self.password = secrets.token_urlsafe(24)

    def csrf(self, path):
        response = self.client.get(path)

        self.assertEqual(response.status_code, 200)

        match = re.search(
            r'name="csrf_token"\s+value="([^"]+)"',
            response.get_data(as_text=True)
        )

        self.assertIsNotNone(match)
        return match.group(1)

    def register(self, username=None):
        return self.client.post(
            "/register",
            data={
                "username": username or self.username,
                "password": self.password,
                "confirm": self.password,
                "csrf_token": self.csrf("/register"),
            }
        )

    def login(self, username=None, password=None):
        return self.client.post(
            "/login",
            data={
                "username": username or self.username,
                "password": password or self.password,
                "csrf_token": self.csrf("/login"),
            }
        )

    def test_registration(self):
        response = self.register()

        self.assertEqual(response.status_code, 303)

        with closing(sqlite3.connect(self.db_path)) as db:
            count = db.execute(
                "SELECT COUNT(*) FROM users"
            ).fetchone()[0]

        self.assertEqual(count, 1)

    def test_duplicate_registration(self):
        self.assertEqual(
            self.register().status_code, 303
        )

        self.assertEqual(
            self.register().status_code, 400
        )

        with closing(sqlite3.connect(self.db_path)) as db:
            count = db.execute(
                "SELECT COUNT(*) FROM users"
            ).fetchone()[0]

        self.assertEqual(count, 1)

    def test_login_success(self):
        self.register()
        response = self.login()

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["Location"], "/")

        with self.client.session_transaction() as state:
            self.assertIn("auth_token", state)

        with closing(sqlite3.connect(self.db_path)) as db:
            count = db.execute("""
                SELECT COUNT(*)
                FROM sessions
                WHERE revoked_at IS NULL
            """).fetchone()[0]

        self.assertEqual(count, 1)

    def test_wrong_password_and_unknown_user(self):
        self.register()

        wrong = self.login(
            password=self.password + "x"
        )

        unknown = self.login(
            username="unknown_member"
        )

        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(unknown.status_code, 401)

        for response in (wrong, unknown):
            self.assertIn(
                LOGIN_ERROR,
                response.get_data(as_text=True)
            )

    def test_unauthenticated_access(self):
        for path in ("/", "/export.json"):
            response = self.client.get(path)

            self.assertEqual(response.status_code, 303)
            self.assertEqual(
                response.headers["Location"], "/login"
            )

    def test_missing_csrf(self):
        response = self.client.post(
            "/register",
            data={
                "username": self.username,
                "password": self.password,
                "confirm": self.password,
            }
        )

        self.assertEqual(response.status_code, 400)

    def test_cookie_security_flags(self):
        self.register()
        response = self.login()

        cookies = response.headers.getlist("Set-Cookie")

        cookie = next(
            value for value in cookies
            if value.startswith(
                app.config["SESSION_COOKIE_NAME"] + "="
            )
        )

        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)

    def test_logout_and_old_cookie_replay(self):
        self.register()
        self.login()

        cookie_name = app.config["SESSION_COOKIE_NAME"]

        # 로그인된 상태에서 CSRF 토큰을 발급한다.
        from flask_wtf.csrf import generate_csrf

        with app.test_request_context():
            with self.client.session_transaction() as state:
                from flask import session
                session.update(state)

                csrf_token = generate_csrf()

                state.update(session)

        old_cookie = self.client.get_cookie(
            cookie_name
        ).value

        before = self.client.get("/")

        self.assertEqual(before.status_code, 200)

        response = self.client.post(
            "/logout",
            data={"csrf_token": csrf_token}
        )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(
            response.headers["Location"], "/login"
        )

        with closing(sqlite3.connect(self.db_path)) as db:
            count = db.execute("""
                SELECT COUNT(*)
                FROM sessions
                WHERE revoked_at IS NOT NULL
            """).fetchone()[0]

        self.assertEqual(count, 1)

        replay = app.test_client()

        replay.set_cookie(
            cookie_name,
            old_cookie
        )

        after = replay.get("/")

        self.assertEqual(after.status_code, 303)
        self.assertEqual(
            after.headers["Location"], "/login"
        )

    def test_expired_session(self):
        self.register()
        self.login()

        with closing(sqlite3.connect(self.db_path)) as db:
            db.execute("""
                UPDATE sessions
                SET expires_at =
                    '2000-01-01T00:00:00+09:00'
            """)

            db.commit()

        response = self.client.get("/")

        self.assertEqual(response.status_code, 303)
        self.assertEqual(
            response.headers["Location"], "/login"
        )


if __name__ == "__main__":
    unittest.main()

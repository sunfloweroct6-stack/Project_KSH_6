"""T07 비밀번호 변경 및 기존 세션 폐기 검증."""

import secrets
import unittest

from contextlib import closing

import storage
import test_auth_routes as base

from app import app
from auth_store import create_user, authenticate


class PasswordChangeTests(unittest.TestCase):

    setUp = base.AuthRouteTests.setUp
    csrf = base.AuthRouteTests.csrf
    register = base.AuthRouteTests.register
    login = base.AuthRouteTests.login

    def prepare(self):
        self.assertEqual(
            self.register().status_code, 303
        )

        self.assertEqual(
            self.login().status_code, 303
        )

        self.new_password = secrets.token_urlsafe(24)

    def change(self, current, new, confirm=None):
        return self.client.post(
            "/account/password",
            data={
                "current_password": current,
                "new_password": new,
                "confirm_password": (
                    new if confirm is None else confirm
                ),
                "csrf_token": self.csrf("/account"),
            }
        )

    def test_account_page(self):
        self.prepare()

        response = self.client.get("/account")

        self.assertEqual(response.status_code, 200)

        self.assertIn(
            "비밀번호 변경",
            response.get_data(as_text=True)
        )

    def test_password_change_success(self):
        self.prepare()

        result = self.change(
            self.password,
            self.new_password
        )

        self.assertEqual(result.status_code, 303)

        self.assertEqual(
            result.headers["Location"],
            "/login?changed=1"
        )

        self.assertIsNone(
            authenticate(self.username, self.password)
        )

        self.assertIsNotNone(
            authenticate(self.username, self.new_password)
        )

        self.assertEqual(
            self.login(password=self.password).status_code,
            401
        )

        self.assertEqual(
            self.login(password=self.new_password).status_code,
            303
        )

        self.assertEqual(
            self.client.get("/").status_code, 200
        )

        print("Old password: REJECTED")
        print("New password: ACCEPTED")

    def test_wrong_current_password(self):
        self.prepare()

        response = self.change(
            self.password + "x",
            self.new_password
        )

        self.assertEqual(response.status_code, 400)

        self.assertIsNotNone(
            authenticate(self.username, self.password)
        )

        self.assertEqual(
            self.client.get("/").status_code, 200
        )

    def test_same_password_rejected(self):
        self.prepare()

        response = self.change(
            self.password,
            self.password
        )

        self.assertEqual(response.status_code, 400)

    def test_short_password_rejected(self):
        self.prepare()

        response = self.change(
            self.password,
            "short"
        )

        self.assertEqual(response.status_code, 400)

    def test_confirmation_mismatch(self):
        self.prepare()

        response = self.change(
            self.password,
            self.new_password,
            self.new_password + "x"
        )

        self.assertEqual(response.status_code, 400)

    def test_password_change_requires_csrf(self):
        self.prepare()

        response = self.client.post(
            "/account/password",
            data={
                "current_password": self.password,
                "new_password": self.new_password,
                "confirm_password": self.new_password,
            }
        )

        self.assertEqual(response.status_code, 400)

        self.assertIsNotNone(
            authenticate(self.username, self.password)
        )

    def test_all_old_sessions_revoked(self):
        self.prepare()

        browser_a = self.client

        self.client = app.test_client()

        self.assertEqual(
            self.login().status_code, 303
        )

        browser_b = self.client

        cookie_name = app.config["SESSION_COOKIE_NAME"]

        cookie_a = browser_a.get_cookie(
            cookie_name
        ).value

        cookie_b = browser_b.get_cookie(
            cookie_name
        ).value

        self.assertTrue(cookie_a != cookie_b)

        self.assertEqual(
            browser_a.get("/").status_code, 200
        )

        self.assertEqual(
            browser_b.get("/").status_code, 200
        )

        with closing(storage.connect()) as db:
            active = db.execute("""
                SELECT COUNT(*)
                FROM sessions
                WHERE revoked_at IS NULL
            """).fetchone()[0]

        self.assertEqual(active, 2)

        self.client = browser_a

        response = self.change(
            self.password,
            self.new_password
        )

        self.assertEqual(response.status_code, 303)

        with closing(storage.connect()) as db:
            active = db.execute("""
                SELECT COUNT(*)
                FROM sessions
                WHERE revoked_at IS NULL
            """).fetchone()[0]

            revoked = db.execute("""
                SELECT COUNT(*)
                FROM sessions
                WHERE revoked_at IS NOT NULL
            """).fetchone()[0]

        self.assertEqual(active, 0)
        self.assertEqual(revoked, 2)

        for label, old_cookie in (
            ("Browser A", cookie_a),
            ("Browser B", cookie_b),
        ):
            replay = app.test_client()

            replay.set_cookie(
                cookie_name,
                old_cookie
            )

            result = replay.get("/")

            self.assertEqual(result.status_code, 303)

            self.assertEqual(
                result.headers["Location"],
                "/login"
            )

            print(
                f"{label}: old session -> 303 /login"
            )

        print("Active sessions before change: 2")
        print("Active sessions after change: 0")
        print("Revoked sessions: 2")

    def test_other_member_session_preserved(self):
        self.prepare()

        browser_a = self.client

        other_password = secrets.token_urlsafe(24)

        create_user(
            "other_member",
            other_password
        )

        self.client = app.test_client()

        self.assertEqual(
            self.login(
                username="other_member",
                password=other_password
            ).status_code,
            303
        )

        browser_b = self.client

        self.client = browser_a

        response = self.change(
            self.password,
            self.new_password
        )

        self.assertEqual(response.status_code, 303)

        self.assertEqual(
            browser_b.get("/").status_code, 200
        )

        self.assertIsNotNone(
            authenticate(
                "other_member",
                other_password
            )
        )

        print("Other member session: PRESERVED")

    def test_unauthenticated_account_access(self):
        response = self.client.get("/account")

        self.assertEqual(response.status_code, 303)

        self.assertEqual(
            response.headers["Location"],
            "/login"
        )


if __name__ == "__main__":
    unittest.main()

"""T07 회원 인증 단위 테스트."""

import secrets
import sqlite3
from contextlib import closing
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

import storage
from auth_store import (
    create_user,
    get_user,
    authenticate,
)


class AuthTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.db_path = (
            Path(self.temp.name) / "auth_test.sqlite3"
        )

        self.db_patch = patch.object(
            storage, "DB", self.db_path
        )

        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)

        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.executescript(
                Path("schema.sql").read_text(
                    encoding="utf-8"
                )
            )

        self.password = secrets.token_urlsafe(24)

    def test_registration(self):
        user = create_user(
            "test_user_a", self.password
        )

        self.assertIsNotNone(user.id)
        self.assertEqual(
            user.username, "test_user_a"
        )

    def test_duplicate_username(self):
        create_user(
            "test_user_a", self.password
        )

        with self.assertRaises(ValueError):
            create_user(
                "test_user_a", self.password
            )

    def test_duplicate_case_insensitive(self):
        create_user(
            "test_user_a", self.password
        )

        with self.assertRaises(ValueError):
            create_user(
                "TEST_USER_A", self.password
            )

    def test_valid_login(self):
        user = create_user(
            "test_user_a", self.password
        )

        result = authenticate(
            "test_user_a", self.password
        )

        self.assertIsNotNone(result)
        self.assertEqual(result.id, user.id)

    def test_wrong_password(self):
        create_user(
            "test_user_a", self.password
        )

        self.assertIsNone(
            authenticate(
                "test_user_a",
                self.password + "x"
            )
        )

    def test_unknown_user(self):
        self.assertIsNone(
            authenticate(
                "unknown_user",
                self.password
            )
        )

    def test_invalid_username(self):
        with self.assertRaises(ValueError):
            create_user("a", self.password)

    def test_short_password(self):
        with self.assertRaises(ValueError):
            create_user("test_user_a", "short")

    def test_user_lookup(self):
        user = create_user(
            "test_user_a", self.password
        )

        result = get_user(user.id)

        self.assertEqual(
            result.username, user.username
        )

    def test_password_hash_storage(self):
        create_user(
            "test_user_a", self.password
        )

        with closing(sqlite3.connect(self.db_path)) as db, db:
            stored = db.execute("""
                SELECT password_hash FROM users
            """).fetchone()[0]

        self.assertTrue(
            stored.startswith("scrypt:")
        )

        self.assertNotIn(self.password, stored)

    def test_same_password_different_hashes(self):
        create_user(
            "test_user_a", self.password
        )

        create_user(
            "test_user_b", self.password
        )

        with closing(sqlite3.connect(self.db_path)) as db, db:
            hashes = db.execute("""
                SELECT password_hash
                FROM users
                ORDER BY id
            """).fetchall()

        self.assertNotEqual(
            hashes[0][0], hashes[1][0]
        )


if __name__ == "__main__":
    unittest.main()

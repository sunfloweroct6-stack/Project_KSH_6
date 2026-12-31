"""T07 계획 소유권 및 회원별 자료 분리 검사."""

import secrets
import sqlite3
import tempfile
import unittest

from pathlib import Path
from contextlib import closing
from unittest.mock import patch

import storage

from auth_store import create_user
from storage import read_plans, save_plan


class PlanOwnershipTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.db_path = (
            Path(self.temp.name) / "ownership.sqlite3"
        )

        patcher = patch.object(
            storage, "DB", self.db_path
        )

        patcher.start()
        self.addCleanup(patcher.stop)

        with closing(sqlite3.connect(self.db_path)) as db:
            db.executescript(
                Path("schema.sql").read_text(
                    encoding="utf-8"
                )
            )

        self.a = create_user(
            "member_a",
            secrets.token_urlsafe(24)
        )

        self.b = create_user(
            "member_b",
            secrets.token_urlsafe(24)
        )

        self.plan_a = save_plan(
            0, 0,
            self.fields("A_PRIVATE_PLAN"),
            user_id=self.a.id
        )

        self.plan_b = save_plan(
            0, 0,
            self.fields("B_PRIVATE_PLAN"),
            user_id=self.b.id
        )

    def fields(self, title):
        return (
            title,
            "2026-12-31",
            "2027-01-05",
            "보통",
            "테스트 완료",
            60
        )

    def test_a_reads_only_a(self):
        result = read_plans(self.a.id)

        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0][0]["plan_id"], self.plan_a
        )

    def test_b_reads_only_b(self):
        result = read_plans(self.b.id)

        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0][0]["plan_id"], self.plan_b
        )

    def test_a_cannot_modify_b(self):
        before = read_plans(self.b.id)

        with self.assertRaises(LookupError):
            save_plan(
                self.plan_b,
                1,
                self.fields("UNAUTHORIZED"),
                user_id=self.a.id
            )

        self.assertEqual(
            before, read_plans(self.b.id)
        )

    def test_b_cannot_modify_a(self):
        before = read_plans(self.a.id)

        with self.assertRaises(LookupError):
            save_plan(
                self.plan_a,
                1,
                self.fields("UNAUTHORIZED"),
                user_id=self.b.id
            )

        self.assertEqual(
            before, read_plans(self.a.id)
        )

    def test_owner_can_update(self):
        save_plan(
            self.plan_a,
            1,
            self.fields("A_UPDATED"),
            user_id=self.a.id
        )

        result = read_plans(self.a.id)

        self.assertEqual(len(result[0]), 2)

        self.assertEqual(
            result[0][0]["title"], "A_UPDATED"
        )

    def test_unknown_user_has_no_plans(self):
        self.assertEqual(
            read_plans(999999), []
        )

    def test_plan_owner_stored(self):
        with closing(storage.connect()) as db:
            row = db.execute("""
                SELECT user_id FROM plans
                WHERE id = ?
            """, (self.plan_a,)).fetchone()

        self.assertEqual(row["user_id"], self.a.id)


if __name__ == "__main__":
    unittest.main()

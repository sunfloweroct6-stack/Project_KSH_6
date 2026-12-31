import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
DB = BASE / "instance" / "pds.sqlite3"
SEOUL = ZoneInfo("Asia/Seoul")


def connect():
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def read_plans(user_id):
    groups = {}

    with closing(connect()) as db:
        rows = db.execute("""
            SELECT v.*
            FROM plan_versions AS v
            JOIN plans AS p ON p.id = v.plan_id
            WHERE p.user_id = ?
            ORDER BY v.plan_id DESC, v.version DESC
        """, (user_id,))

        for row in rows:
            groups.setdefault(
                row["plan_id"], []
            ).append(dict(row))

    return list(groups.values())


def save_plan(plan_id, old_version, fields, *, user_id):
    now = datetime.now(SEOUL).isoformat(
        timespec="seconds"
    )

    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")

        if plan_id == 0:
            cur = db.execute(
                "INSERT INTO plans(created_at, user_id) VALUES (?, ?)",
                (now, user_id)
            )
            plan_id = cur.lastrowid

        else:
            owner = db.execute(
                """
                SELECT 1
                FROM plans
                WHERE id = ? AND user_id = ?
                """,
                (plan_id, user_id)
            ).fetchone()

            if owner is None:
                raise LookupError("계획을 찾을 수 없습니다.")

            current = db.execute(
                """
                SELECT MAX(version)
                FROM plan_versions
                WHERE plan_id = ?
                """,
                (plan_id,)
            ).fetchone()[0]

            if current is None or current != old_version:
                raise ValueError(
                    "다른 창에서 변경됐습니다. 새로고침 후 다시 수정하세요."
                )

        db.execute("""
            INSERT INTO plan_versions
            (
                plan_id,
                version,
                title,
                start_date,
                end_date,
                priority,
                success_rule,
                expected_min,
                saved_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (plan_id, old_version + 1, *fields, now))

        return plan_id


if __name__ == "__main__":
    DB.parent.mkdir(exist_ok=True)

    with closing(connect()) as db:
        db.executescript(
            (BASE / "schema.sql").read_text(encoding="utf-8")
        )

        print("DB 파일", DB)

        for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ):
            print("테이블", row[0])

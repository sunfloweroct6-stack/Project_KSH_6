"""T07: 기존 T06 자료를 회원 기반 구조로 이관한다."""

import getpass
import re
import sqlite3
import warnings

from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from werkzeug.security import generate_password_hash


BASE = Path(__file__).resolve().parent
DB = BASE / "instance" / "pds.sqlite3"
SEOUL = ZoneInfo("Asia/Seoul")

TABLES = (
    "plans",
    "plan_versions",
    "tasks",
    "task_completions",
    "execution_logs",
    "reviews",
)


def counts(db):
    return {
        table: db.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]
        for table in TABLES
    }


def migrate():
    if not DB.is_file():
        raise SystemExit("[STOP] Database not found")

    with closing(sqlite3.connect(DB)) as db:
        db.execute("PRAGMA foreign_keys = ON")

        existing = {
            row[0] for row in db.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table'"
            )
        }

        if not set(TABLES).issubset(existing):
            raise SystemExit("[STOP] T06 tables missing")

        columns = {
            row[1] for row in db.execute(
                "PRAGMA table_info(plans)"
            )
        }

        if (
            "users" in existing
            or "sessions" in existing
            or "user_id" in columns
        ):
            raise SystemExit(
                "[STOP] Authentication schema already exists"
            )

        if db.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] != "ok":
            raise SystemExit("[STOP] Integrity check failed")

        if db.execute("PRAGMA foreign_key_check").fetchall():
            raise SystemExit("[STOP] Foreign key check failed")

        print("===== CREATE LEGACY OWNER =====")

        username = input("Owner username: ").strip()

        if not re.fullmatch(
            r"[A-Za-z0-9_]{4,32}", username
        ):
            raise SystemExit(
                "[STOP] Use 4-32 letters, numbers or underscores"
            )

        with warnings.catch_warnings():
            warnings.simplefilter(
                "error", getpass.GetPassWarning
            )
            password = getpass.getpass("Password: ")
            confirm = getpass.getpass("Confirm password: ")

        if password != confirm:
            raise SystemExit("[STOP] Password mismatch")

        if not 12 <= len(password) <= 128:
            raise SystemExit(
                "[STOP] Password must contain 12-128 characters"
            )

        password_hash = generate_password_hash(
            password, method="scrypt"
        )

        del password, confirm

        now = datetime.now(SEOUL).isoformat(
            timespec="seconds"
        )

        with db:
            db.execute("BEGIN IMMEDIATE")

            before = counts(db)

            db.execute("""
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL
                        COLLATE NOCASE UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    password_changed_at TEXT NOT NULL
                )
            """)

            db.execute("""
                CREATE TABLE sessions (
                    token_hash TEXT PRIMARY KEY NOT NULL,
                    user_id INTEGER NOT NULL
                        REFERENCES users(id)
                        ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT
                )
            """)

            db.execute("""
                CREATE INDEX idx_sessions_user
                ON sessions(user_id)
            """)

            owner_id = db.execute("""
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
                now,
                now
            )).lastrowid

            db.execute("""
                ALTER TABLE plans
                ADD COLUMN user_id INTEGER
                REFERENCES users(id)
            """)

            db.execute("""
                UPDATE plans
                SET user_id = ?
                WHERE user_id IS NULL
            """, (owner_id,))

            db.execute("""
                CREATE INDEX idx_plans_user
                ON plans(user_id, id)
            """)

            db.execute("""
                CREATE TRIGGER plans_require_owner_insert
                BEFORE INSERT ON plans
                WHEN NEW.user_id IS NULL
                BEGIN
                    SELECT RAISE(
                        ABORT, 'Plan owner required'
                    );
                END
            """)

            db.execute("""
                CREATE TRIGGER plans_owner_immutable
                BEFORE UPDATE OF user_id ON plans
                WHEN NEW.user_id IS NOT OLD.user_id
                BEGIN
                    SELECT RAISE(
                        ABORT, 'Plan owner cannot change'
                    );
                END
            """)

            after = counts(db)

            if before != after:
                raise RuntimeError("Row count mismatch")

            orphan_count = db.execute("""
                SELECT COUNT(*)
                FROM plans
                WHERE user_id IS NULL
            """).fetchone()[0]

            if orphan_count:
                raise RuntimeError("Plans without owner")

            if db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] != "ok":
                raise RuntimeError("Integrity check failed")

            if db.execute(
                "PRAGMA foreign_key_check"
            ).fetchall():
                raise RuntimeError("Foreign key check failed")

        print("\n===== MIGRATION RESULT =====")

        for table in TABLES:
            print(
                f"{table}: "
                f"{before[table]} -> {after[table]}"
            )

        print("\n===== SECURITY CHECK =====")
        print("Owner account created: YES")
        print("Password algorithm: scrypt")
        print("Plans without owner:", orphan_count)
        print("Integrity: OK")
        print("Foreign keys: OK")

        print("\n[PASS] T07 migration completed")


if __name__ == "__main__":
    migrate()

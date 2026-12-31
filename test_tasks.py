"""실제 다이어리와 분리한 SQLite 임시 DB에서만 검사한다."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import storage
from legacy_member import Member
from task_store import create_task, list_tasks, update_task, set_completed, delete_task


class TaskTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        target = Path(temp.name) / "test.sqlite3"
        mock_db = patch.object(storage, "DB", target)
        mock_db.start()
        self.addCleanup(mock_db.stop)
        self.assertEqual(storage.DB, target)
        schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        with closing(storage.connect()) as db:
            db.executescript(schema)

        self.member = Member(self, Path(temp.name))
        plan = ("임시 계획", "2026-12-28", "2026-12-29", "높음", "점검")
        self.pid = storage.save_plan(0, 0, (*plan, 180), user_id=self.member.uid)
        storage.save_plan(self.pid, 1, (*plan, 200), user_id=self.member.uid)
        self.other = storage.save_plan(0, 0, (*plan, 90), user_id=self.member.uid)
        self.data = dict(title="기능 점검", due_date="2026-12-29",
                         priority="높음", tags="개발, DB, 개발", expected_min="30")

    def add(self, **changes):
        return self.member.call(create_task, self.pid, **{**self.data, **changes})

    def test_01_create_and_read(self):
        """생성한 할 일과 마감일·우선순위·태그·분을 다시 읽는다."""
        tid = self.add()
        row, = self.member.call(list_tasks, self.pid)
        self.assertEqual((row["id"], row["plan_id"], row["title"]),
                         (tid, self.pid, "기능 점검"))
        self.assertEqual((row["due_date"], row["priority"], row["tags"],
                          row["expected_min"], row["is_done"]),
                         ("2026-12-29", "높음", "개발, DB", 30, 0))
        self.assertEqual(self.member.call(list_tasks, self.other), [])

    def test_02_update(self):
        """같은 ID에서 내용을 수정하고 기존 완료 상태를 유지한다."""
        tid = self.add()
        self.member.call(set_completed, self.pid, tid, True)
        self.member.call(update_task, self.pid, tid, title="수정", due_date="2026-12-28",
                    priority="보통", tags="웹", expected_min=40)
        row, = self.member.call(list_tasks, self.pid)
        self.assertEqual((row["id"], row["title"], row["due_date"], row["priority"],
                          row["tags"], row["expected_min"], row["is_done"]),
                         (tid, "수정", "2026-12-28", "보통", "웹", 40, 1))

    def test_03_complete_twice(self):
        """연속 완료 요청에서 완료 시각과 완료 행 한 건을 유지한다."""
        tid = self.add()
        self.assertTrue(self.member.call(set_completed, self.pid, tid, True))
        first = self.member.call(list_tasks, self.pid)[0]["completed_at"]
        self.assertFalse(self.member.call(set_completed, self.pid, tid, True))
        row, = self.member.call(list_tasks, self.pid)
        self.assertIsNotNone(first)
        self.assertEqual((row["is_done"], row["completed_at"]), (1, first))
        with closing(storage.connect()) as db:
            n = db.execute("SELECT COUNT(*) FROM task_completions").fetchone()[0]
        self.assertEqual(n, 1)

    def test_04_reopen(self):
        """완료를 취소하면 진행 중 상태로 돌아간다."""
        tid = self.add()
        self.member.call(set_completed, self.pid, tid, True)
        self.assertTrue(self.member.call(set_completed, self.pid, tid, False))
        self.assertFalse(self.member.call(set_completed, self.pid, tid, False))
        row, = self.member.call(list_tasks, self.pid)
        self.assertEqual((row["is_done"], row["completed_at"]), (0, None))

    def test_05_soft_delete(self):
        """삭제한 항목을 숨기고 다시 수정하거나 완료하지 못하게 한다."""
        tid = self.add()
        self.member.call(set_completed, self.pid, tid, True)
        self.member.call(delete_task, self.pid, tid)
        self.assertEqual(self.member.call(list_tasks, self.pid), [])
        with closing(storage.connect()) as db:
            row = db.execute("SELECT deleted_at FROM tasks WHERE id=?", (tid,)).fetchone()
            self.assertIsNotNone(row[0])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM task_completions").fetchone()[0], 0)
        with self.assertRaises(LookupError):
            self.member.call(update_task, self.pid, tid, **self.data)
        with self.assertRaises(LookupError):
            self.member.call(set_completed, self.pid, tid, True)

    def test_06_wrong_plan(self):
        """다른 계획의 할 일을 변경할 수 없다."""
        tid = self.add()
        with self.assertRaises(LookupError):
            self.member.call(create_task, 999, **self.data)
        with self.assertRaises(LookupError):
            self.member.call(update_task, self.other, tid, **self.data)
        with self.assertRaises(LookupError):
            self.member.call(delete_task, self.other, tid)
        with self.assertRaises(LookupError):
            self.member.call(set_completed, self.other, tid, True)
        self.assertEqual(self.member.call(list_tasks, self.pid)[0]["is_done"], 0)

    def test_07_validation(self):
        """빈 제목, 잘못된 날짜, 우선순위, 시간을 거부한다."""
        for key, value in [("title", "  "), ("due_date", "2026-02-30"),
                           ("priority", "없음"), ("expected_min", "2.5"),
                           ("expected_min", 0), ("expected_min", -1)]:
            with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                self.add(**{key: value})
        self.assertEqual(self.member.call(list_tasks, self.pid), [])

    def test_08_plan_history(self):
        """할 일이 바뀌어도 기존 계획의 두 버전은 그대로다."""
        before = storage.read_plans(self.member.uid)
        tid = self.add()
        self.member.call(set_completed, self.pid, tid, True)
        self.member.call(delete_task, self.pid, tid)
        self.assertEqual(before, storage.read_plans(self.member.uid))
        with closing(storage.connect()) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_09_sort(self):
        """마감일이 같으면 ID 오름차순으로 정렬한다."""
        a, b = self.add(), self.add()
        c = self.add(due_date="2026-12-28")
        self.assertEqual([row["id"] for row in self.member.call(list_tasks, self.pid)], [c, a, b])

    def test_10_concurrent_completion(self):
        """두 연결에서 완료를 요청해도 한 번만 반영한다."""
        tid = self.add()
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.member.call, set_completed, self.pid, tid, True) for _ in range(2)]
            self.assertEqual(sorted(job.result() for job in jobs), [False, True])
        self.assertEqual(sum(row["is_done"] for row in self.member.call(list_tasks, self.pid)), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

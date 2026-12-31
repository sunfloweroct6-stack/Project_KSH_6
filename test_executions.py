"""임시 DB에서만 동작하는 카드 3 검사. 실제 사용자의 데이터는 변경하지 않는다."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
import storage
from legacy_member import Member
from app import app
from task_store import create_task, delete_task, list_tasks, set_completed
from execution_store import read_executions, review_totals, save_execution


class ExecutionTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "card3.sqlite3"
        db_patch = patch.object(storage, "DB", path)
        db_patch.start()
        self.addCleanup(db_patch.stop)
        self.assertEqual(storage.DB, path)
        conf = patch.dict(app.config, TESTING=True)
        conf.start()
        self.addCleanup(conf.stop)
        with closing(storage.connect()) as db:
            db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
        self.member = Member(self, Path(tmp.name))
        self.web = self.member
        plan = ("임시 계획", "2026-12-28", "2026-12-29", "높음", "기록 보존")
        self.p = storage.save_plan(0, 0, (*plan, 180), user_id=self.member.uid)
        storage.save_plan(self.p, 1, (*plan, 200), user_id=self.member.uid)
        self.other = storage.save_plan(0, 0, (*plan, 60), user_id=self.member.uid)
        self.t = self.new_task("임시 할 일")
        self.base = f"/plans/{self.p}/tasks"
        self.url = f"{self.base}/{self.t}/logs"
        self.form = dict(started_at="2026-12-28T10:00", ended_at="2026-12-28T10:25",
                         blocker="입력값 점검")

    def new_task(self, title):
        return self.member.call(create_task, self.p, title=title, due_date="2026-12-29",
                           priority="높음", expected_min=30)

    def logs(self):
        return self.member.call(read_executions, self.p, self.t)[1]

    def add(self, **delta):
        return self.web.post(self.url+"/add", data={**self.form, **delta})

    def test_01_link(self):
        """할 일에서 실행 기록으로 이동하고 검색 조건을 유지한다."""
        result = self.web.get(self.base + "?q=DB")
        self.assertEqual(result.status_code, 200)
        body = self.web.get(self.base).get_data(as_text=True)
        self.assertIn('href="'+self.url+'"', body)
        html = self.web.get(self.url+"?q=abc").get_data(as_text=True)
        self.assertIn("아직 저장된 실행 기록이 없습니다.", html)
        self.assertIn("임시 할 일", html)
        self.assertIn(self.base + "?q=abc#task-", html)

    def test_02_fields(self):
        """시작, 종료, 실제 분, 막힘 사유와 할 일 ID를 저장한다."""
        self.assertEqual(self.add().status_code, 303)
        row, = self.logs()
        self.assertEqual(row["task_id"], self.t)
        self.assertEqual(row["started_at"], "2026-12-28T10:00:00+09:00")
        self.assertEqual(row["ended_at"], "2026-12-28T10:25:00+09:00")
        self.assertEqual((row["actual_min"], row["blocker"]), (25, "입력값 점검"))
        for _ in range(2):
            body = self.web.get(self.url).get_data(as_text=True)
            self.assertIn("25분", body)
            self.assertIn("입력값 점검", body)
        self.assertEqual(len(self.logs()), 1)

    def test_03_midnight(self):
        """서울 시간 자정을 넘겨도 실제 분이 정확하다."""
        self.add(started_at="2026-12-28T23:50", ended_at="2026-12-29T00:15", blocker=" ")
        row, = self.logs()
        self.assertEqual((row["actual_min"], row["blocker"]), (25, ""))
        self.assertIn("막힘 사유 · 없음", self.web.get(self.url).get_data(as_text=True))

    def test_04_time_validation(self):
        """빈 값, 잘못된 날짜, 역순, 동일 시각을 거부한다."""
        for stop in ("", "2026-02-30T12:30", "2026-12-28T09:40", "2026-12-28T10:00"):
            self.assertEqual(self.add(ended_at=stop).status_code, 400)
        self.assertEqual(self.logs(), [])

    def test_05_preserve(self):
        """실행을 추가해도 계획 버전, 예상 시간, 완료 상태가 그대로다."""
        before = (storage.read_plans(self.member.uid), self.member.call(list_tasks, self.p))
        self.add()
        self.add(started_at="2026-12-28T11:00", ended_at="2026-12-28T11:15")
        self.assertEqual(before, (storage.read_plans(self.member.uid), self.member.call(list_tasks, self.p)))
        self.assertEqual(self.member.call(review_totals, self.p), dict(
            planned=1, completed=0, expected_min=30, actual_min=40))

    def test_06_double_completion(self):
        """연속 완료 요청 두 번에도 완료 행과 집계가 각각 한 번만 증가한다."""
        self.add()
        self.add(started_at="2026-12-28T11:00", ended_at="2026-12-28T11:15")
        def snapshot():
            with closing(storage.connect()) as db:
                n = db.execute("SELECT COUNT(*) FROM task_completions WHERE task_id=?",
                               (self.t,)).fetchone()[0]
            return (n, self.member.call(review_totals, self.p)["completed"])
        stats = [snapshot()]
        for _ in range(2):
            r = self.web.post(f"{self.base}/{self.t}/complete")
            self.assertEqual(r.status_code, 303)
            stats.append(snapshot())
        self.assertEqual(stats, [(0, 0), (1, 1), (1, 1)])
        self.assertIn("완료 목록 · 1 / 1건", self.web.get(self.url).get_data(as_text=True))
        self.assertEqual(self.member.call(review_totals, self.p)["actual_min"], 40)
        print("\n[임시 DB] (완료 행, 회고 완료 수) 요청 전 / 1회 / 2회", stats, flush=True)

    def test_07_reopen(self):
        """완료를 취소하면 집계는 돌아가고 실행 기록은 남는다."""
        self.add()
        self.member.call(set_completed, self.p, self.t, True)
        self.member.call(set_completed, self.p, self.t, False)
        self.assertEqual(self.member.call(review_totals, self.p)["completed"], 0)
        self.assertEqual(len(self.logs()), 1)

    def test_08_same_interval(self):
        """동일 구간의 재전송 및 동시 저장은 한 번만 반영한다."""
        def submit():
            return self.member.call(save_execution, self.p, self.t, **self.form)
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = [pool.submit(submit) for _ in range(2)]
            self.assertEqual(sorted(job.result() for job in replies), ["same", "saved"])
        self.assertEqual(self.add().status_code, 303)
        self.assertEqual(self.add(blocker="다른 사유").status_code, 400)
        self.assertEqual(len(self.logs()), 1)

    def test_09_edit(self):
        """실행 시각을 정정하면 같은 기록에서 실제 시간을 재계산한다."""
        self.add()
        first, = self.logs()
        r = self.web.post(self.url + f"/{first['id']}/edit",
                          data={**self.form, "ended_at":"2026-12-28T10:45"})
        self.assertEqual(r.status_code, 303)
        last, = self.logs()
        self.assertEqual((last["id"], last["actual_min"]), (first["id"], 45))

    def test_10_boundaries(self):
        """다른 계획이나 다른 할 일의 기록에 잘못 연결하지 않는다."""
        self.add()
        other_url = f"/plans/{self.other}/tasks/{self.t}/logs"
        self.assertEqual(self.web.get(other_url).status_code, 404)
        self.assertEqual(self.web.post(other_url+"/add", data=self.form).status_code, 404)
        other_t = self.new_task("두 번째 작업")
        wrong = f"{self.base}/{other_t}/logs/{self.logs()[0]['id']}/edit"
        self.assertEqual(self.web.post(wrong, data=self.form).status_code, 404)
        self.assertEqual(self.member.call(review_totals, self.other)["actual_min"], 0)

    def test_11_deleted(self):
        """삭제한 할 일은 목록과 집계에서 제외하고 원래 기록은 보존한다."""
        self.add()
        self.member.call(set_completed, self.p, self.t, True)
        self.member.call(delete_task, self.p, self.t)
        self.assertEqual(self.web.get(self.url).status_code, 404)
        self.assertEqual(self.add().status_code, 404)
        self.assertEqual(self.member.call(review_totals, self.p), dict(
            planned=0, completed=0, expected_min=0, actual_min=0))
        with closing(storage.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM execution_logs").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_12_text(self):
        """막힘 사유의 HTML 문자가 텍스트로 출력된다."""
        message = "<script>test</script>"
        self.add(blocker=message)
        html = self.web.get(self.url).get_data(as_text=True)
        self.assertNotIn(message, html)
        self.assertIn("&lt;script&gt;test&lt;/script&gt;", html)


if __name__ == "__main__":
    main(verbosity=2)

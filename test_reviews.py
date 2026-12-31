"""카드 4. 각 검사마다 임시 DB로 계획부터 회고 반영까지 검증한다."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

import storage
from legacy_member import Member
from app import app
from execution_store import review_totals, save_execution
from review_store import create_next_plan, read_review, save_review
from task_store import create_task, delete_task, set_completed


class ReviewTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "card4.sqlite3"
        for ctx in (patch.object(storage, "DB", path), patch.dict(app.config, TESTING=True)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.assertEqual(path, storage.DB)
        with closing(storage.connect()) as db:
            db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
        self.member = Member(self, Path(tmp.name))
        self.web = self.member
        today = datetime.now(storage.SEOUL).date()
        self.a, self.b, self.c = [(today + timedelta(days=x)).isoformat() for x in (-1, 0, 1)]
        data = ("임시 계획", self.a, self.c, "높음", "테스트")
        self.pid = storage.save_plan(0, 0, (*data, 180), user_id=self.member.uid)
        storage.save_plan(self.pid, 1, (*data, 200), user_id=self.member.uid)
        self.other = storage.save_plan(0, 0, (*data, 40), user_id=self.member.uid)
        self.url = f"/plans/{self.pid}/review"
        self.note = "다음 작업에는 검증 시간을 따로 배정한다."
        self.form = dict(title="다음 계획", start_date=self.c, end_date=self.c,
                         priority="보통", success_rule="재확인", expected_min="45", revision="1")

    def add(self, title, day, minutes=30, pid=None):
        return self.member.call(create_task, pid or self.pid, title=title, due_date=day,
                           expected_min=minutes, priority="높음")

    def log(self, tid, hour, minutes, reason="", pid=None):
        self.member.call(save_execution, pid or self.pid, tid, f"{self.b}T{hour:02d}:00",
                       f"{self.b}T{hour:02d}:{minutes:02d}", reason)

    def page(self, path=None, **query):
        result = self.web.get(path or self.url, query_string=query)
        self.assertEqual(result.status_code, 200)
        return result.get_data(as_text=True)

    def totals(self):
        return self.member.call(read_review, self.pid)["totals"]

    def save(self, revision=0, note=None):
        return self.web.post(self.url + "/save",
                             data=dict(revision=revision, improvement=self.note if note is None else note))

    def apply(self, **changes):
        return self.web.post(self.url + "/next", data={**self.form, **changes})

    def test_01_empty(self):
        """대상 할 일이 없으면 계획 자체의 예상 분과 관계없이 일곱 값이 0이다."""
        totals = self.totals()
        self.assertEqual(len(totals), 7)
        self.assertEqual(set(totals.values()), {0})
        self.assertIn("근거 기록이 없습니다", self.page())

    def test_02_plan(self):
        """계획 버전, 다른 계획과 삭제한 작업의 실행은 집계하지 않는다."""
        self.add("대상", self.b)
        deleted = self.add("삭제", self.b)
        self.log(deleted, 9, 10, "사유")
        self.member.call(delete_task, self.pid, deleted)
        other = self.add("다른 계획 작업", self.a, pid=self.other)
        self.log(other, 9, 15, "제외", self.other)
        self.assertEqual(self.totals(), dict(planned=1, completed=0, late=0, blocked=0,
                                             expected_min=30, actual_min=0, delta=-30))
        self.assertNotIn("다른 계획 작업", self.page(metric="planned"))

    def test_03_today(self):
        """서울 어제 미완료만 지연이다. 오늘과 내일 마감은 제외한다."""
        self.add("어제 작업", self.a)
        self.add("오늘 작업", self.b)
        self.add("내일 작업", self.c)
        page = self.page(metric="late")
        self.assertIn("지연 수 근거 · 1건", page)
        self.assertIn("어제 작업", page)
        self.assertNotIn("오늘 작업", page)
        self.assertNotIn("내일 작업", page)

    def test_04_completion(self):
        """완료를 두 번 보내도 1건이고 취소하면 지연 상태로 돌아온다."""
        tid = self.add("완료 확인", self.a)
        url = f"/plans/{self.pid}/tasks/{tid}"
        for action, done in (("complete", 1), ("complete", 1), ("reopen", 0)):
            self.assertEqual(self.web.post(url + "/" + action).status_code, 303)
            t = self.totals()
            self.assertEqual((t["completed"], t["late"]), (done, 1-done))
            self.assertIn(f"완료 수 근거 · {done}건", self.page(metric="completed"))

    def test_05_blockers(self):
        """사유 두 개가 있어도 막힌 할 일 한 건이다. 공백은 제외한다."""
        tid = self.add("막힘", self.a)
        self.log(tid, 9, 10, "확인 A")
        self.log(tid, 10, 20, "확인 B")
        self.log(tid, 11, 20)
        self.log(self.add("문제없음", self.b), 12, 15, "  ")
        page = self.page(metric="blocked")
        for text in ("막힘 수 근거 · 1건", "확인 A", "확인 B"):
            self.assertIn(text, page)
        self.assertNotIn("문제없음", page)
        self.assertNotIn("#log-3", page)

    def test_06_minutes(self):
        """여러 구간의 시간만 더하고 완료 수와 예상은 한 번씩만 센다."""
        tid = self.add("두 구간", self.b)
        self.log(tid, 9, 35)
        self.log(tid, 10, 25)
        self.member.call(set_completed, self.pid, tid, True)
        self.add("미실행", self.c, 15)
        totals = self.totals()
        self.assertEqual(totals, dict(planned=2, completed=1, late=0, blocked=0,
                                      expected_min=45, actual_min=60, delta=15))
        for key, value in self.member.call(review_totals, self.pid).items():
            self.assertEqual(totals[key], value)
        self.assertIn("+15분", self.page(metric="delta"))
        self.assertNotIn("미실행", self.page(metric="actual_min"))
        self.assertIn("미실행", self.page(metric="delta"))

    def test_07_period(self):
        """양쪽 경계를 포함한 마감일 기준이며 실행일이 달라도 합계에 들어간다."""
        self.log(self.add("앞", self.a), 10, 40)
        self.add("뒤", self.b)
        self.add("제외", self.c)
        t = self.member.call(read_review, self.pid, self.a, self.a)["totals"]
        self.assertEqual((t["planned"], t["actual_min"]), (1, 40))
        self.assertEqual(self.member.call(read_review, self.pid, self.a, self.b)["totals"]["planned"], 2)
        self.assertEqual(self.member.call(read_review, self.pid, self.c)["totals"]["planned"], 1)
        self.assertEqual(self.member.call(read_review, self.pid, end=self.a)["totals"]["planned"], 1)
        for q in (dict(start=self.c, end=self.a), dict(start="2026-02-30")):
            self.assertEqual(self.web.get(self.url, query_string=q).status_code, 400)

    def test_08_links(self):
        """일곱 집계 링크, 선택한 기간과 개별 할 일 및 실행 기록 링크를 확인한다."""
        tid = self.add("근거", self.b)
        self.log(tid, 10, 15, "확인")
        self.assertIn(self.url, self.page("/"))
        self.assertIn(self.url, self.page(f"/plans/{self.pid}/tasks"))
        page = self.page(start=self.a, end=self.c)
        self.assertEqual(page.count('data-metric="'), 7)
        for key in self.totals():
            self.assertIn(f"metric={key}&amp;start={self.a}&amp;end={self.c}#evidence", page)
            self.assertIn('id="evidence"', self.page(metric=key, start=self.a, end=self.c))
        self.assertIn(f"/tasks#task-{tid}", page)
        self.assertIn(f"/tasks/{tid}/logs#log-1", page)
        self.assertNotIn('name="improvement"', page)

    def test_09_snapshot(self):
        """새로고침 후 회고가 남는다. 나중에 실행해도 저장 당시 수치는 유지된다."""
        tid = self.add("대상", self.b)
        self.assertEqual(self.save().status_code, 303)
        self.log(tid, 10, 25)
        for _ in range(2):
            self.assertIn(self.note, self.page())
        data = self.member.call(read_review, self.pid)
        self.assertEqual(data["review"]["snapshot"]["actual_min"], 0)
        self.assertEqual(data["totals"]["actual_min"], 25)
        self.assertEqual(data["review"]["snapshot"]["plan_version"], 2)

    def test_10_input(self):
        """빈 개선점, 여러 줄, 길이 초과를 막고 오래된 창의 수정을 거부한다."""
        for note in ("   ", "A\nB", "가"*201):
            self.assertEqual(self.save(note=note).status_code, 400)
        self.save()
        self.assertEqual(self.save(1, "수정한 내용").status_code, 303)
        self.assertEqual(self.save(1, "과거").status_code, 409)
        self.assertEqual(self.apply().status_code, 409)
        self.assertIn("수정한 내용", self.page())
        self.assertEqual(len(storage.read_plans(self.member.uid)), 2)

    def test_11_apply(self):
        """다음 계획과 원본 회고를 연결한다. 기존 계획의 두 버전은 보존한다."""
        before = storage.read_plans(self.member.uid)
        self.save()
        response = self.apply()
        self.assertEqual(response.status_code, 303)
        pid = self.member.call(read_review, self.pid)["review"]["next_plan_id"]
        self.assertEqual(response.location, f"/plans/{pid}/tasks")
        plans = storage.read_plans(self.member.uid)
        self.assertEqual(plans[1:], before)
        self.assertEqual(plans[0][0]["expected_min"], 45)
        self.assertIn("반영한 개선점", self.page("/"))
        self.assertIn(self.note, self.page(response.location))
        self.assertIn(self.url + "#improve", self.page(response.location))
        self.assertEqual(self.save(1, "덮어쓰기").status_code, 409)

    def test_12_retry(self):
        """두 DB 연결에서 동시에 등록해도 새 계획 번호가 하나다."""
        self.member.call(save_review, self.pid, 0, self.note)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.member.call, create_next_plan, self.pid, 1, self.form) for _ in range(2)]
            ids = [job.result() for job in jobs]
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(self.apply().location, f"/plans/{ids[0]}/tasks")
        self.assertEqual(len(storage.read_plans(self.member.uid)), 3)

    def test_13_bad_plan(self):
        """회고를 먼저 저장하고, 잘못된 계획을 제출해도 새 행이 생기지 않는다."""
        self.assertEqual(self.apply().status_code, 409)
        self.save()
        for bad in (dict(priority="기타"), dict(start_date=""), dict(end_date=self.a),
                    dict(expected_min="0"), dict(title=" "), dict(success_rule="")):
            self.assertEqual(self.apply(**bad).status_code, 400)
        self.assertEqual(len(storage.read_plans(self.member.uid)), 2)
        self.assertIsNone(self.member.call(read_review, self.pid)["review"]["next_plan_id"])

    def test_14_rollback(self):
        """연결 도중 오류가 생기면 새 계획과 첫 버전도 함께 취소한다."""
        self.save()
        before = storage.read_plans(self.member.uid)
        with closing(storage.connect()) as db:
            db.execute("""CREATE TRIGGER fail_link BEFORE UPDATE OF next_plan_id ON reviews
                          BEGIN SELECT RAISE(ABORT, 'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.member.call(create_next_plan, self.pid, 1, self.form)
        self.assertEqual(storage.read_plans(self.member.uid), before)
        self.assertIsNone(self.member.call(read_review, self.pid)["review"]["next_plan_id"])

    def test_15_escape(self):
        """이름, 막힘 사유, 개선점, 다음 계획명에 입력한 HTML은 텍스트로 표시한다."""
        tag = "<script>test()</script>"
        self.log(self.add(tag, self.b), 11, 20, tag)
        self.save(note=tag)
        response = self.apply(title=tag)
        for path in (self.url, response.location, "/"):
            html = self.page(path)
            self.assertNotIn(tag, html)
            self.assertIn("&lt;script&gt;", html)

    def test_16_boundaries(self):
        """잘못된 번호, 임의의 지표와 주소창에서의 저장 요청을 거부한다."""
        for path in ("/plans/0/review", "/plans/888/review",
                     "/plans/999999999999999999999/review", self.url + "?metric=bad"):
            self.assertEqual(self.web.get(path).status_code, 404)
        for path in ("/save", "/next"):
            self.assertEqual(self.web.get(self.url+path).status_code, 405)
            response = self.web.post(self.url+path, headers={"Sec-Fetch-Site": "cross-site"})
            self.assertEqual(response.status_code, 403)
        self.assertIsNone(self.member.call(read_review, self.pid)["review"])


if __name__ == "__main__":
    main()

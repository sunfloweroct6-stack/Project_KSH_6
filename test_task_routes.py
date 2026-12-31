"""Flask 요청 검증. 기존 DB 경로를 임시 파일로 바꾼 뒤에만 요청한다."""
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import storage
from legacy_member import Member
from app import app
from task_store import list_tasks


class TaskWebTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db_path = Path(temp.name) / "web_test.sqlite3"
        stub = patch.object(storage, "DB", db_path)
        stub.start()
        self.addCleanup(stub.stop)
        self.assertEqual(storage.DB, db_path)
        cfg = patch.dict(app.config, TESTING=True)
        cfg.start()
        self.addCleanup(cfg.stop)
        with closing(storage.connect()) as db:
            sql = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
            db.executescript(sql)
        today = datetime.now(storage.SEOUL).date()
        self.today = today.isoformat()
        self.early = (today - timedelta(days=1)).isoformat()
        self.late = (today + timedelta(days=1)).isoformat()
        self.member = Member(self, Path(temp.name))
        self.client = self.member
        data = ("테스트 계획", self.early, self.late, "높음", "검증")
        self.pid = storage.save_plan(0, 0, (*data, 180), user_id=self.member.uid)
        storage.save_plan(self.pid, 1, ("수정한 계획명", *data[1:], 200), user_id=self.member.uid)
        self.other = storage.save_plan(0, 0, ("다른 계획", *data[1:], 90), user_id=self.member.uid)
        self.base = f"/plans/{self.pid}/tasks"
        self.form = dict(title="자료 확인", tags="기초, DB", expected_min="30",
                         due_date=self.today, priority="보통")

    def add(self, **changes):
        response = self.client.post(self.base + "/add", data={**self.form, **changes})
        self.assertEqual(response.status_code, 303)
        return max(row["id"] for row in self.member.call(list_tasks, self.pid))

    def page(self, **params):
        response = self.client.get(self.base, query_string=params)
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def test_01_home(self):
        """기존 화면과 계획별 링크, 빈 목록을 확인한다."""
        body = self.client.get("/").get_data(as_text=True)
        self.assertIn("계획 등록", body)
        self.assertIn("로그인한 회원 본인의 기록만", body)
        self.assertIn('href="' + self.base + '"', body)
        self.assertIn('href="/plans/2/tasks"', body)
        self.assertIn("아직 등록한 할 일이 없습니다.", self.page())
        self.assertIn("수정한 계획명", self.page())

    def test_02_add_and_reload(self):
        """추가 후 두 번 조회해도 같은 할 일 한 건만 남는다."""
        self.add()
        for _ in range(2):
            page = self.page()
            self.assertIn("자료 확인", page)
            self.assertIn("예상 30분", page)
            self.assertIn("#DB", page)
        self.assertEqual(len(self.member.call(list_tasks, self.pid)), 1)

    def test_03_edit(self):
        """같은 ID의 내용만 수정하고 계획 이력은 보존한다."""
        before = storage.read_plans(self.member.uid)
        tid = self.add()
        data = {**self.form, "title": "수정한 작업", "expected_min": "50"}
        r = self.client.post(f"{self.base}/{tid}/edit", data=data)
        self.assertEqual(r.status_code, 303)
        self.assertIn("수정한 작업", self.page())
        row, = self.member.call(list_tasks, self.pid)
        self.assertEqual((row["id"], row["expected_min"]), (tid, 50))
        self.assertEqual(storage.read_plans(self.member.uid), before)

    def test_04_complete_and_reopen(self):
        """두 번 완료해도 완료는 한 건이고, 취소하면 진행 중이다."""
        tid = self.add()
        for _ in range(2):
            r = self.client.post(f"{self.base}/{tid}/complete")
            self.assertEqual(r.status_code, 303)
        self.assertIn("1 / 1건", self.page())
        self.assertIn("완료 취소", self.page())
        self.assertEqual(self.client.post(f"{self.base}/{tid}/reopen").status_code, 303)
        self.assertIn("0 / 1건", self.page())

    def test_05_delete(self):
        """명시적으로 확인한 할 일만 삭제하고 다시 완료할 수 없다."""
        tid = self.add()
        url = f"{self.base}/{tid}/delete"
        self.assertEqual(self.client.post(url).status_code, 400)
        self.assertEqual(len(self.member.call(list_tasks, self.pid)), 1)
        self.assertEqual(self.client.post(url, data={"confirm": "yes"}).status_code, 303)
        self.assertNotIn("자료 확인", self.page())
        self.assertEqual(self.client.post(f"{self.base}/{tid}/complete").status_code, 404)

    def test_06_invalid(self):
        """잘못된 입력을 거부하고 입력했던 제목을 화면에 남긴다."""
        data = {**self.form, "expected_min": "0"}
        r = self.client.post(self.base + "/add", data=data)
        self.assertEqual(r.status_code, 400)
        self.assertIn("자료 확인", r.get_data(as_text=True))
        self.assertEqual(self.member.call(list_tasks, self.pid), [])

    def test_07_plan_boundaries(self):
        """잘못된 계획 번호, 변경용 GET, 다른 계획의 요청을 거부한다."""
        tid = self.add()
        self.assertEqual(self.client.get("/plans/999/tasks").status_code, 404)
        self.assertEqual(self.client.get(f"{self.base}/{tid}/complete").status_code, 405)
        r = self.client.post(f"/plans/{self.other}/tasks/{tid}/complete")
        self.assertEqual(r.status_code, 404)
        self.assertFalse(self.member.call(list_tasks, self.pid)[0]["is_done"])
        self.assertNotIn("자료 확인", self.client.get(f"/plans/{self.other}/tasks").get_data(as_text=True))

    def test_08_escape(self):
        """제목과 태그, 검색어의 특수문자를 HTML 텍스트로 표시한다."""
        text = "<script>test</script>"
        self.add(title=text, tags=text)
        body = self.page(q=text)
        self.assertNotIn(text, body)
        self.assertIn("&lt;script&gt;test&lt;/script&gt;", body)
        self.assertIn('id="task-1"', body)

    def test_09_search(self):
        """제목·태그 검색과 우선순위 필터, 결과 없음 표시를 확인한다."""
        self.add(title="첫 작업", tags="SQL", priority="높음")
        self.add(title="둘째 작업", tags="SQL", priority="보통")
        page = self.page(q="sql", priority="높음")
        self.assertIn("첫 작업", page)
        self.assertNotIn("둘째 작업", page)
        self.assertNotIn("첫 작업", self.page(q="둘째"))
        self.assertIn("검색 조건에 맞는 할 일이 없습니다.", self.page(q="해당없음"))

    def test_10_status(self):
        """서울 기준 어제 마감인 미완료만 지연이며 완료와 구분한다."""
        tid = self.add(title="어제 항목", due_date=self.early)
        self.add(title="오늘 항목")
        self.assertIn("어제 항목", self.page(state="late"))
        self.assertNotIn("오늘 항목", self.page(state="late"))
        self.client.post(f"{self.base}/{tid}/complete")
        self.assertNotIn("어제 항목", self.page(state="late"))
        self.assertIn("어제 항목", self.page(state="done"))
        self.assertNotIn("어제 항목", self.page(state="open"))

    def test_11_order(self):
        """정렬 기준 네 가지와 동점일 때 번호 순서를 확인한다."""
        self.add(title="A항목", due_date=self.late, priority="높음", expected_min=50)
        self.add(title="B항목", due_date=self.today, priority="낮음", expected_min=10)
        self.add(title="C항목", due_date=self.today, priority="높음", expected_min=20)
        for key, order in [("due", "BCA"), ("priority", "ACB"),
                           ("minutes", "BCA"), ("recent", "CBA")]:
            with self.subTest(sort=key):
                html = self.page(sort=key)
                positions = [html.index(char + "항목") for char in order]
                self.assertEqual(positions, sorted(positions))

    def test_12_keep_query(self):
        """상태 변경 후에도 사용자가 선택한 검색과 정렬 조건이 남는다."""
        tid = self.add()
        url = f"{self.base}/{tid}/complete?q=db&sort=minutes"
        r = self.client.post(url, follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.request.args.get("q"), "db")
        self.assertEqual(r.request.args.get("sort"), "minutes")
        self.assertIn("완료 취소", r.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)

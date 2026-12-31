"""실제 폼의 링크와 제출 주소를 따라간다. 모든 수정·삭제는 별도 임시 DB에서만 실행한다."""
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
import storage
from legacy_member import Member
from app import app
from diary_export import read_export
from execution_store import read_executions, save_execution
from review_store import read_review, save_review, create_next_plan
from task_store import create_task, set_completed, delete_task


class Form(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.html = response.get_data(as_text=True)
        self.actions = []
        self.fields = {}
        self.links = []
        self.feed(self.html)
        self.actions = [url for url in self.actions if url != "/logout"]

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self.links.append(attrs["href"])
        if tag == "form":
            self.actions.append(attrs["action"])
        if tag == "input" and "name" in attrs and attrs.get("type") != "checkbox":
            self.fields[attrs["name"]] = attrs.get("value", "")


class LogChangeTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name)/"test.sqlite3"
        for ctx in (patch.object(storage, "DB", path), patch.dict(app.config, TESTING=True)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.assertEqual(storage.DB, path)
        with closing(storage.connect()) as db:
            db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
        self.member = Member(self, Path(tmp.name))
        self.web = self.member
        self.pid = storage.save_plan(0, 0, ("계획", "2026-12-28", "2026-12-30", "보통", "완료", 60), user_id=self.member.uid)
        self.tid = self.new_task("첫 작업")
        self.base = f"/plans/{self.pid}/tasks/{self.tid}/logs"
        self.start = "2026-12-28T14:24"
        self.end = "2026-12-28T15:24"
        self.member.call(save_execution, self.pid, self.tid, self.start, self.end, "처음 사유")
        self.id = self.logs()[0]["id"]
        self.item = f"{self.base}/{self.id}"

    def logs(self):
        return self.member.call(read_executions, self.pid, self.tid)[1]

    def new_task(self, title):
        return self.member.call(create_task, self.pid, title=title, due_date="2026-12-29",
                           priority="높음", expected_min=60)

    def form(self, kind, query=""):
        root = Form(self.web.get(self.base + query))
        href, = [h for h in root.links if h.startswith(self.item+"/"+kind)]
        response = self.web.get(href)
        self.assertEqual(response.status_code, 200)
        f = Form(response)
        self.assertEqual(len(f.actions), 1)
        self.assertTrue(f.fields["csrf_token"])
        self.assertTrue(f.fields["stamp"])
        return f

    def send(self, form, **data):
        return self.web.post(form.actions[0], data={**form.fields, **data})

    def test_01_edit_link(self):
        """별도 수정 폼에 기존 시각과 막힘 사유가 표시되고 동일 번호로 저장된다."""
        f = self.form("edit", "?q=DB&sort=minutes")
        self.assertIn("처음 사유", f.html)
        self.assertEqual(f.fields["started_at"], self.start)
        self.assertEqual(f.fields["ended_at"], self.end)
        self.assertNotIn("실행 기록 추가", f.html)
        self.assertIn(self.item+"/edit?", f.actions[0])
        r = self.send(f, ended_at="2026-12-28T14:54", blocker="고침")
        self.assertEqual(r.status_code, 303)
        self.assertIn("q=DB", r.location)
        self.assertIn("#log-", r.location)
        for _ in range(2):
            page = self.web.get(r.location)
            self.assertIn("고침", page.get_data(as_text=True))
            self.assertIn("no-store", page.headers["Cache-Control"])
        row, = self.logs()
        self.assertEqual((row["id"], row["actual_min"], row["blocker"]), (self.id, 30, "고침"))

    def test_02_seconds(self):
        """00초로 보낸 시각도 받고 자정 통과를 계산한다. 실제 초를 몰래 버리지 않는다."""
        f = self.form("edit")
        r = self.send(f, started_at="2026-12-28T23:50:00", ended_at="2026-12-29T00:20:00.000")
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.logs()[0]["actual_min"], 30)
        r = self.send(self.form("edit"), ended_at="2026-12-29T00:21:10")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.logs()[0]["actual_min"], 30)

    def test_03_invalid(self):
        """종료가 이른 경우 해당 수정 폼과 입력값을 표시하고 원본을 보존한다."""
        before = self.logs()
        r = self.send(self.form("edit"), ended_at=self.start, blocker="다시 작성")
        self.assertEqual(r.status_code, 400)
        self.assertIn("다시 작성", Form(r).html)
        self.assertIn("종료 시각", Form(r).html)
        self.assertEqual(self.logs(), before)

    def test_04_duplicate(self):
        """같은 할 일의 기존 구간과 겹치는 동일 시각이면 두 기록을 모두 유지한다."""
        self.member.call(save_execution, self.pid, self.tid, "2026-12-28T16:00", "2026-12-28T16:40")
        before = self.logs()
        r = self.send(self.form("edit"), started_at="2026-12-28T16:00", ended_at="2026-12-28T16:40")
        self.assertEqual(r.status_code, 400)
        self.assertIn("시작·종료 시각이 같습니다", Form(r).html)
        self.assertEqual(before, self.logs())

    def test_05_blocker(self):
        """사유만 수정해도 막힘 수가 바뀐다. 변경이 없으면 별도로 안내한다."""
        r = self.send(self.form("edit"), blocker="처음 사유")
        self.assertIn("notice=unchanged", r.location)
        r = self.send(self.form("edit"), blocker="")
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.member.call(read_review, self.pid)["totals"]["blocked"], 0)
        self.assertEqual(self.logs()[0]["actual_min"], 60)

    def test_06_confirmation(self):
        """확인 화면, 취소 링크, 확인 없는 제출로는 기록이 삭제되지 않는다."""
        before = self.logs()
        f = self.form("confirm-delete")
        self.assertIn("60분에서 0분", f.html)
        self.assertIn(self.base + f"#log-{self.id}", f.links)
        self.assertEqual(self.web.get(f.actions[0]).status_code, 405)
        self.assertEqual(self.send(f).status_code, 400)
        self.assertEqual(self.web.post(f.actions[0],data={"confirm":"yes"}).status_code, 400)
        self.assertEqual(self.web.post(f.actions[0],data={**f.fields,"confirm":"yes"},
                                       headers={"Sec-Fetch-Site":"cross-site"}).status_code, 403)
        self.assertEqual(before, self.logs())

    def test_07_only_one(self):
        """완료한 할 일에서도 선택한 실행 한 건만 지우고 이전 계획과 완료 행은 유지한다."""
        self.member.call(save_execution, self.pid, self.tid, "2026-12-28T18:00", "2026-12-28T18:15")
        self.member.call(set_completed, self.pid, self.tid, True)
        before = self.member.call(read_export)["tables"]
        f = self.form("confirm-delete", "?q=DB")
        r = self.send(f, confirm="yes")
        self.assertEqual(r.status_code, 303)
        self.assertIn("q=DB", r.location)
        self.assertIn("삭제했습니다", Form(self.web.get(r.location)).html)
        self.assertEqual(self.send(f, confirm="yes").status_code, 404)
        after = self.member.call(read_export)["tables"]
        for k in ("plans", "plan_versions", "tasks", "task_completions"):
            self.assertEqual(after[k], before[k])
        row, = self.logs()
        self.assertNotEqual(row["id"], self.id)
        self.assertEqual(self.member.call(read_review, self.pid)["totals"]["actual_min"], 15)

    def test_08_stale(self):
        """오래된 수정 화면이나 삭제 확인 창에서는 방금 바꾼 값을 덮어쓸 수 없다."""
        edit = self.form("edit")
        remove = self.form("confirm-delete")
        self.send(edit, blocker="최신")
        self.assertEqual(self.send(edit, blocker="이전").status_code, 409)
        self.assertEqual(self.send(remove, confirm="yes").status_code, 409)
        stale = self.send(edit, ended_at=self.start, blocker="이전")
        self.assertEqual(stale.status_code, 409)
        self.assertIn("최신", Form(stale).html)
        self.assertEqual(self.logs()[0]["blocker"], "최신")

    def test_09_boundaries(self):
        """다른 계획이나 다른 할 일을 쓰는 경로로는 조회·수정·삭제할 수 없다."""
        f = self.form("confirm-delete")
        for item in (self.item.replace("/plans/1/", "/plans/99/"),
                     self.item.replace("/tasks/1/", f"/tasks/{self.new_task('다른 작업')}/")):
            self.assertEqual(self.web.get(item+"/edit").status_code, 404)
            self.assertEqual(self.web.get(item+"/confirm-delete").status_code, 404)
            self.assertEqual(self.web.post(item+"/delete", data={**f.fields, "confirm":"yes"}).status_code, 404)
        self.assertEqual(len(self.logs()), 1)
        self.member.call(delete_task, self.pid, self.tid)
        self.assertEqual(self.send(f, confirm="yes").status_code, 404)

    def test_10_totals(self):
        """실행 수정·삭제 후 현재 집계와 내보내기는 갱신하고 과거 회고 및 다음 계획은 유지한다."""
        self.member.call(save_review, self.pid, 0, "작업 계획을 나눠 본다.")
        nxt = self.member.call(create_next_plan, self.pid, 1, dict(title="다음", start_date="2026-12-31",
            end_date="2026-12-31", priority="높음", expected_min="20", success_rule="확인"))
        self.send(self.form("edit"), ended_at="2026-12-28T15:04", blocker="수정한 사유")
        review = self.member.call(read_review, self.pid)
        self.assertEqual(review["totals"]["actual_min"], 40)
        self.assertEqual(review["review"]["snapshot"]["actual_min"], 60)
        self.assertEqual(self.web.get("/export.json").get_json()["tables"]["execution_logs"][0]["actual_min"], 40)
        self.send(self.form("confirm-delete"), confirm="yes")
        review = self.member.call(read_review, self.pid)
        self.assertEqual((review["totals"]["actual_min"],review["totals"]["blocked"]), (0,0))
        self.assertEqual(review["review"]["next_plan_id"], nxt)
        self.assertEqual(review["review"]["snapshot"]["actual_min"], 60)
        self.assertEqual(read_export(include_deleted=True)["tables"]["execution_logs"], [])
        self.assertIn("아직 저장된 실행 기록이 없습니다.", Form(self.web.get(self.base)).html)
        print("\n[임시 DB] 현재 실제 분 60 → 40 → 0 / 저장 당시 60분 유지", flush=True)

    def test_11_reuse(self):
        """삭제하고 같은 구간을 다시 입력해도 이전 확인 폼은 새 기록을 삭제할 수 없다."""
        f = self.form("confirm-delete")
        self.send(f, confirm="yes")
        self.member.call(save_execution, self.pid, self.tid, self.start, self.end, "처음 사유")
        self.assertIn(self.send(f, confirm="yes").status_code,(404,409))
        self.assertEqual(len(self.logs()),1)

    def test_12_escape(self):
        """수정값은 실행 내역, 수정 및 삭제 확인 화면에서 HTML 텍스트로만 표시된다."""
        tag = "</textarea><script>test()</script>"
        self.send(self.form("edit"), blocker=tag)
        for f in (Form(self.web.get(self.base)), self.form("edit"), self.form("confirm-delete")):
            self.assertNotIn(tag, f.html)
            self.assertIn("&lt;script&gt;", f.html)


if __name__ == "__main__":
    main()

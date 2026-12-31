"""홈 CSS, 전체 메뉴, 입력과 버전 이력을 별도 임시 DB에서 검사한다."""
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

import storage
from legacy_member import Member
from app import app
from task_store import create_task


class Page(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.html = response.get_data(as_text=True)
        self.styles = []
        self.home = []
        self.forms = []
        self.feed(self.html)
        self.forms = [form for form in self.forms if form[0] == "/plans"]

    def handle_starttag(self, tag, attrs):
        item = dict(attrs)
        if tag == "a" and "home-link" in item.get("class", "").split():
            self.home.append(item.get("href"))
        if tag == "link" and item.get("rel") == "stylesheet":
            self.styles.append(item.get("href"))
        if tag == "form":
            self.forms.append((item["action"], {}))
        if tag in ("input", "select", "textarea") and self.forms and "name" in item:
            self.forms[-1][1][item["name"]] = item.get("value", "")


class HomeUI(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "home.sqlite3"
        for ctx in (patch.object(storage, "DB", path), patch.dict(app.config, TESTING=True)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.assertEqual(path, storage.DB)
        with closing(storage.connect()) as db:
            db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
        self.member = Member(self, Path(tmp.name))
        self.web = self.member
        self.fields = dict(title="임시 검증", start_date="2026-12-28", end_date="2026-12-29",
                           priority="보통", success_rule="목표 확인", expected_min="30")

    def view(self, url="/"):
        response = self.web.get(url)
        self.assertEqual(response.status_code, 200)
        return Page(response)

    def test_01_css(self):
        """첫 화면에서 기존 공통 CSS와 새 CSS가 실제로 응답한다."""
        page = self.view()
        self.assertIn("새 계획 등록", page.html)
        self.assertIn("로그인한 회원 본인의 기록만", page.html)
        self.assertIn("아직 등록한 계획이 없습니다.", page.html)
        for src, rule in (("/static/tasks.css", ".panel"), ("/static/diary.css", ".plan-layout")):
            self.assertIn(src, page.styles)
            with self.web.get(src) as css:
                self.assertEqual((css.status_code, css.mimetype), (200, "text/css"))
                self.assertIn(rule, css.get_data(as_text=True))

    def test_02_navigation(self):
        """홈·할 일·실행·회고의 제목 링크는 선택 항목이나 검색 조건 없이 /로 돌아온다."""
        pid = storage.save_plan(0, 0, ("임시 계획", "2026-12-28", "2026-12-29", "보통", "확인", 30), user_id=self.member.uid)
        tid = self.member.call(create_task, pid, title="점검", due_date="2026-12-29", priority="높음", expected_min=30)
        base = f"/plans/{pid}/tasks"
        for url in ("/", base + "?q=abc", f"{base}/{tid}/logs", f"/plans/{pid}/review?metric=delta"):
            with self.subTest(url=url):
                page = self.view(url)
                self.assertEqual(page.home, ["/"])
                self.assertIn("PLAN / DO / SEE", page.html)
                self.assertIn("/static/diary.css", page.styles)
                self.assertIn('id="new-plan"', self.view(page.home[0]).html)
        self.assertIn(f'/#plan-{pid}', self.view(base).html)
        self.assertIn(base, self.view().html)
        self.assertIn(f'/plans/{pid}/review', self.view().html)

    def test_03_history(self):
        """등록과 수정 폼으로 저장한 두 버전과 계획 번호를 유지한다."""
        (url, fields), = self.view().forms
        self.assertEqual(url, "/plans")
        self.assertTrue(fields["csrf_token"])
        self.assertTrue(set(self.fields) <= set(fields))
        self.assertIn(self.web.post(url, data={**fields, **self.fields}).status_code, (302, 303))
        url, fields = self.view().forms[1]
        self.assertEqual(fields["plan_id"], "1")
        data = {**fields, **self.fields, "title": "수정한 제목", "expected_min": "40"}
        self.assertIn(self.web.post(url, data=data).status_code, (302, 303))
        history, = storage.read_plans(self.member.uid)
        self.assertEqual([(v["version"], v["expected_min"]) for v in history], [(2, 40), (1, 30)])
        home = self.view().html
        for text in ("수정한 제목", "임시 검증", "현재", "최초", 'id="plan-1"'):
            self.assertIn(text, home)

    def test_04_escape(self):
        """제목과 수정 폼의 성공 기준을 HTML 문자로 표시한다."""
        tag = "</textarea><script>test()</script>"
        data = {**self.fields, "title":tag, "success_rule":tag}
        self.web.post("/plans", data=data)
        home = self.view().html
        self.assertIn("&lt;script&gt;", home)
        self.assertNotIn(tag, home)


if __name__ == "__main__":
    main()

"""카드 5. 실제 DB와 분리된 임시 폴더에서 테스트한다."""
import json
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

import storage
from legacy_member import Member
from app import app
from check_card5 import compare, visible
from diary_export import FIELDS, read_export, save_full
from execution_store import save_execution
from review_store import create_next_plan, save_review
from task_store import create_task, delete_task, set_completed


class ExportTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "instance").mkdir()
        db_file = self.root / "instance" / "check.sqlite3"
        for ctx in (patch.object(storage, "DB", db_file), patch.dict(app.config, TESTING=True)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.assertEqual(storage.DB, db_file)
        base = Path(__file__).resolve().parent
        with closing(storage.connect()) as db:
            db.executescript((base / "schema.sql").read_text(encoding="utf-8"))
        self.schema = json.loads((base / "contracts/pds-schema-v2.json").read_text(encoding="utf-8"))
        self.member = Member(self, Path(tmp.name))
        self.web = self.member

    def seed(self, title="계획 검증"):
        args = ("2026-12-28", "2026-12-29", "높음", "이력 확인")
        self.pid = storage.save_plan(0, 0, ("처음", *args, 20), user_id=self.member.uid)
        storage.save_plan(self.pid, 1, (title, *args, 30), user_id=self.member.uid)
        self.tid = self.member.call(create_task, self.pid, title=title, due_date=args[1], priority="보통",
                               expected_min=30, tags="테스트, 한글")
        self.member.call(save_execution, self.pid, self.tid, "2026-12-28T23:50", "2026-12-29T00:15", title)
        self.member.call(set_completed, self.pid, self.tid, True)
        self.member.call(save_review, self.pid, 0, title)
        return self.member.call(create_next_plan, self.pid, 1, dict(
            title="다음", priority="보통", start_date="2026-12-30", end_date="2026-12-31",
            success_rule="다시 확인", expected_min="40"))

    def doc(self, suffix=""):
        result = self.web.get("/export.json" + suffix)
        self.assertEqual(result.status_code, 200)
        return result.get_json()

    def test_01_home(self):
        """첫 화면에 개인정보 안내와 내보내기 링크, 홈 링크가 남는다."""
        page = self.web.get("/").get_data(as_text=True)
        for text in ("로그인한 회원 본인의 기록만", 'href="/export.json"', "JSON 내보내기", "PLAN / DO / SEE"):
            self.assertIn(text, page)

    def test_02_headers(self):
        """다운로드 전용 JSON 응답 형식과 캐시 설정을 확인한다."""
        result = self.web.get("/export.json")
        self.assertEqual(result.mimetype, "application/json")
        self.assertIn("no-store", result.headers["Cache-Control"])
        self.assertEqual(result.headers["X-Content-Type-Options"], "nosniff")
        self.assertRegex(result.headers["Content-Disposition"], r'^attachment; filename="pds-diary-visible-\d+_\d+_\d+\.json"$')
        self.assertEqual(self.web.post("/export.json").status_code, 405)

    def test_03_empty(self):
        """빈 DB는 여섯 개의 빈 목록으로 내보낸다."""
        data = self.doc()
        self.assertEqual(data["tables"], {key: [] for key in FIELDS})
        self.assertEqual(data["scope"], "visible")
        self.assertEqual(data["schema_version"], 2)

    def test_04_connections(self):
        """최초와 수정 계획, 실행 및 완료, 개선점과 다음 계획 번호를 보존한다."""
        next_id = self.seed()
        tables = self.doc()["tables"]
        versions = [p["version"] for p in tables["plan_versions"] if p["plan_id"] == self.pid]
        self.assertEqual(versions, [1, 2])
        self.assertEqual(tables["tasks"][0]["plan_id"], self.pid)
        for key in ("task_completions", "execution_logs"):
            self.assertEqual(tables[key][0]["task_id"], self.tid)
        row, = tables["reviews"]
        self.assertEqual((row["plan_id"], row["next_plan_id"]), (self.pid, next_id))
        self.assertEqual(json.loads(row["snapshot_json"])["actual_min"], 25)

    def test_05_deleted(self):
        """웹에서는 삭제 항목을 제외하고 로컬 전체 파일에는 연결된 기록을 보존한다."""
        self.seed()
        deleted = self.member.call(create_task, self.pid, title="삭제 대상", due_date="2026-12-29",
                              priority="보통", expected_min=10)
        self.member.call(save_execution, self.pid, deleted, "2026-12-29T14:00", "2026-12-29T14:05", "이전 내용")
        self.member.call(delete_task, self.pid, deleted)
        data = self.doc("?scope=full&include_deleted=1")
        self.assertEqual(data["scope"], "visible")
        self.assertEqual(len(data["tables"]["tasks"]), 1)
        self.assertEqual(len(data["tables"]["execution_logs"]), 1)
        full = json.loads(save_full().read_bytes())["tables"]
        self.assertTrue(full["tasks"][1]["deleted_at"])
        self.assertEqual(full["execution_logs"][1]["task_id"], deleted)
        compare(data, visible(full), "visible")

    def test_06_file(self):
        """전체 파일을 다시 열면 원본 여섯 테이블과 열, 값, 행 수가 일치한다."""
        self.seed()
        path = save_full()
        self.assertEqual(path.parent, self.root/"exports")
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        with closing(storage.connect()) as db:
            rows = {k: [dict(r) for r in db.execute(f"SELECT {', '.join(FIELDS[k].split())} FROM {k} ORDER BY 1, 2")]
                    for k in FIELDS}
        compare(json.loads(path.read_bytes()), rows, "full")
        self.assertIn("한글", path.read_text(encoding="utf-8"))

    def test_07_persistence(self):
        """연결을 새로 열고 화면을 재조회해도 저장된 전체 데이터가 같다."""
        self.seed()
        before = self.doc()
        for _ in range(2):
            with self.member.fresh_client() as web:
                for url in ("/", f"/plans/{self.pid}/tasks", f"/plans/{self.pid}/review",
                            f"/plans/{self.pid}/tasks/{self.tid}/logs"):
                    self.assertEqual(web.get(url).status_code, 200)
                compare(web.get("/export.json").get_json(), before["tables"], "visible")
        original = read_export(include_deleted=True)["tables"]
        self.member.call(set_completed, self.pid, self.tid, False)
        with self.assertRaises(SystemExit):
            compare(read_export(include_deleted=True), original, "full")

    def test_08_dates(self):
        """서울 시간대와 분 단위, 자정을 넘긴 작업의 시작과 종료를 유지한다."""
        self.seed()
        data = self.doc()
        self.assertEqual((data["timezone"], data["time_unit"]), ("Asia/Seoul", "minute"))
        log, = data["tables"]["execution_logs"]
        start = datetime.fromisoformat(log["started_at"])
        end = datetime.fromisoformat(log["ended_at"])
        self.assertEqual(start.strftime("%z"), "+0900")
        self.assertEqual((end-start).total_seconds(), 60*log["actual_min"])
        self.assertEqual(log["actual_min"], 25)

    def test_09_escape(self):
        """저장한 스크립트 문자열은 화면에서 이스케이프되고 JSON 값은 원문과 같다."""
        tag = "<script>test()</script>"
        self.seed(tag)
        for url in ("/", f"/plans/{self.pid}/tasks", f"/plans/{self.pid}/review",
                    f"/plans/{self.pid}/tasks/{self.tid}/logs"):
            page = self.web.get(url).get_data(as_text=True)
            self.assertNotIn(tag, page)
            self.assertIn("&lt;script&gt;", page)
        self.assertEqual(self.doc()["tables"]["reviews"][0]["improvement"], tag)

    def test_10_columns(self):
        """나중에 추가된 서버 내부 열이나 환경 설정은 내보내지 않는다."""
        self.seed()
        with closing(storage.connect()) as db, db:
            db.execute("ALTER TABLE tasks ADD COLUMN private_note TEXT DEFAULT 'EXCLUDE_ME'")
        with patch.dict(app.config, SECRET_KEY="EXCLUDE_ME"):
            # A rotated signing key requires a fresh login. A redirect is not an export.
            web = self.member.login()
            result = web.get("/export.json")
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.mimetype, "application/json")
            self.assertNotIn("EXCLUDE_ME", result.get_data(as_text=True))
            self.assertNotIn("EXCLUDE_ME", save_full().read_text(encoding="utf-8"))

    def test_11_contract(self):
        """스키마 문서와 실제 테이블, 열 자료형, 기본키, 외래키, 인덱스가 일치한다."""
        self.assertEqual(self.schema["schema_version"], 2)
        self.assertEqual(self.schema["timezone"], "Asia/Seoul")
        with closing(storage.connect()) as db:
            names = {r[0] for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            self.assertEqual(names, set(self.schema["tables"]) | {"users", "sessions"})
            self.assertEqual(names, set(FIELDS) | {"users", "sessions"})
            self.assertEqual(set(FIELDS), set(self.schema["tables"]))
            self.assertNotIn("user_id", FIELDS["plans"].split())
            self.assertEqual([r[2] for r in db.execute("PRAGMA index_info(idx_plans_user)")],
                             ["user_id", "id"])
            for table, definition in self.schema["tables"].items():
                fields = db.execute(f"PRAGMA table_info({table})").fetchall()
                if table == "plans":
                    owner = fields.pop()
                    self.assertEqual((owner[1], owner[2], owner[3]), ("user_id", "INTEGER", 1))
                self.assertEqual([r[1] for r in fields], FIELDS[table].split())
                self.assertEqual([r[1] for r in fields], list(definition["columns"]))
                for r in fields:
                    col = definition["columns"][r[1]]
                    self.assertEqual((col["type"], col["nullable"]), (r[2], not (r[3] or r[5])))
                pk = [r[1] for r in sorted(fields, key=lambda r:r[5]) if r[5]]
                self.assertEqual(pk, definition["primary_key"])
                refs = {(r[3], f"{r[2]}.{r[4]}") for r in db.execute(f"PRAGMA foreign_key_list({table})")}
                if table == "plans":
                    self.assertIn(("user_id", "users.id"), refs)
                    refs.remove(("user_id", "users.id"))
                self.assertEqual(refs, {(r["column"], r["references"]) for r in definition["foreign_keys"]})
                for index, keys in definition["indexes"].items():
                    self.assertEqual([r[2] for r in db.execute(f"PRAGMA index_info({index})")], keys)

    def test_12_missing(self):
        """잘못된 DB 경로에 빈 파일을 만들지 않고 응답에서 서버 경로를 숨긴다."""
        missing = self.root/"missing.sqlite3"
        # Simulate the export source disappearing after successful session validation.
        # Only the exporter receives the missing path. Its real read-only SQL still runs.
        from types import SimpleNamespace
        source = SimpleNamespace(DB=missing, SEOUL=storage.SEOUL)
        with patch("diary_export.storage", source):
            result = self.web.get("/export.json")
        self.assertEqual(result.status_code, 503)
        self.assertFalse(missing.exists())
        self.assertNotIn(str(self.root), result.get_data(as_text=True))


if __name__ == "__main__":
    main()

"""Temporary database only. No credential or cookie values in the evidence."""
import secrets
import unittest
from contextlib import closing
import storage
import test_auth_routes as base
from app import app
from auth_store import create_user


class DeleteTests(unittest.TestCase):
    csrf = base.AuthRouteTests.csrf
    login = base.AuthRouteTests.login

    def setUp(self):
        base.AuthRouteTests.setUp(self)
        self.assertEqual(storage.DB.resolve(), self.db_path.resolve())
        self.a = create_user(self.username, self.password).id
        other = secrets.token_urlsafe(24)
        self.b = create_user("other_member", other).id
        self.assertEqual(self.login().status_code, 303)
        first = self.client
        self.client = app.test_client()
        self.assertEqual(self.login().status_code, 303)
        self.second = self.client
        self.client = app.test_client()
        self.assertEqual(self.login("other_member", other).status_code, 303)
        self.other = self.client
        self.client = first

    def seed(self, client, label):
        self.client = client
        token = self.csrf("/account")
        fields = dict(title=label, start_date="2026-12-31", end_date="2027-01-03",
                      expected_min="60", priority="보통", success_rule="ok")
        def post(path, **data):
            result = client.post(path, data=dict(data, csrf_token=token))
            self.assertEqual(result.status_code, 303, path)
        post("/plans", **fields)
        with closing(storage.connect()) as db:
            pid = db.execute("SELECT MAX(id) FROM plans").fetchone()[0]
        root = f"/plans/{pid}"
        for deleted in (False, True):
            post(root+"/tasks/add", title=label, expected_min="10",
                 priority="보통", due_date="2027-01-01")
            with closing(storage.connect()) as db:
                tid = db.execute("SELECT MAX(id) FROM tasks").fetchone()[0]
            task = root+f"/tasks/{tid}"
            post(task+"/logs/add", started_at="2026-12-31T09:00", ended_at="2026-12-31T09:10")
            if deleted:
                post(task+"/delete", confirm="yes")
            else:
                post(task+"/complete")
        post(root+"/review/save", revision="0", improvement=label)
        post(root+"/review/next", revision="1", **fields)

    def snapshot(self):
        tables = ("users","sessions","plans","plan_versions","tasks",
                  "task_completions","execution_logs","reviews")
        with closing(storage.connect()) as db:
            return {t: [tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY rowid")]
                    for t in tables}

    def remove(self, confirm="회원탈퇴", wrong=False, csrf=True):
        data = dict(password=self.password + ("x" if wrong else ""),
                    confirm_delete=confirm, user_id=str(self.b))
        if csrf:
            data["csrf_token"] = self.csrf("/account")
        return self.client.post("/account/delete", data=data)

    def test_delete_only_current_user(self):
        first = self.client
        self.seed(self.other, "OTHER")
        before = self.snapshot()
        # Save exact surviving rows by table, including the other user's session.
        before["users"] = [r for r in before["users"] if r[0] == self.b]
        before["sessions"] = [r for r in before["sessions"] if r[1] == self.b]
        self.seed(first, "MINE")
        self.assertTrue(all(len(rows) > len(before[t]) for t, rows in self.snapshot().items()))
        response = self.remove()
        self.assertEqual(response.status_code, 303)
        self.assertTrue(self.snapshot() == before, "Unexpected remaining rows")
        for client in (first,self.second):
            result = client.get("/")
            self.assertEqual(result.status_code, 303)
            self.assertEqual(result.location, "/login")
        self.assertEqual(self.other.get("/").status_code, 200)
        self.assertEqual(self.login().status_code, 401)
        with closing(storage.connect()) as db:
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        print("A deleted | both sessions denied | B unchanged | foreign keys OK")

    def test_invalid_requests(self):
        before = self.snapshot()
        for options in (dict(wrong=True),dict(confirm=""),dict(csrf=False)):
            self.assertEqual(self.remove(**options).status_code, 400)
            self.assertTrue(self.snapshot() == before)
        self.assertEqual(app.test_client().post("/account/delete").status_code,303)

    def test_rollback(self):
        self.seed(self.client, "ROLLBACK")
        before = self.snapshot()
        with closing(storage.connect()) as db, db:
            db.execute("""CREATE TRIGGER simulate_failure BEFORE DELETE ON users
                          BEGIN SELECT RAISE(ABORT, 'test'); END""")
        self.assertEqual(self.remove().status_code,409)
        self.assertTrue(self.snapshot() == before)
        self.assertEqual(self.client.get("/").status_code,200)
        print("Simulated failure | all eight tables unchanged")

"""T07 HTTP ownership regression. Synthetic accounts and temporary DB only."""
import re
import unittest
from contextlib import closing
import storage
import test_auth_routes as base
from app import app
from execution_store import log_stamp


class AccessTests(unittest.TestCase):
    setUp = base.AuthRouteTests.setUp
    csrf = base.AuthRouteTests.csrf
    register = base.AuthRouteTests.register
    login = base.AuthRouteTests.login

    def snapshot(self):
        with closing(storage.connect()) as db:
            return tuple(db.execute("SELECT * FROM "+table+" ORDER BY rowid").fetchall()
                         for table in ("plans","plan_versions","tasks","task_completions",
                                       "execution_logs","reviews"))

    def test_two_accounts(self):
        accounts = []
        fields = dict(start_date="2026-12-30", end_date="2027-01-05",
                      priority="보통", success_rule="done", expected_min="30")
        task = dict(due_date="2027-01-01",priority="보통",expected_min="15")
        times = dict(started_at="2026-12-31T10:00",ended_at="2026-12-31T10:10")
        for n in (1,2):
            self.client = app.test_client()
            name = f"member_{n}"
            marker = f"OWNED_BY_{n}"
            self.assertEqual(self.register(name).status_code,303)
            self.assertEqual(self.login(name).status_code,303)
            token = self.csrf("/")
            def post(url, **data):
                result = self.client.post(url,data=dict(data,csrf_token=token,user_id=str(3-n)))
                self.assertEqual(result.status_code,303,url)
            post("/plans",title=marker,**fields)
            with closing(storage.connect()) as db:
                pid, = db.execute("SELECT id FROM plans WHERE user_id=?", (n,)).fetchone()
            root = f"/plans/{pid}"
            post(root+"/tasks/add", title=marker,**task)
            with closing(storage.connect()) as db:
                tid, = db.execute("SELECT id FROM tasks WHERE plan_id=?", (pid,)).fetchone()
            logs = root+f"/tasks/{tid}/logs"
            post(logs+"/add",blocker=marker,**times)
            post(root+f"/tasks/{tid}/complete")
            post(root+"/review/save",revision="0",improvement=marker)
            post(root+"/review/next",revision="1",title=marker+"_NEXT",**fields)
            with closing(storage.connect()) as db:
                log = db.execute("SELECT * FROM execution_logs WHERE task_id=?",(tid,)).fetchone()
                self.assertEqual(db.execute("SELECT COUNT(*) FROM plans WHERE user_id=?",(n,)).fetchone()[0],2)
            accounts.append((self.client,token,root,tid,log["id"],log_stamp(log),marker))

        for i in (0,1):
            client,token,own,tid,lid,_,mine = accounts[i]
            _,_,other,ot,ol,stamp,theirs = accounts[1-i]
            for url in ("/",own+"/tasks",own+f"/tasks/{tid}/logs",own+"/review"):
                response = client.get(url)
                self.assertEqual(response.status_code,200,url)
                self.assertNotIn(theirs,response.get_data(as_text=True))
            data = client.get(f"/export.json?user_id={2-i}&include_deleted=1")
            self.assertEqual(data.status_code,200)
            self.assertIn(mine,data.get_data(as_text=True))
            self.assertNotIn(theirs,data.get_data(as_text=True))
            tables = data.get_json()["tables"]
            self.assertEqual(set(tables),set("plans plan_versions tasks task_completions execution_logs reviews".split()))
            self.assertEqual([r["id"] for r in tables["tasks"]],[tid])
            self.assertEqual([r["task_id"] for r in tables["task_completions"]],[tid])
            self.assertEqual([r["id"] for r in tables["execution_logs"]],[lid])
            self.assertEqual(len(tables["plans"]),2)
            self.assertEqual(len(tables["reviews"]),1)
            self.assertEqual(len(tables["plan_versions"]),2)
            snapshot = self.snapshot()
            t = other+f"/tasks/{ot}"
            logs = t+"/logs"
            for url in (other+"/tasks",logs,other+"/review",logs+f"/{ol}/edit",
                        own+f"/tasks/{ot}/logs",own+f"/tasks/{tid}/logs/{ol}/edit"):
                self.assertEqual(client.get(url).status_code,404,url)
            for url, payload in [
                ("/plans",dict(fields,title="changed",plan_id=other.split("/")[-1],version="1")),
                (other+"/tasks/add",dict(task,title="changed")),
                (t+"/edit",dict(task,title="changed")),
                (t+"/delete",dict(confirm="yes")),
                (t+"/reopen",{}),(t+"/complete",{}),
                (logs+"/add",times),(logs+f"/{ol}/edit",dict(times,stamp=stamp)),
                (logs+f"/{ol}/delete",dict(confirm="yes",stamp=stamp)),
                (other+"/review/save",dict(improvement="changed",revision="1")),
                (other+"/review/next",dict(fields,title="changed",revision="1")),
                (own+f"/tasks/{ot}/delete",dict(confirm="yes")),
                (own+f"/tasks/{tid}/logs/{ol}/delete",dict(confirm="yes",stamp=stamp))
            ]:
                r=client.post(url,data=dict(payload,csrf_token=token,user_id=str(2-i)))
                self.assertEqual(r.status_code,404,url)
                self.assertEqual(snapshot,self.snapshot(),url)
                print(f"account {i+1} POST {url} -> 404 | unchanged")
            print(f"account {i+1}: own pages 200, scoped export 200, foreign GET 404")

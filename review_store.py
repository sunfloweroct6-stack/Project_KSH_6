"""계획별 회고. 항목별 근거와 화면의 수치를 같은 DB 조회 결과로 계산한다."""
import json
from contextlib import closing
from ownership import check_plan
from flask_login import current_user
from datetime import date, datetime
from storage import SEOUL, connect


class Conflict(ValueError):
    """저장한 이후에 다른 요청으로 상태가 바뀌었다."""


def _date(text):
    try:
        if date.fromisoformat(text).isoformat() == text:
            return text
    except (TypeError, ValueError):
        pass
    raise ValueError("날짜를 연도, 월, 일 순서로 확인하세요.")


def _range(start, end):
    if start:
        _date(start)
    if end:
        _date(end)
    if start and end and end < start:
        raise ValueError("종료일은 시작일과 같거나 늦어야 합니다.")


def _plan(db, pid):
    p = db.execute("""
        SELECT * FROM plan_versions WHERE plan_id=? ORDER BY version DESC LIMIT 1
    """, (pid,)).fetchone()
    if p is None:
        raise LookupError("계획을 찾지 못했습니다.")
    return dict(p)


def _review(db, pid):
    row = db.execute("SELECT * FROM reviews WHERE plan_id=?", (pid,)).fetchone()
    if not row:
        return None
    return {**dict(row), "snapshot": json.loads(row["snapshot_json"])}


def applied_notes():
    """다음 계획 번호로 이전 회고의 개선점을 찾는다."""
    with closing(connect()) as db:
        return {r["next_plan_id"]: dict(r) for r in db.execute("""
            SELECT r.plan_id, r.next_plan_id, r.improvement FROM reviews r
            JOIN plans p ON p.id=r.plan_id
            JOIN plans n ON n.id=r.next_plan_id
            WHERE p.user_id=? AND n.user_id=?
        """, (current_user.id, current_user.id))}


def _report(db, pid, today, start="", end=""):
    # 하나의 할 일에 여러 실행이 있을 수 있다. 할 일 ID마다 한 묶음을 만든다.
    tasks = {}
    for r in db.execute("""
        SELECT t.id, t.title, t.due_date, t.expected_min, c.completed_at,
               l.id AS log_id, l.started_at, l.ended_at, l.actual_min, l.blocker
        FROM tasks t
        LEFT JOIN task_completions c ON c.task_id=t.id
        LEFT JOIN execution_logs l ON l.task_id=t.id
        WHERE t.plan_id=? AND t.deleted_at IS NULL
          AND t.due_date BETWEEN ? AND ?
        ORDER BY t.due_date, t.id, l.started_at, l.id
    """, (pid, start or "0001-01-01", end or "9999-12-31")):
        if r["id"] not in tasks:
            done = r["completed_at"] is not None
            tasks[r["id"]] = dict(
                id=r["id"], title=r["title"], due_date=r["due_date"],
                expected_min=r["expected_min"], completed_at=r["completed_at"],
                completed=done, late=not done and r["due_date"] < today,
                blocked=False, actual_min=0, logs=[],
            )
        task = tasks[r["id"]]
        if r["log_id"] is not None:
            task["logs"].append({key: r[key] for key in
                                 ("log_id", "started_at", "ended_at", "actual_min", "blocker")})
            task["actual_min"] += r["actual_min"]
            if r["blocker"].strip():
                task["blocked"] = True

    rows = list(tasks.values())
    for task in rows:
        task["delta"] = task["actual_min"] - task["expected_min"]
    totals = {"planned": len(rows)}
    for key in ("completed", "late", "blocked", "expected_min", "actual_min", "delta"):
        totals[key] = sum(task[key] for task in rows)
    return rows, totals


def read_review(pid, start="", end=""):
    _range(start, end)
    today = datetime.now(SEOUL).date().isoformat()
    with closing(connect()) as db, db:
        db.execute("BEGIN")
        check_plan(db, pid)
        plan = _plan(db, pid)
        rows, totals = _report(db, pid, today, start, end)
        return dict(p=plan, today=today, rows=rows, totals=totals, review=_review(db, pid))


def save_review(pid, revision, improvement):
    note = improvement.strip()
    if not 1 <= len(note) <= 200 or len(note.splitlines()) != 1 or "\x00" in note:
        raise ValueError("개선점은 한 줄로 1~200자까지 입력하세요.")
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_plan(db, pid)
        plan = _plan(db, pid)
        previous = _review(db, pid)
        if previous and previous["next_plan_id"]:
            raise Conflict("다음 계획에 이미 반영한 회고입니다.")
        if revision != (previous["revision"] if previous else 0):
            raise Conflict("회고가 변경됐습니다. 새로고침한 뒤 다시 확인하세요.")
        now = datetime.now(SEOUL)
        _, totals = _report(db, pid, now.date().isoformat())
        snapshot = json.dumps(dict(plan_version=plan["version"], **totals))
        db.execute("""
            INSERT INTO reviews (plan_id, improvement, revision, saved_at, snapshot_json)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(plan_id) DO UPDATE SET improvement=excluded.improvement,
                revision=excluded.revision, saved_at=excluded.saved_at,
                snapshot_json=excluded.snapshot_json
        """, (pid, note, revision + 1, now.isoformat(timespec="seconds"), snapshot))


def _next_fields(form):
    title = form.get("title", "").strip()
    rule = form.get("success_rule", "").strip()
    start, end = form.get("start_date", ""), form.get("end_date", "")
    priority = form.get("priority", "")
    minutes = form.get("expected_min", "").strip()
    if not 1 <= len(title) <= 100 or not 1 <= len(rule) <= 300 or "\x00" in title + rule:
        raise ValueError("계획명은 1~100자, 성공 기준은 1~300자로 입력하세요.")
    if not start or not end:
        raise ValueError("시작일과 종료일을 모두 지정하세요.")
    _range(start, end)
    if priority not in ("높음", "보통", "낮음"):
        raise ValueError("우선순위를 선택하세요.")
    if not minutes.isdecimal() or len(minutes) > 7 or not 1 <= int(minutes) <= 1000000:
        raise ValueError("예상 시간은 1~1000000분 사이의 정수로 입력하세요.")
    return title, start, end, priority, rule, int(minutes)


def create_next_plan(pid, revision, form):
    """새 계획, 첫 버전, 개선점 연결을 함께 저장한다. 중복 제출은 기존 ID를 반환한다."""
    fields = _next_fields(form)
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_plan(db, pid)
        _plan(db, pid)
        review = _review(db, pid)
        if not review or review["revision"] != revision:
            raise Conflict("저장된 개선점을 다시 확인한 뒤 진행하세요.")
        if review["next_plan_id"]:
            return review["next_plan_id"]
        now = datetime.now(SEOUL).isoformat(timespec="seconds")
        new_id = db.execute("INSERT INTO plans(created_at, user_id) VALUES (?, ?)", (now, current_user.id)).lastrowid
        db.execute("""
            INSERT INTO plan_versions (plan_id, version, title, start_date, end_date,
                                       priority, success_rule, expected_min, saved_at)
            VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?)
        """, (new_id, *fields, now))
        db.execute("UPDATE reviews SET next_plan_id=?, applied_at=? WHERE plan_id=?",
                   (new_id, now, pid))
        return new_id

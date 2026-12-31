"""카드 2 | 계획에 속한 할 일의 저장과 조회."""
from contextlib import closing
from ownership import check_plan
from datetime import date, datetime

from storage import SEOUL, connect


def _now():
    return datetime.now(SEOUL).isoformat(timespec="seconds")


def _fields(title, due_date, priority, tags, expected_min):
    # HTML 입력폼에서 시간은 문자열로 넘어온다.
    if not isinstance(title, str) or not title.strip():
        raise ValueError("할 일 이름을 입력하세요.")
    try:
        due = date.fromisoformat(due_date)
    except (TypeError, ValueError):
        raise ValueError("마감일을 확인하세요.") from None
    if due.isoformat() != due_date:
        raise ValueError("날짜는 YYYY-MM-DD 형식으로 입력하세요.")
    if priority not in ("높음", "보통", "낮음"):
        raise ValueError("우선순위를 확인하세요.")
    if not isinstance(tags, str):
        raise ValueError("태그를 쉼표로 구분해 입력하세요.")
    items = (part.strip() for part in tags.split(","))
    tags = ", ".join(dict.fromkeys(t for t in items if t))

    raw = str(expected_min).strip()
    if not raw.isdecimal() or len(raw) > 19 or not 1 <= int(raw) < 2**63:
        raise ValueError("예상 시간은 1분 이상의 정수로 입력하세요.")
    return title.strip(), due_date, priority, tags, int(raw)


def create_task(plan_id, *, title, due_date, priority, expected_min, tags=""):
    fields = _fields(title, due_date, priority, tags, expected_min)
    now = _now()
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_plan(db, plan_id)
        if not db.execute("SELECT 1 FROM plans WHERE id = ?", (plan_id,)).fetchone():
            raise LookupError("계획을 찾을 수 없습니다.")
        cur = db.execute("""
            INSERT INTO tasks
                (plan_id, title, due_date, priority, tags, expected_min,
                 created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (plan_id, *fields, now, now))
        return cur.lastrowid


def list_tasks(plan_id):
    # 완료 행이 없는 진행 중 할 일도 남기기 위해 LEFT JOIN을 쓴다.
    with closing(connect()) as db:
        db.execute("BEGIN")
        check_plan(db, plan_id)
        rows = db.execute("""
            SELECT t.*, c.completed_at, (c.task_id IS NOT NULL) AS is_done
            FROM tasks AS t
            LEFT JOIN task_completions AS c ON c.task_id = t.id
            WHERE t.plan_id = ? AND t.deleted_at IS NULL
            ORDER BY t.due_date ASC, t.id ASC
        """, (plan_id,))
        return [dict(row) for row in rows]


def update_task(plan_id, task_id, *, title, due_date, priority, expected_min, tags=""):
    fields = _fields(title, due_date, priority, tags, expected_min)
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_plan(db, plan_id)
        cur = db.execute("""
            UPDATE tasks
            SET title = ?, due_date = ?, priority = ?, tags = ?,
                expected_min = ?, updated_at = ?
            WHERE plan_id = ? AND id = ? AND deleted_at IS NULL
        """, (*fields, _now(), plan_id, task_id))
        if cur.rowcount == 0:
            raise LookupError("이 계획에서 해당 할 일을 찾을 수 없습니다.")


def set_completed(plan_id, task_id, done):
    """목표 상태를 명시한다. 상태가 바뀌면 True, 이미 같으면 False."""
    if type(done) is not bool:
        raise ValueError("완료 여부는 True 또는 False로 전달하세요.")
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_plan(db, plan_id)
        row = db.execute("""
            SELECT id FROM tasks
            WHERE plan_id = ? AND id = ? AND deleted_at IS NULL
        """, (plan_id, task_id)).fetchone()
        if row is None:
            raise LookupError("이 계획에서 해당 할 일을 찾을 수 없습니다.")

        now = _now()
        if done:
            cur = db.execute("""
                INSERT INTO task_completions (task_id, completed_at)
                VALUES (?, ?) ON CONFLICT(task_id) DO NOTHING
            """, (task_id, now))
        else:
            cur = db.execute(
                "DELETE FROM task_completions WHERE task_id = ?", (task_id,)
            )
        if cur.rowcount == 0:
            return False
        db.execute("UPDATE tasks SET updated_at = ? WHERE id = ?", (now, task_id))
        return True


def delete_task(plan_id, task_id):
    # 할 일의 원본은 남기고 현재 완료 상태만 해제한다.
    now = _now()
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_plan(db, plan_id)
        cur = db.execute("""
            UPDATE tasks SET deleted_at = ?, updated_at = ?
            WHERE plan_id = ? AND id = ? AND deleted_at IS NULL
        """, (now, now, plan_id, task_id))
        if cur.rowcount == 0:
            raise LookupError("이 계획에서 해당 할 일을 찾을 수 없습니다.")
        db.execute("DELETE FROM task_completions WHERE task_id = ?", (task_id,))

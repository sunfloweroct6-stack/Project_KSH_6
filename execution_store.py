"""카드 3. 시각은 서울 기준, 실제 소요 시간의 단위는 분."""
from contextlib import closing
from datetime import datetime
from storage import SEOUL, connect


def _time(text):
    # HTML datetime-local의 분 단위 입력값을 서울 시각으로 해석한다.
    try:
        dt = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        raise ValueError("시작과 종료 날짜 및 시각을 모두 입력하세요.") from None
    if dt.tzinfo is not None or text != dt.isoformat(timespec="minutes"):
        raise ValueError("시각은 서울 기준으로 분까지 입력하세요.")
    return dt.replace(tzinfo=SEOUL)


def _task(db, plan_id, task_id):
    row = db.execute("""
        SELECT t.id, t.title, t.plan_id, t.expected_min, t.due_date,
               p.title AS plan_title
        FROM tasks AS t
        JOIN plan_versions AS p ON p.plan_id = t.plan_id
        WHERE t.plan_id = ? AND t.id = ? AND t.deleted_at IS NULL
        ORDER BY p.version DESC LIMIT 1
    """, (plan_id, task_id)).fetchone()
    if row is None:
        raise LookupError("해당 계획에서 할 일을 찾을 수 없습니다.")
    return dict(row)


def read_executions(plan_id, task_id):
    with closing(connect()) as db:
        task = _task(db, plan_id, task_id)
        rows = db.execute("""
            SELECT * FROM execution_logs WHERE task_id = ?
            ORDER BY started_at DESC, id DESC
        """, (task_id,)).fetchall()
        return task, [dict(row) for row in rows]


def save_execution(plan_id, task_id, started_at, ended_at, blocker="", log_id=None):
    """같은 할 일에 같은 구간을 두 번 제출하면 한 건만 저장한다."""
    start, end = _time(started_at), _time(ended_at)
    if end <= start:
        raise ValueError("종료 시각은 시작 시각보다 늦어야 합니다. 날짜도 확인하세요.")
    minutes = int((end - start).total_seconds() // 60)
    values = (start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds"),
              minutes, blocker.strip())
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _task(db, plan_id, task_id)
        same = db.execute("""
            SELECT id, blocker FROM execution_logs
            WHERE task_id = ? AND started_at = ? AND ended_at = ?
        """, (task_id, values[0], values[1])).fetchone()
        if same and same["id"] != log_id:
            if log_id is None and same["blocker"] == values[3]:
                return "same"
            raise ValueError("동일한 시간 구간이 있습니다. 해당 기록의 수정을 이용하세요.")
        if log_id is None:
            now = datetime.now(SEOUL).isoformat(timespec="seconds")
            db.execute("""
                INSERT INTO execution_logs
                    (task_id, started_at, ended_at, actual_min, blocker, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (task_id, *values, now))
            return "saved"

        cur = db.execute("""
            UPDATE execution_logs
            SET started_at = ?, ended_at = ?, actual_min = ?, blocker = ?
            WHERE id = ? AND task_id = ?
        """, (*values, log_id, task_id))
        if cur.rowcount == 0:
            raise LookupError("수정할 실행 기록이 없습니다.")
        return "edited"


def review_totals(plan_id):
    """실행을 할 일별로 먼저 합쳐 완료 수와 예상 시간이 중복되지 않게 한다."""
    with closing(connect()) as db:
        row = db.execute("""
            WITH per_task AS (
                SELECT l.task_id, SUM(l.actual_min) AS minutes
                FROM execution_logs l
                JOIN tasks t ON t.id = l.task_id
                WHERE t.plan_id = ? AND t.deleted_at IS NULL
                GROUP BY l.task_id
            )
            SELECT COUNT(*) AS planned, COUNT(c.task_id) AS completed,
                   COALESCE(SUM(t.expected_min), 0) AS expected_min,
                   COALESCE(SUM(x.minutes), 0) AS actual_min
            FROM tasks t
            LEFT JOIN task_completions c ON c.task_id = t.id
            LEFT JOIN per_task x ON x.task_id = t.id
            WHERE t.plan_id = ? AND t.deleted_at IS NULL
        """, (plan_id, plan_id)).fetchone()
    return dict(row)

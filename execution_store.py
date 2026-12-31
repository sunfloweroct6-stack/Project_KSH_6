"""실행 기록 관리. 시각은 서울 기준, 실제 소요 시간의 단위는 분."""
from contextlib import closing
from ownership import check_plan
from hashlib import sha256
import json
import re
from datetime import datetime
from storage import SEOUL, connect


def _time(text):
    # HTML datetime-local의 분 단위 입력값을 서울 시각으로 해석한다.
    if not isinstance(text, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::00(?:[.]0{1,6})?)?", text.strip()):
        raise ValueError("시작·종료 일시를 분 단위로 입력하세요. 초가 있다면 00이어야 합니다.")
    try:
        dt = datetime.fromisoformat(text.strip())
    except (TypeError, ValueError):
        raise ValueError("시작과 종료 날짜 및 시각을 모두 입력하세요.") from None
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
        db.execute("BEGIN")
        check_plan(db, plan_id)
        task = _task(db, plan_id, task_id)
        rows = db.execute("""
            SELECT * FROM execution_logs WHERE task_id = ?
            ORDER BY started_at DESC, id DESC
        """, (task_id,)).fetchall()
        return task, [dict(row) for row in rows]


class StaleLog(ValueError):
    """화면에 표시한 이후 원본이 달라진 경우."""


def log_stamp(row):
    # 화면에 불러온 행과 DB의 현재 행을 비교하는 용도이다.
    keys = ("id", "task_id", "created_at", "started_at", "ended_at", "actual_min", "blocker")
    return sha256(json.dumps([row[k] for k in keys]).encode("utf-8")).hexdigest()


def _current(db, task_id, log_id, stamp):
    row = db.execute("""
        SELECT * FROM execution_logs WHERE id=? AND task_id=?
    """, (log_id, task_id)).fetchone()
    if not row:
        raise LookupError("실행 기록을 찾을 수 없습니다.")
    if stamp is not None and stamp != log_stamp(row):
        raise StaleLog("다른 화면에서 이 기록을 변경했습니다. 최신 내용을 확인하고 다시 시도하세요.")
    return row


def delete_execution(plan_id, task_id, log_id, stamp):
    """계획과 할 일에 속한, 확인 화면에서 본 실행 한 건만 삭제한다."""
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_plan(db, plan_id)
        _task(db, plan_id, task_id)
        row = _current(db, task_id, log_id, stamp or "")
        affected = db.execute(
            "DELETE FROM execution_logs WHERE id=? AND task_id=?", (row["id"], task_id)
        ).rowcount
        if affected != 1:
            raise LookupError("실행 기록을 찾을 수 없습니다.")


def save_execution(plan_id, task_id, started_at, ended_at, blocker="", log_id=None, *, stamp=None):
    """같은 할 일에 같은 구간을 두 번 제출하면 한 건만 저장한다."""
    start, end = _time(started_at), _time(ended_at)
    if end <= start:
        raise ValueError("종료 시각은 시작 시각보다 늦어야 합니다. 날짜도 확인하세요.")
    minutes = int((end - start).total_seconds() // 60)
    values = (start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds"),
              minutes, blocker.strip())
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_plan(db, plan_id)
        _task(db, plan_id, task_id)
        if log_id is not None:
            current = _current(db, task_id, log_id, stamp)
            if values == tuple(current[k] for k in ("started_at", "ended_at", "actual_min", "blocker")):
                return "unchanged"
        same = db.execute("""
            SELECT id, blocker FROM execution_logs
            WHERE task_id = ? AND started_at = ? AND ended_at = ?
        """, (task_id, values[0], values[1])).fetchone()
        if same and same["id"] != log_id:
            if log_id is None and same["blocker"] == values[3]:
                return "same"
            raise ValueError(f"기록 #{same['id']}와 시작·종료 시각이 같습니다. 두 기록의 시간을 확인하세요.")
        if log_id is None:
            now = datetime.now(SEOUL).isoformat(timespec="microseconds")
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
        db.execute("BEGIN")
        check_plan(db, plan_id)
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

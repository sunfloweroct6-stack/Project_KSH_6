"""카드 5. 웹은 보이는 데이터, 로컬 전체 파일은 삭제 표시한 행까지 내보낸다."""
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime

from flask import Blueprint, Response, has_request_context
from flask_login import current_user
import storage

exports_bp = Blueprint("exports", __name__)
# 테이블이나 열 이름은 요청 인자로 받지 않는다.
FIELDS = {
    "plans": "id created_at",
    "plan_versions": "plan_id version title start_date end_date priority success_rule expected_min saved_at",
    "tasks": "id plan_id title due_date priority tags expected_min created_at updated_at deleted_at",
    "task_completions": "task_id completed_at",
    "execution_logs": "id task_id started_at ended_at actual_min blocker created_at",
    "reviews": "plan_id improvement revision saved_at snapshot_json next_plan_id applied_at",
}
def read_export(*, include_deleted=False):
    """하나의 읽기 트랜잭션으로 여섯 테이블의 같은 시점 데이터를 가져온다."""
    uri = storage.DB.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        tables = {}
        for table, names in FIELDS.items():
            columns = ", ".join(names.split())
            if include_deleted:
                if has_request_context():
                    raise PermissionError("전체 백업은 로컬에서만 가능합니다.")
                where, params = "", ()
            else:
                owned = "SELECT id FROM plans WHERE user_id=?"
                tasks = f"SELECT id FROM tasks WHERE deleted_at IS NULL AND plan_id IN ({owned})"
                filters = {
                    "plans": "id IN (" + owned + ")",
                    "plan_versions": f"plan_id IN ({owned})",
                    "tasks": f"id IN ({tasks})",
                    "task_completions": f"task_id IN ({tasks})",
                    "execution_logs": f"task_id IN ({tasks})",
                    "reviews": f"plan_id IN ({owned}) AND (next_plan_id IS NULL OR next_plan_id IN ({owned}))",
                }
                where = " WHERE " + filters[table]
                params = (current_user.id,) * where.count("?")
            order = "1, 2" if table == "plan_versions" else "1"
            rows = db.execute(f"SELECT {columns} FROM {table}{where} ORDER BY {order}", params)
            tables[table] = [dict(row) for row in rows]
        now = datetime.now(storage.SEOUL).isoformat(timespec="microseconds")
    return dict(schema_version=2, timezone="Asia/Seoul", time_unit="minute",
                scope="full" if include_deleted else "visible", exported_at=now,
                tables=tables)


def encode(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def filename(data):
    stamp = datetime.fromisoformat(data["exported_at"]).strftime("%Y%m%d_%H%M%S_%f")
    return f"pds-diary-{data['scope']}-{stamp}.json"


@exports_bp.get("/export.json")
def download():
    # URL에 어떤 옵션이 붙어도 삭제된 할 일과 그 실행 기록은 보내지 않는다.
    try:
        data = read_export()
    except sqlite3.Error:
        return Response("내보내기에 실패했습니다. 서버에서 DB 상태를 확인하세요.",
                        status=503, content_type="text/plain; charset=utf-8",
                        headers={"Cache-Control": "no-store"})
    return Response(encode(data), content_type="application/json; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{filename(data)}"',
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })


def save_full():
    """터미널에서만 호출한다. 기존 파일을 덮어쓰지 않는다."""
    data = read_export(include_deleted=True)
    folder = storage.DB.resolve().parent.parent / "exports"
    if folder.is_symlink():
        raise RuntimeError("exports 폴더가 링크인지 확인하세요.")
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / filename(data)
    raw = encode(data)
    with open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(raw)
    if json.loads(path.read_bytes()) != data:
        raise RuntimeError("저장한 파일의 내용을 다시 확인하세요.")
    return path


if __name__ == "__main__":
    print("전체 JSON 파일", save_full())

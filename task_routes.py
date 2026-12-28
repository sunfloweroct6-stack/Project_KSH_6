"""카드 2 · 계획별 할 일 화면과 변경 요청."""
from contextlib import closing
from datetime import datetime

from flask import Blueprint, abort, redirect, render_template, request, url_for
from storage import connect, SEOUL
from task_store import create_task, delete_task, list_tasks, set_completed, update_task

tasks_bp = Blueprint("tasks", __name__, url_prefix="/plans/<int:plan_id>/tasks")

PRIORITIES = ("높음", "보통", "낮음")
STATES = {"open": "진행 중", "done": "완료", "late": "지연"}
SORTS = {
    "due": "마감일 빠른 순",
    "priority": "우선순위 높은 순",
    "minutes": "예상 시간 짧은 순",
    "recent": "등록 최신순",
}
MESSAGES = {
    "added": "할 일을 추가했습니다.", "edited": "수정 내용을 저장했습니다.",
    "done": "완료로 표시했습니다.", "open": "진행 중으로 되돌렸습니다.",
    "same": "이미 반영된 상태입니다.", "deleted": "할 일을 삭제했습니다.",
}


@tasks_bp.before_request
def check_request():
    if request.method == "POST" and request.headers.get("Sec-Fetch-Site") == "cross-site":
        abort(403)
    for key in ("plan_id", "task_id"):
        if key in request.view_args and not 0 < request.view_args[key] < 2**63:
            abort(404)


def _plan(plan_id):
    with closing(connect()) as db:
        row = db.execute("""
            SELECT * FROM plan_versions WHERE plan_id = ?
            ORDER BY version DESC LIMIT 1
        """, (plan_id,)).fetchone()
    if row is None:
        abort(404, description="계획을 찾을 수 없습니다.")
    return dict(row)


def _filters():
    # 주소에 남길 값은 화면에서 사용하는 검색 조건 네 개로 제한한다.
    q = request.args.get("q", "").strip()[:200]
    state = request.args.get("state", "")
    priority = request.args.get("priority", "")
    sort = request.args.get("sort", "due")
    return dict(q=q, state=state if state in STATES else "",
                priority=priority if priority in PRIORITIES else "",
                sort=sort if sort in SORTS else "due")


def _select(rows, filters, today):
    # 완료한 일은 마감일이 지났어도 지연으로 분류하지 않는다.
    result = []
    word = filters["q"].casefold()
    for row in rows:
        row["late"] = not row["is_done"] and row["due_date"] < today
        if word and not any(word in row[key].casefold() for key in ("title", "tags")):
            continue
        if filters["priority"] and row["priority"] != filters["priority"]:
            continue
        if filters["state"] == "done" and not row["is_done"]:
            continue
        if filters["state"] == "open" and row["is_done"]:
            continue
        if filters["state"] == "late" and not row["late"]:
            continue
        result.append(row)
    # 등록 최신순은 자동 발급되는 번호의 내림차순이다.
    keys = {
        "due": lambda r: (r["due_date"], r["id"]),
        "priority": lambda r: (PRIORITIES.index(r["priority"]), r["id"]),
        "minutes": lambda r: (r["expected_min"], r["id"]),
        "recent": lambda r: -r["id"],
    }
    return sorted(result, key=keys[filters["sort"]])


def _render(plan_id, error=None, editing=None):
    plan = _plan(plan_id)
    rows = list_tasks(plan_id)
    today = datetime.now(SEOUL).date().isoformat()
    filters = _filters()
    items = _select(rows, filters, today)
    params = {k: v for k, v in filters.items() if v and not (k == "sort" and v == "due")}
    return render_template(
        "tasks.html", p=plan, rows=items, total=len(rows), today=today,
        done=sum(r["is_done"] for r in rows), states=STATES, sorts=SORTS,
        priorities=PRIORITIES, filters=filters, params=params,
        notice=None if error else MESSAGES.get(request.args.get("notice")),
        error=error, editing=editing, submitted=request.form if error else {},
    )


def _fields():
    return {k: request.form.get(k, "") for k in
            ("title", "due_date", "priority", "tags", "expected_min")}


def _back(plan_id, notice, reset=False):
    params = {} if reset else {k: v for k, v in _filters().items() if v}
    return redirect(url_for("tasks.board", plan_id=plan_id,
                            notice=notice, **params), code=303)


@tasks_bp.get("")
def board(plan_id):
    return _render(plan_id)


@tasks_bp.post("/add")
def add(plan_id):
    try:
        create_task(plan_id, **_fields())
    except ValueError as exc:
        return _render(plan_id, str(exc)), 400
    except LookupError:
        abort(404)
    return _back(plan_id, "added", reset=True)


@tasks_bp.post("/<int:task_id>/edit")
def edit(plan_id, task_id):
    try:
        update_task(plan_id, task_id, **_fields())
    except ValueError as exc:
        return _render(plan_id, str(exc), task_id), 400
    except LookupError:
        abort(404)
    return _back(plan_id, "edited")


def _change(plan_id, task_id, desired):
    try:
        changed = set_completed(plan_id, task_id, desired)
    except LookupError:
        abort(404)
    notice = "done" if desired else "open"
    return _back(plan_id, notice if changed else "same")


@tasks_bp.post("/<int:task_id>/complete")
def complete(plan_id, task_id):
    return _change(plan_id, task_id, True)


@tasks_bp.post("/<int:task_id>/reopen")
def reopen(plan_id, task_id):
    return _change(plan_id, task_id, False)


@tasks_bp.post("/<int:task_id>/delete")
def remove(plan_id, task_id):
    if request.form.get("confirm") != "yes":
        abort(400, description="삭제 확인이 필요합니다.")
    try:
        delete_task(plan_id, task_id)
    except LookupError:
        abort(404)
    return _back(plan_id, "deleted")

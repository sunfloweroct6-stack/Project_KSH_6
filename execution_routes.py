"""할 일 한 건의 실행 기록 페이지."""
from flask import Blueprint, abort, redirect, render_template, request, url_for
from execution_store import read_executions, review_totals, save_execution

runs_bp = Blueprint("runs", __name__,
                    url_prefix="/plans/<int:plan_id>/tasks/<int:task_id>/logs")
NOTICES = {
    "saved": "실행 기록을 저장했습니다.",
    "edited": "기록을 수정하고 실제 시간을 다시 계산했습니다.",
    "same": "이미 저장된 시간 구간입니다. 기존 기록을 유지했습니다.",
}


@runs_bp.before_request
def check_run_request():
    if request.method == "POST" and request.headers.get("Sec-Fetch-Site") == "cross-site":
        abort(403)
    if not all(0 < v < 2**63 for v in request.view_args.values()):
        abort(404)


def _params():
    return {k: request.args[k] for k in ("q", "state", "priority", "sort")
            if request.args.get(k)}


def _render(plan_id, task_id, error=None, editing=None):
    try:
        task, logs = read_executions(plan_id, task_id)
    except LookupError:
        abort(404)
    return render_template(
        "executions.html", task=task, logs=logs, totals=review_totals(plan_id),
        actual=sum(l["actual_min"] for l in logs), params=_params(),
        error=error, editing=editing, submitted=request.form if error else {},
        notice=None if error else NOTICES.get(request.args.get("notice")),
    )


@runs_bp.get("")
def page(plan_id, task_id):
    return _render(plan_id, task_id)


@runs_bp.post("/add")
@runs_bp.post("/<int:log_id>/edit")
def save(plan_id, task_id, log_id=None):
    try:
        state = save_execution(
            plan_id, task_id, request.form.get("started_at", ""),
            request.form.get("ended_at", ""), request.form.get("blocker", ""),
            log_id=log_id,
        )
    except ValueError as exc:
        return _render(plan_id, task_id, str(exc), log_id), 400
    except LookupError:
        abort(404)
    return redirect(url_for("runs.page", plan_id=plan_id, task_id=task_id,
                            notice=state, **_params()), code=303)

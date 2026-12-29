"""할 일별 실행 기록 조회와 추가, 기존 기록 수정 및 삭제."""
from flask import Blueprint, abort, redirect, render_template, request, url_for
from execution_store import (StaleLog, delete_execution, log_stamp, read_executions,
                             review_totals, save_execution)

runs_bp = Blueprint("runs", __name__,
                    url_prefix="/plans/<int:plan_id>/tasks/<int:task_id>/logs")
NOTICES = {
    "saved": "실행 기록을 저장했습니다.",
    "edited": "실행 기록을 수정했습니다. 실제 시간을 다시 계산했습니다.",
    "unchanged": "변경한 내용이 없어 원래 기록을 유지했습니다.",
    "deleted": "선택한 실행 기록 한 건을 삭제했습니다. 할 일의 완료 여부는 유지됩니다.",
    "same": "이미 저장된 시간 구간입니다. 기존 기록을 유지했습니다.",
}


@runs_bp.before_request
def check_run_request():
    if request.method == "POST" and request.headers.get("Sec-Fetch-Site") == "cross-site":
        abort(403)
    if not all(0 < v < 2**63 for v in request.view_args.values()):
        abort(404)


@runs_bp.after_request
def fresh(response):
    response.headers["Cache-Control"] = "no-store"
    return response


def _params():
    return {k: request.args[k] for k in ("q", "state", "priority", "sort")
            if request.args.get(k)}


def _render(plan_id, task_id, mode="add", log_id=None, *, error=None, status=200):
    try:
        task, logs = read_executions(plan_id, task_id)
    except LookupError:
        abort(404)
    target = next((r for r in logs if r["id"] == log_id), None)
    if log_id is not None and not target:
        abort(404, description="이 할 일의 실행 기록을 찾을 수 없습니다.")
    # 입력 오류 때만 입력값을 보존한다. 충돌 시에는 DB의 최신 값을 다시 불러온다.
    stamp = log_stamp(target) if target else None
    if mode == "edit" and status == 400 and request.form.get("stamp", stamp) != stamp:
        status, error = 409, "다른 화면에서 이 기록을 변경했습니다. 최신 내용을 확인하고 다시 시도하세요."
    values = request.form if status == 400 else (target or {})
    return render_template(
        "executions.html", task=task, logs=logs, totals=review_totals(plan_id),
        actual=sum(row["actual_min"] for row in logs), params=_params(),
        mode=mode, target=target, values=values,
        stamp=stamp, error=error,
        notice=NOTICES.get(request.args.get("notice")) if not error and mode == "add" else None,
        focus=request.args.get("focus", type=int) if mode == "add" else None,
    ), status


def _back(plan_id, task_id, state, log_id=None):
    extra = {"focus":log_id, "_anchor":f"log-{log_id}"} if log_id else {}
    return redirect(url_for("runs.page", plan_id=plan_id, task_id=task_id,
                            notice=state, **extra, **_params()), code=303)


@runs_bp.get("")
def page(plan_id, task_id):
    return _render(plan_id, task_id)


@runs_bp.get("/<int:log_id>/edit")
def edit(plan_id, task_id, log_id):
    return _render(plan_id, task_id, "edit", log_id)


@runs_bp.post("/add")
@runs_bp.post("/<int:log_id>/edit")
def save(plan_id, task_id, log_id=None):
    mode = "add" if log_id is None else "edit"
    try:
        state = save_execution(
            plan_id, task_id, request.form.get("started_at", ""),
            request.form.get("ended_at", ""), request.form.get("blocker", ""),
            log_id=log_id, stamp=request.form.get("stamp"),
        )
    except StaleLog as exc:
        return _render(plan_id, task_id, mode, log_id, error=str(exc), status=409)
    except ValueError as exc:
        return _render(plan_id, task_id, mode, log_id, error=str(exc), status=400)
    except LookupError:
        abort(404)
    return _back(plan_id, task_id, state, log_id)


@runs_bp.get("/<int:log_id>/confirm-delete")
def confirm_delete(plan_id, task_id, log_id):
    return _render(plan_id, task_id, "delete", log_id)


@runs_bp.post("/<int:log_id>/delete")
def remove(plan_id, task_id, log_id):
    if request.form.get("confirm") != "yes" or not request.form.get("stamp"):
        return _render(plan_id, task_id, "delete", log_id,
                       error="기록 번호와 시간을 확인하고 삭제 확인란을 선택하세요.", status=400)
    try:
        delete_execution(plan_id, task_id, log_id, request.form["stamp"])
    except StaleLog as exc:
        return _render(plan_id, task_id, "delete", log_id, error=str(exc), status=409)
    except LookupError:
        abort(404)
    return _back(plan_id, task_id, "deleted")

"""회고 화면과 두 가지 저장 요청."""
from flask import Blueprint, abort, redirect, render_template, request, url_for
from review_store import Conflict, applied_notes, create_next_plan, read_review, save_review

reviews_bp = Blueprint("reviews", __name__, url_prefix="/plans/<int:plan_id>/review")
METRICS = {
    "planned": ("계획 수", "삭제하지 않은 할 일을 마감일과 번호 순으로 봅니다."),
    "completed": ("완료 수", "현재 완료 상태인 할 일과 완료 시각입니다."),
    "late": ("지연 수", "서울 기준 어제까지가 마감이고 아직 완료하지 않은 할 일입니다."),
    "blocked": ("막힘 수", "막힘 사유가 있는 할 일을 한 번씩 셉니다. 사유를 적은 구간만 표시합니다."),
    "expected_min": ("예상 시간", "할 일마다 예상 시간을 한 번씩 더합니다."),
    "actual_min": ("실제 시간", "실행 기록이 있는 할 일과 그 작업 구간을 모두 합산합니다."),
    "delta": ("실제 − 예상", "할 일별 실제 합계에서 예상을 뺍니다. 실행 내역이 없으면 실제는 0분입니다."),
}


@reviews_bp.app_context_processor
def plan_notes():
    if request.endpoint in ("home", "tasks.board", "reviews.page"):
        return {"applied_notes": applied_notes()}
    return {"applied_notes": {}}


@reviews_bp.before_request
def guard():
    if not 0 < request.view_args["plan_id"] < 2**63:
        abort(404)
    if request.method == "POST" and request.headers.get("Sec-Fetch-Site") == "cross-site":
        abort(403)


def _render(pid, error=None, status=200):
    args = request.args if request.method == "GET" else {}
    key = args.get("metric", "actual_min")
    if key not in METRICS:
        abort(404)
    period = {k: args[k] for k in ("start", "end") if args.get(k)}
    try:
        data = read_review(pid, **period)
    except LookupError:
        abort(404)
    except ValueError as exc:
        return str(exc), 400
    rows = data.pop("rows")
    if key in ("completed", "late", "blocked"):
        rows = [row for row in rows if row[key]]
    elif key == "actual_min":
        rows = [row for row in rows if row["logs"]]
    return render_template(
        "review.html", **data, evidence=rows, metric=key, metrics=METRICS,
        period=period, submitted=request.form, error=error,
        saved=args.get("saved") == "1" and data["review"] is not None,
    ), status


def _revision():
    value = request.form.get("revision", "")
    if not value.isdecimal() or len(value) > 18:
        raise ValueError("회고 번호를 확인하세요. 새로고침 후 다시 시도하세요.")
    return int(value)


@reviews_bp.get("")
def page(plan_id):
    return _render(plan_id)


@reviews_bp.post("/save")
def save(plan_id):
    try:
        save_review(plan_id, _revision(), request.form.get("improvement", ""))
    except LookupError:
        abort(404)
    except ValueError as exc:
        return _render(plan_id, str(exc), 409 if isinstance(exc, Conflict) else 400)
    return redirect(url_for("reviews.page", plan_id=plan_id, saved=1, _anchor="improve"), 303)


@reviews_bp.post("/next")
def apply_note(plan_id):
    try:
        new_id = create_next_plan(plan_id, _revision(), request.form)
    except LookupError:
        abort(404)
    except ValueError as exc:
        return _render(plan_id, str(exc), 409 if isinstance(exc, Conflict) else 400)
    return redirect(url_for("tasks.board", plan_id=new_id), 303)

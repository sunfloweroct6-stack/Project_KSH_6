from datetime import date
from flask_login import current_user
from flask import abort
from flask import Flask, redirect, render_template, request, url_for
from storage import read_plans, save_plan

from task_routes import tasks_bp
from execution_routes import runs_bp
from review_routes import reviews_bp
from diary_export import exports_bp
from auth_setup import init_auth
from account_routes import account_bp

app = Flask(__name__)
app.register_blueprint(tasks_bp)
app.register_blueprint(runs_bp)
app.register_blueprint(reviews_bp)
app.register_blueprint(exports_bp)

init_auth(app)
app.register_blueprint(account_bp)


@app.get("/")
def home():
    return render_template(
        "index.html",
        groups=read_plans(current_user.id)
    )


@app.post("/plans")
def submit():
    form = request.form

    try:
        plan_id = int(form.get("plan_id", "0"))
        version = int(form.get("version", "0"))

        start = date.fromisoformat(
            form.get("start_date", "")
        )

        end = date.fromisoformat(
            form.get("end_date", "")
        )

        minutes = int(form.get("expected_min", ""))

    except ValueError:
        return "날짜와 예상 시간을 확인하세요.", 400

    title = form.get("title", "").strip()
    rule = form.get("success_rule", "").strip()
    priority = form.get("priority", "")

    if not (1 <= len(title) <= 100):
        return "계획명은 1~100자로 작성하세요.", 400

    if not (1 <= len(rule) <= 300):
        return "성공 기준은 1~300자로 작성하세요.", 400

    if start > end:
        return "종료일은 시작일보다 빠를 수 없습니다.", 400

    if not 1 <= minutes <= 1000000:
        return "예상 시간을 확인하세요.", 400

    if priority not in ("높음", "보통", "낮음"):
        return "우선순위를 확인하세요.", 400

    if not (0 <= plan_id < 2**63 and 0 <= version < 2**63 - 1):
        return "계획 번호가 잘못됐습니다.", 400

    if (plan_id == 0) != (version == 0):
        return "계획 번호와 버전을 확인하세요.", 400

    fields = (
        title,
        start.isoformat(),
        end.isoformat(),
        priority,
        rule,
        minutes
    )

    try:
        saved_id = save_plan(
            plan_id,
            version,
            fields,
            user_id=current_user.id
        )

    except LookupError:
        abort(404)

    except ValueError as error:
        return str(error), 409

    return redirect(
        url_for("home", _anchor=f"plan-{saved_id}"),
        code=303
    )

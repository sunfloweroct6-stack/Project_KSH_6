"""Check URL ancestry and ownership before handling diary requests."""
from contextlib import closing
from flask import abort, request
from flask_login import current_user
from storage import connect


def check_resource():
    args = request.view_args or {}
    if "plan_id" not in args:
        return
    keys = ["plan_id", "task_id", "log_id"]
    if any(not 0 < args[k] < 2**63 for k in keys if k in args):
        abort(404)
    sql = "SELECT 1 FROM plans p"
    params = []
    if "task_id" in args:
        sql += " JOIN tasks t ON t.plan_id=p.id AND t.deleted_at IS NULL AND t.id=?"
        params.append(args["task_id"])
    if "log_id" in args:
        sql += " JOIN execution_logs l ON l.task_id=t.id AND l.id=?"
        params.append(args["log_id"])
    sql += " WHERE p.id=? AND p.user_id=?"
    with closing(connect()) as db:
        if not db.execute(sql, (*params, args["plan_id"], current_user.id)).fetchone():
            abort(404)


def check_plan(db, plan_id):
    """Recheck on the same transaction used for the operation."""
    if not db.execute("SELECT 1 FROM plans WHERE id=? AND user_id=?",
                      (plan_id, current_user.id)).fetchone():
        raise LookupError("계획을 찾을 수 없습니다.")

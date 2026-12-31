CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL COLLATE NOCASE UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    password_changed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY NOT NULL,
    user_id INTEGER NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_sessions_user
    ON sessions(user_id);

CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_plans_user
    ON plans(user_id, id);

CREATE TRIGGER IF NOT EXISTS plans_require_owner_insert
BEFORE INSERT ON plans
WHEN NEW.user_id IS NULL
BEGIN
    SELECT RAISE(ABORT, 'Plan owner required');
END;

CREATE TRIGGER IF NOT EXISTS plans_owner_immutable
BEFORE UPDATE OF user_id ON plans
WHEN NEW.user_id IS NOT OLD.user_id
BEGIN
    SELECT RAISE(ABORT, 'Plan owner cannot change');
END;

CREATE TABLE IF NOT EXISTS plan_versions (
    plan_id INTEGER NOT NULL REFERENCES plans(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    title TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL CHECK (end_date >= start_date),
    priority TEXT NOT NULL CHECK (priority IN ('높음','보통','낮음')),
    success_rule TEXT NOT NULL,
    expected_min INTEGER NOT NULL CHECK (expected_min > 0),
    saved_at TEXT NOT NULL,
    PRIMARY KEY (plan_id, version)
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,
    plan_id INTEGER NOT NULL REFERENCES plans(id),
    title TEXT NOT NULL CHECK (length(trim(title)) > 0),
    due_date TEXT NOT NULL,
    priority TEXT NOT NULL CHECK (
        priority IN ('높음','보통','낮음')
    ),
    tags TEXT NOT NULL DEFAULT '',
    expected_min INTEGER NOT NULL CHECK (expected_min > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_tasks_plan_due
    ON tasks(plan_id, deleted_at, due_date, id);

CREATE TABLE IF NOT EXISTS task_completions (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(id),
    completed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS execution_logs (
    id INTEGER PRIMARY KEY,
    task_id INTEGER NOT NULL REFERENCES tasks(id),
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    actual_min INTEGER NOT NULL CHECK (actual_min > 0),
    blocker TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (ended_at > started_at),
    UNIQUE (task_id, started_at, ended_at)
);

CREATE TABLE IF NOT EXISTS reviews (
    plan_id INTEGER PRIMARY KEY REFERENCES plans(id),
    improvement TEXT NOT NULL CHECK (length(trim(improvement)) BETWEEN 1 AND 200),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    saved_at TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    next_plan_id INTEGER UNIQUE REFERENCES plans(id),
    applied_at TEXT,
    CHECK (next_plan_id IS NULL OR next_plan_id <> plan_id),
    CHECK ((next_plan_id IS NULL) = (applied_at IS NULL))
);

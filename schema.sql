CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL
);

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

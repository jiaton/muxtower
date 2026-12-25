-- Fresh starts that failed on this node, until its hub has said that it took them (`sessions/fresh_failures.py`).
CREATE TABLE fresh_failures (
    id TEXT PRIMARY KEY, session_id TEXT NOT NULL, why TEXT NOT NULL, typed_at TEXT NOT NULL, failed_at TEXT NOT NULL
);

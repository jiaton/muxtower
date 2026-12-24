CREATE TABLE IF NOT EXISTS followups (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    instruction TEXT NOT NULL,
    delay_seconds INTEGER NOT NULL,
    next_run_at TEXT NOT NULL,
    runs_done INTEGER NOT NULL DEFAULT 0,
    max_runs INTEGER NOT NULL DEFAULT 1,
    repeat INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    last_error TEXT,
    last_fired_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_followups_due ON followups (status, next_run_at);
CREATE INDEX IF NOT EXISTS idx_followups_session ON followups (session_id, status);

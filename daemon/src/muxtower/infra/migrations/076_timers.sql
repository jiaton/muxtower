-- Timers: triggers that go off by the clock (`triggers/plans.py`). The plan is kept here and never in the trigger's
-- spec, which a daemon from before could not read, and with it none of its triggers. To such a daemon a timer is a
-- trigger for outside events whose secret nobody has, and an agent's own one waits for approval.
CREATE TABLE IF NOT EXISTS trigger_plans (
    trigger_id TEXT PRIMARY KEY,   -- a row whose trigger is gone (deleted by such a daemon) counts for nothing
    spec TEXT NOT NULL,            -- JSON: when, ends, tell
    zone TEXT NOT NULL,            -- IANA name
    whose TEXT NOT NULL,           -- owner | agent (one for its own session, which needs no approval)
    start TEXT NOT NULL,           -- where the grid of "every N" begins
    next_at TEXT,                  -- NULL: paused, ended, or nothing more to come
    runs INTEGER NOT NULL DEFAULT 0,  -- handed over by this plan, toward its end
    paused_by TEXT,
    ended_at TEXT,
    ended_why TEXT,
    failures INTEGER NOT NULL DEFAULT 0,  -- failed runs in a row
    pushed_at TEXT                 -- its last push of a plain finish
);
CREATE INDEX IF NOT EXISTS trigger_plans_by_next ON trigger_plans (next_at);
-- Each time a timer went off. The row is the claim of its planned time: there is no second one for it.
CREATE TABLE IF NOT EXISTS trigger_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger_id TEXT NOT NULL,
    name TEXT NOT NULL,            -- as its message says it
    number INTEGER,                -- given as it is handed over, never twice to one name
    by TEXT NOT NULL,              -- plan | now
    planned_at TEXT NOT NULL,
    session_id TEXT,
    state TEXT NOT NULL,           -- waiting | queued | typing | going | ended
    result TEXT,
    handed_at TEXT,
    ended_at TEXT,
    late INTEGER NOT NULL DEFAULT 0,
    reason TEXT,
    times INTEGER NOT NULL DEFAULT 1,
    detail TEXT,
    chain TEXT NOT NULL,           -- JSON: the triggers that led to it, itself last
    said TEXT,                     -- its agent's own word: nothing_new | done
    unread INTEGER NOT NULL DEFAULT 0,     -- its session was unread before it
    held_push INTEGER NOT NULL DEFAULT 0,  -- its finish is still to be pushed
    UNIQUE (trigger_id, planned_at)
);
-- One run at a time waits or goes.
CREATE UNIQUE INDEX IF NOT EXISTS trigger_runs_open ON trigger_runs (trigger_id) WHERE state != 'ended';
CREATE INDEX IF NOT EXISTS trigger_runs_by_trigger ON trigger_runs (trigger_id, id);
CREATE INDEX IF NOT EXISTS trigger_runs_by_session ON trigger_runs (session_id, id);
CREATE INDEX IF NOT EXISTS trigger_runs_by_name ON trigger_runs (name, number);
CREATE INDEX IF NOT EXISTS trigger_runs_by_state ON trigger_runs (state);
-- The run a task carries into its session. NULL: any other task.
ALTER TABLE team_tasks ADD COLUMN run_id INTEGER;
-- Its last turn that had nothing new: read up to here for its source's own unread flag, though nobody looked.
ALTER TABLE session_marks ADD COLUMN quiet_at TEXT

-- Triggers set off by what sessions do (`triggers/session_events.py`), on the hub alone. Their plan stands in
-- `trigger_plans` as a fourth kind, which an older daemon cannot read and never runs. These tables it ignores.
--
-- What sessions did, for each trigger it concerns: one row an event, however often it is seen. Kept as long as the run
-- that told of it.
CREATE TABLE IF NOT EXISTS trigger_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    what TEXT NOT NULL,            -- finished | needs_owner | failed | ended
    at TEXT NOT NULL,              -- the turn's own time where it has one, else when it was seen
    name TEXT NOT NULL,            -- the session's, as it was then
    line TEXT NOT NULL,            -- what the run's message says of it, emptied once that run is over
    chain TEXT NOT NULL,           -- JSON: the triggers that led to it
    round INTEGER NOT NULL DEFAULT 0,  -- 1: its own trigger is among them, by way of an agent's message
    run_id INTEGER,                -- the run that took it. NULL: none yet
    times INTEGER NOT NULL DEFAULT 1,  -- more than 1: it also stands for older ones that were let go
    UNIQUE (trigger_id, session_id, what, at)
);
CREATE INDEX IF NOT EXISTS trigger_events_by_run ON trigger_events (trigger_id, run_id);
-- What was told of each session that a trigger goes by, one mark for all of them (`sessions/finished.py`).
CREATE TABLE IF NOT EXISTS trigger_marks (
    session_id TEXT PRIMARY KEY,
    mark TEXT NOT NULL,            -- JSON. One that cannot be read counts as none
    seen_at TEXT NOT NULL          -- up to here it is known what it did: nothing from before is told to a newer trigger
);
-- What the present turn of a session came from.
CREATE TABLE IF NOT EXISTS session_causes (
    session_id TEXT PRIMARY KEY,
    chain TEXT NOT NULL,           -- JSON: the triggers that led to it
    direct INTEGER NOT NULL DEFAULT 0,  -- 1: the last step was a trigger, 0: an agent's own message
    wrote_at TEXT,                 -- the session's `owner_wrote_at` as last seen: another value, and the owner wrote
    owner_at TEXT,                 -- when that was seen to change, by the hub's clock. NULL: not seen to write since
                                   -- the hub knows it
    gone_at TEXT                   -- since when it is listed no more: after 30 days its row goes
);
-- Where a trigger stands that ran a lot without the owner.
CREATE TABLE IF NOT EXISTS trigger_nets (
    trigger_id TEXT PRIMARY KEY,
    owner_at TEXT,                 -- when the owner last changed it, let it go on or ran it
    slowed_since TEXT,             -- at most one run in 10 minutes since then
    hourly_since TEXT,             -- at most one an hour since then
    names TEXT NOT NULL DEFAULT '{}'  -- JSON: the sessions it names, by id, as each was last called
);
-- Which time within the hour a run's own work had come back to it, as it was handed over. NULL: it had not.
ALTER TABLE trigger_runs ADD COLUMN round INTEGER;
-- Whether another message came into its turn, written as it ends. NULL: not known, which counts as yes.
ALTER TABLE trigger_runs ADD COLUMN others INTEGER;
-- The triggers that led to a task, as it was sent: it may wait for hours. JSON, NULL: none.
ALTER TABLE team_tasks ADD COLUMN chain TEXT;

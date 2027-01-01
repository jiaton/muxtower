-- Sessions whose agent waits out a usage limit and goes on by itself (`sessions/limits_over.py`): what the hub needs to
-- tell, once, that the limit is over and nothing went on. Kept by the hub alone. 079 is left free. An older daemon
-- ignores it.
CREATE TABLE continues (
    session_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,           -- for a push when the session is not listed
    computer TEXT,                -- the node it runs on, null: the hub's own machine
    failed_since TEXT NOT NULL,   -- which failure (`TurnError.since`)
    until TEXT NOT NULL,
    by TEXT NOT NULL,             -- who makes it go on: 'agent'
    pushed_at TEXT,               -- "has not continued" was told, marked before the push goes
    away_at TEXT                  -- counted in the one push of its computer's absence, marked before too
);

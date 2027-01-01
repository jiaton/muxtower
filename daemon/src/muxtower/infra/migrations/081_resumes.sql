-- Sessions the owner asked to resume after a usage limit, which muxtower does by typing one line there
-- (`sessions/resumes.py`): a row a session, kept by the hub alone. Not in `continues`: an older daemon reads every row of
-- that, and would take these away. This table it ignores: nothing is typed then, and the session needs the owner.
CREATE TABLE resumes (
    session_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,             -- for a push when the session is not listed
    computer TEXT,                  -- the node it runs on, null: the hub's own machine
    failed_since TEXT NOT NULL,     -- which failure (`TurnError.since`)
    resets_at TEXT NOT NULL,        -- when its limit resets, as its agent said
    due_at TEXT NOT NULL,           -- when it goes, by the hub's clock
    state TEXT NOT NULL,            -- set | typing | typed | not_known | unsent | late
    at_once INTEGER NOT NULL DEFAULT 0, -- to go now and not at its limit's time: no later time of its plan moves it
    tapped_at TEXT NOT NULL,
    typed_at TEXT,                  -- marked before the call that types
    told TEXT NOT NULL DEFAULT '',  -- which pushes went (blocked, not_known, unsent, over, late), each marked before it goes
    away_at TEXT                    -- counted in the one push of its computer's absence, marked before too
);

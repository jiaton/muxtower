-- What sessions watch (`sessions/watches.py`), on the machine where the watch is held: a node keeps its own. An older
-- muxtower takes no notice of these tables.
CREATE TABLE IF NOT EXISTS watches (
    watcher TEXT NOT NULL,
    session_id TEXT NOT NULL,      -- the one it watches
    name TEXT NOT NULL,            -- as it was called then
    mark TEXT NOT NULL,            -- JSON: what the watcher was last told of it. One that cannot be read counts as none
    may_remind INTEGER NOT NULL,   -- 0: the watcher was told that it started it, or never is to be
    PRIMARY KEY (watcher, session_id)
);
-- The latest events of each watcher, with whether each was typed in. Their numbers only go up.
CREATE TABLE IF NOT EXISTS watch_events (
    number INTEGER PRIMARY KEY AUTOINCREMENT,
    watcher TEXT NOT NULL,
    at TEXT NOT NULL,
    line TEXT NOT NULL,
    delivered INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS watch_events_by_watcher ON watch_events (watcher, number);

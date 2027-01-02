-- The messages typed here, each by the key its sender gave it (`sessions/typed_keys.py`), on the machine of the pane:
-- asked again with the same key, none is typed twice. An older daemon ignores the table.
CREATE TABLE IF NOT EXISTS typed_keys (
    key TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0  -- 0: being typed, or this daemon stopped on the way: not known whether it went in
);

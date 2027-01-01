-- Which joining this computer's `direct:` device tokens were made for (`nodes/direct_keys.py`): one row, the sha256 of the
-- link token its hub gave it, or empty for no hub. No row yet: for none that is known. An older daemon ignores it.
CREATE TABLE direct_keys (
    only_row INTEGER PRIMARY KEY CHECK (only_row = 1),
    joining TEXT NOT NULL
);

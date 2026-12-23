-- What kind of message is held (`sessions/first_message.py`): NULL one held for a dialog, as before, 'first' a new
-- session's first message, which goes in by itself once its agent is ready, 'first_owner' one that waits for the owner.
-- `automatic` is 0 for both: a daemon older than this column, after a rollback, then leaves them to the owner.
ALTER TABLE held_inputs ADD COLUMN kind TEXT

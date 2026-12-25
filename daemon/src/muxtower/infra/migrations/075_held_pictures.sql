-- Whether a held message with pictures goes in by itself (1) or waits for the owner (0). NULL: as `automatic` and `kind`
-- say. Its body names the files of its pictures (`sessions/held_pictures.py`) in one entry of its `attachments`, which a
-- daemon from before takes for a file it does not have: it sends nothing of the message. For such a daemon, after a
-- rollback, `automatic` and `kind` say that the message waits for the owner.
ALTER TABLE held_inputs ADD COLUMN by_itself INTEGER;

-- An older daemon can recover a session under the same id without touching the held rows. Automatic delivery of a
-- pictured message or a follower of a pictured first message belongs only to the pane that held it.
ALTER TABLE held_inputs ADD COLUMN held_run TEXT

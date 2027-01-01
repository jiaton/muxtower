-- When the owner last wrote to a session's agent (`sessions/owner_words.py`). Nothing is known of before: its last
-- activity then. NULL, a row an older daemon made meanwhile: not known either, so its last activity counts.
ALTER TABLE sessions ADD COLUMN owner_wrote_at TEXT;
UPDATE sessions SET owner_wrote_at = COALESCE(activity_at, created_at);
-- A timer's run that starts its session fresh first (`triggers/fresh_runs.py`): marked before anything is typed, so that
-- it is never cleared twice. clearing | started | cleared | failed.
ALTER TABLE trigger_runs ADD COLUMN fresh TEXT;
ALTER TABLE trigger_runs ADD COLUMN fresh_at TEXT;
-- Why it waits or was skipped, where a daemon from before has no word for it: such a word in `reason` would end the run
-- there. `reason` is NULL then.
ALTER TABLE trigger_runs ADD COLUMN waits TEXT;
-- Run now: when the owner had last written in its session, as they saw it before they confirmed.
ALTER TABLE trigger_runs ADD COLUMN seen_wrote_at TEXT;
-- 1: this run started its session (`triggers/new_runs.py`), which muxtower archives one day. Never for a session that was
-- there before. `seen_wrote_at` of such a run: what its machine told of the owner's words as it was started.
ALTER TABLE trigger_runs ADD COLUMN made INTEGER NOT NULL DEFAULT 0;

-- The process a session's agent runs as, seen while its pane was there (`sessions/left_running.py`): its pid and what
-- tells it from a later process given that pid. NULL: never seen.
ALTER TABLE sessions ADD COLUMN agent_process TEXT;

-- Agents being stopped after their session was archived with its terminal closed: kept until the process is gone, so
-- that nothing starts the conversation again beside it, and a daemon restarted meanwhile finishes the stop.
CREATE TABLE ending_agents (
    session_id TEXT PRIMARY KEY,
    agent_id TEXT,
    runtime TEXT NOT NULL,
    process TEXT NOT NULL,
    grace_seconds REAL NOT NULL
)

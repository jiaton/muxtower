-- 1: no agent runs there, only its CLI's sign-in (`sessions/login.py`), which waits for the owner's code.
ALTER TABLE sessions ADD COLUMN login_terminal INTEGER NOT NULL DEFAULT 0

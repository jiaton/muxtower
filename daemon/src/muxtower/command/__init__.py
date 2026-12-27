"""The `muxtower` command's own way to its daemon: a Unix socket only this user can reach (`places.py`). What comes in
on it without a credential of its own is the command's (`listener.py`); the command opens it (`link.py`)."""

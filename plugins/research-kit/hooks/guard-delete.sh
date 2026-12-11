#!/bin/bash
# PreToolUse hook (matcher Bash|PowerShell): deny deleting commands. Allows only a teammate's
# read-only or temp-folder Bash line in a ledger repo (D-286; rk_hook.py, its one allow site,
# also says which other teammate lines it denies); the rest gets the normal permission flow.
# Thin wrapper (D-131): the rules live in rk_hook.py (guard-delete); this file only finds
# a Python 3. Without one: a systemMessage warning (exit 0), the guard is OFF (and the
# SessionStart hook says so in the session).
case "$0" in */*) here="${0%/*}" ;; *) here=. ;; esac
. "$here/find-python.sh" 2>/dev/null || { echo "research-kit: $here/find-python.sh not found, hook off" >&2; exit 0; }
rk_find_python || rk_no_python_guard
exec "${RK_PY[@]}" -I "$here/rk_hook.py" guard-delete

"""Fixed values that both packages need, or that files outside them share.

Only values: it imports the standard library only, so that a hook loads it
cheaply.
"""

from __future__ import annotations

import contextlib
import re
from pathlib import Path

# ---- sessions ------------------------------------------------------------------------
SID_ENV: str = "CLAUDE_CODE_SESSION_ID"
RK_SID_ENV: str = "RK_SESSION_ID"  # set by the hooks; read first (arch1-r6 I6)
# the session id lookup order; here, not in ledger: hook/ may not import it
# (D-288)
SID_CHAIN: tuple[str, ...] = (
    RK_SID_ENV, "OPENCODE_SESSION_ID", "CODEX_THREAD_ID", SID_ENV
)
# one record per session and teammate, appended by the hooks; never in git:
# its folder holds its own .gitignore (`*`), its paths name the home folder
# (D-539)
SESSIONS_REL: str = "pm/sessions/records.jsonl"


# ---- the output of a hook and of rk --------------------------------------------------
CEILING: int = 9500  # characters of one hook's output (Claude Code cuts at 10,000)


# ---- a shell line --------------------------------------------------------------------
ASSIGN: re.Pattern[str] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\[[^]]*\])?\+?=", re.A)


# ---- the harness capabilities --------------------------------------------------------
VERBS: tuple[str, ...] = ("ASK", "SPAWN", "MESSAGE", "ROSTER", "DONE", "WAIT")
FALLBACK: str = "none"
# what a harness does with no tier line of its CLI for the role (the one source:
# rk.py's tier_of reads it too)
NO_TIER: dict[str, str] = {
    "codex": "Codex picks the model",
    "opencode": "the subagent runs on the session's model",
    "vibe": "the worker runs on the session's model",
}


# ---- the core AGENTS.md --------------------------------------------------------------
CORE_MAX: int = 24576  # bytes of each variant: Codex reads 32 KiB, the appendix grows


# ---- the viewer ----------------------------------------------------------------------
NOTES_REL: str = "pm/viewer-notes.jsonl"
INBOX_REL: str = "pm/inbox.jsonl"
USER: str = "user"  # the viewer's author name; rk refuses it as --who
# where the viewer keeps its files, and so the user's visits; None without a home, as on
# Windows when USERPROFILE is not set
STATE_DIR: Path | None = None
with contextlib.suppress(RuntimeError):
    STATE_DIR = Path.home() / ".cache" / "research-kit" / "ui"

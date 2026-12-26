"""Which session is at work, and a new change in its name."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

from research_kit.scripts import constants, harness, ledger, windows
from research_kit.scripts.ledger import core, project

VIBE_WALK_MAX: int = 20  # parent pids `vibe_session` looks at


def make_event(
    who: str, ev: str, eid: str, fields: dict[str, object]
) -> core.change.Event:
    """A line of now, stamped with the kit, the session and the harness."""
    ts: str = datetime.now().astimezone().isoformat(timespec="seconds")
    out: core.change.Event = {
        "ts": ts,
        "who": who,
        "ev": ev,
        "id": eid,
        "f": fields,
        "kit": ledger.errors.kit_version(),
    }
    sid: str = session_id()
    if sid:
        out["sid"] = sid
    out["harness"] = harness.event_harness()
    return out


def session_id() -> str:
    """The calling session's id: the first non-blank variable of SID_CHAIN, else ''
    (the one lookup of the core, I6)."""
    for var in constants.SID_CHAIN:
        sid: str = os.environ.get(var, "").strip()
        if sid:
            return sid
    return ""


def vibe_session() -> str:
    """The id of the Vibe session this process runs under (0.3.5 W3, K1): from this
    process's parent upward, at most VIBE_WALK_MAX pids, the first one with a file of
    hook/vibe.py (`_vibe_sid`). '' when the parents cannot be had, or no pid has a
    usable file: never an id of another tool."""
    folder: Path | None = project.place.cache_folder()
    if folder is None:
        return ""
    parent: dict[int, int] | None = _parents()
    if parent is None:
        return ""
    pid: int = os.getppid()
    for _ in range(VIBE_WALK_MAX):
        if sid := _vibe_sid(folder / "vibe" / f"{pid}.json"):
            return sid
        if pid not in parent:
            break
        pid = parent[pid]
    return ""


def _parents() -> dict[int, int] | None:
    """The parent pid of every process, from Windows itself or by one
    `ps -A -o pid=,ppid=` call (2 s limit); None when that fails."""
    if ledger.constants.WINDOWS:
        return windows.parents() or None
    try:
        text: str = subprocess.check_output(
            ["ps", "-A", "-o", "pid=,ppid="], stderr=subprocess.DEVNULL, timeout=2,
            text=True, errors="replace",
        )
    except (OSError, subprocess.SubprocessError):  # no ps
        return None
    rows: list[list[str]] = [line.split() for line in text.splitlines()]
    return {
        int(cols[0]): int(cols[1]) for cols in rows
        if len(cols) == 2 and all(c.isascii() and c.isdigit() for c in cols)
    }


def _vibe_sid(path: Path) -> str:
    """The `session` string in a file of hook/vibe.py; '' without a usable one."""
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # no file, or one that is not JSON
        return ""
    sid: object = data.get("session") if isinstance(data, dict) else None
    return sid.strip() if isinstance(sid, str) else ""


def no_sid(run_from: str = "") -> str:
    """Why a claim has no session id. In a Vibe shell (VIBE_SESSION set, and rk found
    no session through its parent processes) the cause is the plugin's hooks, which
    wrote no session file; elsewhere the variables are unset, `run_from` says where."""
    if os.environ.get("VIBE_SESSION"):
        return (
            "rk found no Vibe session, so the research-kit plugin's hooks have not "
            "run in it: link the plugin (rk guide setup) and start a new session"
        )
    return f"no session id ({ledger.constants.SID_NAMES} unset){run_from}"

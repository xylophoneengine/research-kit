"""The record of each session and teammate in pm/sessions/records.jsonl: which
agent tool, its id, where its transcript is.

A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

from research_kit.scripts import constants, hook

# ---- session records (DB-265, D-532..D-535) -----------------------------------------


def _session_record(data: dict[str, object], teammate: bool) -> dict[str, object]:
    """The pm/sessions/records.jsonl line of the hook input's session, named by
    (harness, sid) (D-535). A teammate's sid is its agent_id, its parent the
    lead's id (parent_session_id, else session_id). Claude Code
    gives a named teammate's name as agent_type, agent_id `a<name>-<hex>`: that is
    its name (DB-275). opencode keeps no file: its export command instead."""
    harness: str = hook.base.harness_name()
    agent: str = hook.base.field(data, "agent_id").strip()
    sid: str = agent if teammate else hook.base.hook_sid(data)
    parent: str = hook.base.field(data, "parent_session_id") or hook.base.field(
        data, "session_id"
    )
    kind: str = hook.base.field(data, "agent_type")
    name: str = hook.base.field(data, "agent_name")
    named: bool = bool(kind) and agent.startswith(f"a{kind}-")
    if teammate and harness == "claude-code" and named:
        name = name or kind
    return {
        "t": datetime.now().astimezone().isoformat(timespec="seconds"),
        "sid": sid, "harness": harness, "role": "teammate" if teammate else "lead",
        "parent": parent if teammate and parent and parent != sid else None,
        "agent_id": agent or None, "name": name or None,
        "agent_type": kind or None,
        "transcript": _transcript(data, teammate) or None,
        "export": f"opencode session export {sid}" if harness == "opencode" else None,
        "cwd": hook.base.field(data, "cwd") or os.getcwd(),
    }


def _transcript(data: dict[str, object], teammate: bool) -> str:
    """Where the session's transcript is, '' when the input does not say. A lead's is
    its transcript_path (Claude Code, Codex: a file; Vibe: a folder). A teammate's is
    agent_transcript_path (SubagentStop), else under Codex at SubagentStart (the
    child's rollout; at the stop it is the parent's) and under Vibe (a child's folder)
    its transcript_path: Claude Code's is the lead's file there, so its start gets
    <lead file without .jsonl>/subagents/agent-<agent_id>.jsonl (DB-274)."""
    path: str = hook.base.field(data, "transcript_path")
    if not teammate:
        return path
    own: str = hook.base.field(data, "agent_transcript_path")
    harness: str = hook.base.harness_name()
    starts: bool = hook.base.field(data, "hook_event_name") == "SubagentStart"
    if own or harness == "vibe" or (harness == "codex" and starts):
        return own or path
    agent: str = hook.base.field(data, "agent_id").strip()
    if harness == "claude-code" and starts and agent and path.endswith(".jsonl"):
        return str(Path(path[:-6]) / "subagents" / f"agent-{agent}.jsonl")
    return ""


def _as_pane_teammate(
    rec: dict[str, object], data: dict[str, object], start: hook.base.Call | None
) -> None:
    """Turns the record of a session that starts (`start`, else None) in a pane of its
    own into a teammate's (D-804): its name, its team and, where its command line says
    it, its lead."""
    found: tuple[str, str, str] | None = start.pane(data) if start else None
    if found is None:
        return
    name, team, lead = found
    rec.update(
        role="teammate", agent_id=rec["sid"], name=name, team=team or None,
        parent=lead or None,
    )


def note_session(
    data: dict[str, object], teammate: bool, once: bool = False,
    start: hook.base.Call | None = None,
) -> None:
    """Append this session's (or teammate's) record to SESSIONS_REL where a ledger is
    (D-532, D-539). A marker <cache>/research-kit/seen/<harness>-<sid>.json keeps the
    transcript written, so that nothing is written twice (`_is_noted`). `once` (a tool
    call): an existing marker ends it, one stat, before any other file is read. A
    failure is one line on stderr, never the hook's. A teammate that finds no ledger or
    fails gets a marker with "off" (DB-267): its later calls stop there, so it looks for
    the repo once and prints once. A lead tries again at its next start. `start`, at a
    SessionStart: a teammate in a pane is recorded as one (`_as_pane_teammate`)."""
    marker: Path | None = None
    try:
        rec: dict[str, object] = _session_record(data, teammate)
        if not rec["sid"]:  # no id: nothing to name the record by
            return
        marker = hook.base.cache_file("seen", "", f"{rec['harness']}-{rec['sid']}")
        if marker is None:
            raise ValueError(f"no plain file name or no home for id {rec['sid']!r}")
        if once and marker.exists():
            return
        if not teammate:  # a lead's start prunes markers older than 30 days
            hook.base.prune_kit_states(marker.parent)
        if _is_noted(data, rec, hook.base.cached(marker)):
            return
        seen: dict[str, object] = {"transcript": rec["transcript"] or ""}
        store: Path | None = _records_file(data)
        if store is not None:
            _as_pane_teammate(rec, data, start)  # only now: it costs a ps
            _append_record(store, rec)
            hook.base.write_json(marker, seen)
        elif teammate:
            hook.base.write_json(marker, {**seen, "off": "no ledger"})
    except Exception as e:  # noqa: BLE001 - a record never fails the hook (spec B)
        print(f"[research-kit] session record not written: {e}", file=sys.stderr)
        if teammate and marker is not None:
            hook.base.write_json(
                marker, {"transcript": "", "off": str(e)[:200] or "failed"}
            )


def _is_noted(
    data: dict[str, object], rec: dict[str, object], seen: dict[str, object]
) -> bool:
    """Whether record `rec` needs no line, given the marker `seen`: the transcript is
    the one written, or none (a resume); a new one is a new line (a teammate's at its
    stop). Nor does Claude Code's prompt_suggestion helper, which only stops, typeless
    (DB-273): a real child always had its start (and marker) first."""
    if seen:
        path: object = rec["transcript"]
        return bool(seen.get("off")) or not path or seen.get("transcript") == path
    return (
        rec["role"] == "teammate" and rec["harness"] == "claude-code"
        and not rec["agent_type"]
        and hook.base.field(data, "hook_event_name") == "SubagentStop"
    )


def _records_file(data: dict[str, object]) -> Path | None:
    """The file rk stage-sessions reads; None without a ledger."""
    repo: Path | None = hook.base.repo_of(hook.base.project(data))
    return repo and repo / constants.SESSIONS_REL


def _append_record(store: Path, rec: dict[str, object]) -> None:
    """Adds the line of `rec` to `store`. The folder's own .gitignore (`*`) is written
    first whenever it is missing, so no repo commits the records' home paths, synced or
    not (D-539: one mechanism, no rk sync needed)."""
    store.parent.mkdir(exist_ok=True)
    ignore: Path = store.parent / ".gitignore"
    if not ignore.is_file():
        ignore.write_text("*\n", encoding="utf-8")
    fd: int = os.open(  # one write of one line: appends do not interleave
        store, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600,
    )
    try:
        os.write(fd, (json.dumps(rec) + "\n").encode("utf-8"))
    finally:
        os.close(fd)

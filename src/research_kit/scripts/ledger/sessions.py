"""The chats of a stage.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import functools
import itertools
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from research_kit.scripts import ledger

# one record per session and teammate, appended by the hooks (hook/session.py
# SESSIONS_REL); never in git: its folder holds its own .gitignore (`*`), its paths name
# the home folder (D-539)
SESSIONS_REL: str = "pm/sessions/records.jsonl"
BIG_TRANSCRIPT: int = 100_000_000  # bytes: the close guide's size check (push limit)


# ---- stage sessions (DB-265, D-532..D-535) -------------------------------------


def session_records(repo: Path) -> list[dict[str, object]]:
    """The records of pm/sessions/records.jsonl (the hooks append one per session and
    teammate at its start, hook/session.py `_note_session`), in file order; [] for no
    file. A line that is no JSON object is skipped."""
    try:
        raw: bytes = (repo / SESSIONS_REL).read_bytes()
    except FileNotFoundError:
        return []
    out: list[dict[str, object]] = []
    for line in raw.splitlines():
        try:
            obj: object = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def stage_sessions(
    events: list[tuple[int, dict[str, object]]],
    stage: str,
    state: dict[str, ledger.model.Entry],
) -> list[tuple[str, str]]:
    """(harness, sid) of every session of `stage`, first seen first: the session of
    each of its claims (with the claim event's harness) and the writer of each event
    of the stage or of its entries (id `stage`, f.stage `stage`, or an id whose entry
    in `state` is of `stage` now). harness '' for an event written before events
    carried it; such a pair goes when the same sid is also seen with a harness."""
    seen: dict[tuple[str, str], None] = {}
    for _, ev in events:
        f: object = ev.get("f")
        fields: dict[str, object] = f if isinstance(f, dict) else {}
        e: ledger.model.Entry | None = state.get(str(ev.get("id")))
        if ev.get("id") != stage and fields.get("stage") != stage and not (
            e is not None and e.stage == stage
        ):
            continue
        tool: object = ev.get("harness")
        claimed: object = fields.get("session") if ev.get("ev") == "claim" else None
        for sid in (claimed, ev.get("sid")):
            if isinstance(sid, str) and sid.strip():
                seen[(tool if isinstance(tool, str) else "", sid.strip())] = None
    named: set[str] = {s for h, s in seen if h}
    return [(h, s) for h, s in seen if h or s not in named]


def _merged(recs: list[dict[str, object]], key: str) -> list[dict[str, object]]:
    """`recs` merged by the value of `key` (first seen first); a later record's
    non-empty fields win (a teammate's start line, then its stop line with the
    transcript)."""
    out: dict[str, dict[str, object]] = {}
    for r in recs:
        k: str = str(r.get(key))
        out[k] = {**out.get(k, {}), **{f: v for f, v in r.items() if v}}
    return list(out.values())


def _size(path: Path) -> int | None:
    """Bytes of a transcript: a file's size, a folder's files summed (Vibe keeps a
    session as a folder); None when there is neither."""
    if path.is_file():
        return path.stat().st_size
    if not path.is_dir():
        return None
    return sum(
        os.path.getsize(os.path.join(d, n))
        for d, _, names in os.walk(path) for n in names
        if os.path.isfile(os.path.join(d, n))
    )


def _session_row(r: dict[str, object], who: str) -> str:
    """One row of rk stage-sessions: harness, role, `who`, then the transcript with
    exists yes/no, its size and a flag over 100 MB; else the export command."""
    head: str = f"{r.get('harness') or '-'}  {r.get('role')}  {who}"
    path: object = r.get("transcript")
    if isinstance(path, str) and path:
        size: int | None = _size(Path(path))
        if size is None:
            return f"{head}  {path}  exists no"
        big: str = "  OVER 100 MB" if size > BIG_TRANSCRIPT else ""
        return f"{head}  {path}  exists yes  {size / 1e6:.1f} MB{big}"
    export: object = r.get("export")
    if isinstance(export, str) and export:
        return f"{head}  export: {export}"
    return f"{head}  no transcript recorded"


def _chat_folders(repo: Path, near: Path | None = None) -> list[Path]:
    """The folders that hold Claude Code's chats of this project: `near`, then those
    beside it (no `near`: in projects/ of $CLAUDE_CONFIG_DIR, else ~/.claude) named
    after the main checkout `repo` or a path below it, where a session in a worktree
    keeps its chat; the name is the path with a - for all but letters and digits."""
    conf: str = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    top: Path = near.parent if near else Path(conf) / "projects"
    name: str = re.sub(r"[^A-Za-z0-9]", "-", str(repo))
    try:
        beside: list[Path] = sorted(
            d for d in top.iterdir()
            if d != near and (d.name == name or d.name.startswith(f"{name}-"))
        )
    except OSError:  # no such folder: Claude Code never ran here
        beside = []
    return [near, *beside] if near else beside


@functools.cache
def _chat_head(path: Path) -> tuple[str, str, str]:
    """(team, teammate, start) of a Claude Code chat file from its first 40 lines: the
    first line with a `teamName` (line 6 to 8 in 105 files of six weeks, 2026-12-22)
    and the first `timestamp`; '' for what is not there or not readable."""
    start: str = ""
    try:
        with path.open("rb") as fh:
            for raw in itertools.islice(fh, 40):
                try:
                    obj: object = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    continue
                start = start or str(obj.get("timestamp") or "")
                if obj.get("teamName"):
                    return str(obj["teamName"]), str(obj.get("agentName") or ""), start
    except OSError:
        pass
    return "", "", start


def _chat_record(role: str, path: Path, **more: object) -> dict[str, object]:
    """A record as `session_records` gives it, for a chat file found by a search."""
    return {"sid": path.stem, "harness": "claude-code", "role": role,
            "transcript": str(path), **more}


def _moment(stamp: str) -> float:
    """The `timestamp` of a chat's line in seconds; 0.0 for none or another format."""
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _started(chat: Path) -> list[tuple[str, float]]:
    """(agent id, time) of each teammate the lead of `chat` started, from the results
    of its Agent calls; for one in a pane the id is <name>@<team>. A lead's chat may
    have 200 MB: only lines with a `team_name` are parsed."""
    out: list[tuple[str, float]] = []
    try:
        with chat.open("rb") as fh:
            for raw in fh:
                if b'"team_name"' not in raw:
                    continue
                try:
                    obj: Any = json.loads(raw)
                    who: str = str(obj["toolUseResult"]["agent_id"])
                    out.append((who, _moment(str(obj.get("timestamp")))))
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:  # the chat is gone
        pass
    return out


def pane_mates(leads: dict[str, list[Path]], repo: Path) -> list[dict[str, object]]:
    """Records of the teammates of the Claude Code `leads` (id: its chats) that ran in
    a pane, by start (DB-298): each is a session of its own whose chat names its team
    and its name there; its own record calls it a lead and names no parent. Its lead is
    the one whose chat says it started that name in that team, of several the nearest
    in time: after a /clear the lead has a new id, its team keeps the old one. Else it
    is the lead the team is named after, session-<first 8 of its id>. A file last
    changed before a lead's chat began is not for that lead (not before its record:
    that may be hours late)."""
    folders: dict[Path, None] = {}
    began: dict[str, float] = {}
    named: dict[str, list[tuple[str, float]]] = {}
    for lead, own in leads.items():
        began[lead] = min((_moment(_chat_head(c)[2]) for c in own), default=0.0)
        for chat in own:
            if chat.parent not in folders:
                folders.update(dict.fromkeys(_chat_folders(repo, chat.parent)))
            if _chat_head(chat)[0]:  # a teammate itself: it starts none in a pane
                continue
            for who, at in _started(chat):
                named.setdefault(who, []).append((lead, at))
    found: list[tuple[str, dict[str, object]]] = []
    for path in (p for d in folders for p in d.glob("*.jsonl")):
        try:
            changed: float = path.stat().st_mtime
        except OSError:  # removed a moment ago
            continue
        able: list[str] = [s for s in leads if s != path.stem and began[s] <= changed]
        if not able:
            continue
        team, name, start = _chat_head(path)
        born: float = _moment(start) or changed
        mine: list[str] = [s for _, s in sorted((
            (abs(born - at), s) for s, at in named.get(f"{name}@{team}", ())
            if s in able and began[s] <= born  # not the same name before a /clear
        ), key=lambda x: x[0])] or [s for s in able if team == f"session-{s[:8]}"]
        if mine:
            found.append((start, _chat_record(
                "teammate", path, parent=mine[0], agent_id=path.stem, name=name)))
    return [r for _, r in sorted(found, key=lambda x: (x[0], str(x[1]["sid"])))]


def _helper_records(chat: Path) -> list[dict[str, object]]:
    """Records of the helpers that ran inside the Claude Code session of `chat`, by
    their files agent-<agent id>.jsonl in <sid>/subagents/ beside it, those of a
    Workflow in workflows/<run>/ there."""
    below: Path = chat.with_suffix("") / "subagents"
    return [
        _chat_record("teammate", f, sid=f.stem[6:], agent_id=f.stem[6:],
                     parent=chat.stem)
        for deep in ("", "workflows/*/")
        for f in sorted(below.glob(f"{deep}agent-*.jsonl"))
    ]


@functools.cache
def _own_calls(log: Path) -> tuple[float, ...]:
    """When Claude Code made a recap ("The user stepped away ...") or a compact in a
    session: calls of its own that start a helper and write no chat, only lines in
    subagents/model-calls/calls.jsonl.record (`log`) with that source. The format is
    Claude Code's own, seen in versions 2.1.353 to 2.1.355; other lines are skipped."""
    out: list[float] = []
    try:
        lines: list[bytes] = log.read_bytes().splitlines()
    except OSError:
        return ()
    for raw in lines:
        try:
            obj: Any = json.loads(raw)
            if obj["attachment"]["source"] in ("recap", "compact"):
                at: str = obj["timestamp"].replace("Z", "+00:00")
                out.append(datetime.fromisoformat(at).timestamp())
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return tuple(out)


def _is_own_call(r: dict[str, object]) -> bool:
    """Whether helper record `r` is a call of Claude Code's own (`_own_calls`), not a
    lost chat: its file does not exist and such a call was made within 5 seconds of
    its start. Web calls do not count: they lie as close to helpers with a chat."""
    path: Path = Path(str(r.get("transcript") or ""))
    if r.get("harness") != "claude-code" or path.suffix != ".jsonl" or path.exists():
        return False
    try:
        start: float = datetime.fromisoformat(str(r.get("t"))).timestamp()
    except ValueError:
        return False
    log: Path = path.parent / "model-calls" / "calls.jsonl.record"
    return any(abs(start - at) <= 5 for at in _own_calls(log))


def _cmd_stage_sessions(a: argparse.Namespace) -> int:
    """rk stage-sessions S-n (D-532): each session of the stage with its teammates and
    the transcript each recorded at its start, for Claude Code also what no record
    names: a lead's chat by its id, teammates that ran in a pane, the helpers of both
    (DB-298); writes nothing."""
    repo: Path = ledger.inputs._repo(a)
    events: list[tuple[int, dict[str, object]]] = ledger.store.read_events(repo)
    state: dict[str, ledger.model.Entry] = ledger.model.fold(events)
    stage: str = ledger.model.resolve(state, a.id, stage=True)
    recs: list[dict[str, object]] = session_records(repo)
    pairs: list[tuple[str, str]] = stage_sessions(events, stage, state)

    def records_of(role: str, h: str, sid: str) -> list[dict[str, object]]:
        """The records of `role` with `sid`; with harness `h` unless it is ''."""
        return [
            r for r in recs if r.get("role") == role and r.get("sid") == sid
            and (not h or r.get("harness") == h)
        ]

    def below(sid: str, tool: str) -> list[dict[str, object]]:
        """The teammates of session `sid` of harness `tool`, one record for each."""
        return _merged([
            x for x in recs if x.get("role") == "teammate"
            and x.get("parent") == sid and x.get("harness") == tool
        ], "agent_id")

    def show_mates(sid: str, tool: str) -> None:
        """Print the teammates of a lead, below one that ran in a pane its helpers."""
        for r in below(sid, tool):
            print("  " + _session_row(r, str(r.get("name") or r.get("agent_id"))))
            for k in below(str(r["sid"]), tool) if r.get("sid") in heads else ():
                print("    " + _session_row(k, str(k.get("name") or k.get("agent_id"))))

    searched: dict[str, list[Path]] = {}  # Claude Code's leads: where each chat is
    for h, sid in pairs:
        if h not in ("", "claude-code") or records_of("teammate", h, sid):
            continue
        if not records_of("lead", h, sid):
            chats: list[Path] = [d / f"{sid}.jsonl" for d in _chat_folders(repo)]
            there: list[Path] = [c for c in chats if c.is_file()]
            recs += [_chat_record("lead", c) for c in there]
            searched[sid] = there or chats  # gone: its teammates may still be there
        else:
            searched[sid] = list(dict.fromkeys(
                Path(str(r["transcript"]))
                for r in records_of("lead", "claude-code", sid) if r.get("transcript")
            ))
        for chat in searched[sid]:
            recs += _helper_records(chat)
    panes: list[dict[str, object]] = pane_mates(searched, repo)
    recs += panes
    for p in panes:
        recs += _helper_records(Path(str(p["transcript"])))
    heads: set[str] = {s for h, s in pairs if records_of("lead", h, s)}
    heads |= {*searched, *(str(p["sid"]) for p in panes)}  # theirs stand below them
    recs = [r for r in recs if r.get("parent") not in heads or not _is_own_call(r)]
    pairs = [  # a teammate's own id (its shell's rk writes): listed under its lead;
        # a worker's worker (its parent a teammate) keeps its own row (DB-270 N1)
        (h, s) for h, s in pairs
        if not any(r.get("parent") in heads for r in records_of("teammate", h, s))
    ]
    lone: int = sum(  # a teammate row whose lead is not of the stage (DB-270 N3)
        1 for h, s in pairs
        if not records_of("lead", h, s) and records_of("teammate", h, s)
    )
    print(f"{stage}: {len(pairs) - lone} sessions (its claims and events); records: "
          f"{SESSIONS_REL}")
    for h, sid in pairs:
        leads: list[dict[str, object]] = records_of("lead", h, sid)
        if not leads:
            mates: list[dict[str, object]] = records_of("teammate", h, sid)
            for r in _merged(mates, "agent_id"):  # its lead is not of the stage
                print(_session_row(r, str(r.get("name") or r.get("agent_id"))))
            if not mates:
                print(f"{h or '-'}  lead  {sid}  no record")
                show_mates(sid, "claude-code")  # only there they are searched for
            continue
        found: list[str] = sorted({str(r.get("harness")) for r in leads})
        if len(found) > 1:  # an old event names no harness: every match is shown
            print(f"note: {sid} has records of {', '.join(found)}: check which ran it")
        for hv in found:
            mine: list[dict[str, object]] = [x for x in leads if x.get("harness") == hv]
            for r in _merged(mine, "transcript"):
                print(_session_row(r, sid))
            show_mates(sid, hv)
    return 0


def _code(st: ledger.model.Entry) -> str:
    """A stage's code (`03b` of `03b-paper-x`); its id for a title without one."""
    return st.title.split("-", 1)[0] if ledger.model.STAGE_RE.match(st.title) else st.id


def token(state: dict[str, ledger.model.Entry], sess: str) -> str:
    """The file token of session `sess` (D-154, R7): the code of the stage it
    claims, else its short token (`sid_token`); '' without an id."""
    mine: ledger.model.Entry | None = ledger.model._claimed(state, sess)
    return _code(mine) if mine is not None else ledger.model.sid_token(sess)


def _cmd_token(a: argparse.Namespace) -> int:
    """Read-only: the calling session's file token (nothing without a session
    id); --stages: `S-n <code> <claiming session's token or ->` per open stage
    (hooks)."""
    state: dict[str, ledger.model.Entry] = ledger.store.load(ledger.inputs._repo(a))
    if not a.stages:
        tok: str = token(state, ledger.model.session_id())
        if tok:
            print(tok)
        return 0
    for st in sorted(state.values(), key=lambda x: x.lines[0]):
        if st.type == "stage" and st.status == "open":
            print(f"{st.id} {_code(st)} {ledger.model.sid_token(st.claim) or '-'}")
    return 0

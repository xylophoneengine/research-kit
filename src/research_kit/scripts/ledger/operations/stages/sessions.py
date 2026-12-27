"""rk stage-sessions and rk token: the chats of a stage, the file token of a session.

A part of the ledger store: __init__.py lists all of them.

A session is a pair (harness, id). What a session is and where its chat lies stands in
the records that the hooks write at its start (also for a teammate in a pane, D-804);
for Claude Code the chats without a record, or recorded before that, are searched for
(DB-298). `StageChats` joins the two for one stage.
"""

from __future__ import annotations

import argparse
import functools
import itertools
import json
import os
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import TypedDict

from research_kit.scripts import constants, ledger
from research_kit.scripts.ledger import arguments, core, persistence, project
from research_kit.scripts.ledger.core import entry_types

BIG_TRANSCRIPT: int = 100_000_000  # bytes: the close guide's size check (push limit)
Record = dict[str, object]  # a session or teammate, as the hooks write it


# ---- what the ledger and the records say (DB-265, D-532..D-535) ---------------------


def session_records(repo: Path) -> list[Record]:
    """The records of pm/sessions/records.jsonl (the hooks append one per session and
    teammate at its start, hook/records.py `note_session`), in file order; [] for no
    file. A line that is no JSON object is skipped."""
    try:
        raw: bytes = (repo / constants.SESSIONS_REL).read_bytes()
    except FileNotFoundError:
        return []
    out: list[Record] = []
    for line in raw.splitlines():
        try:
            obj: object = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def stage_sessions(
    events: entry_types.stage.Events, stage: str, state: core.entry.State
) -> list[tuple[str, str]]:
    """(harness, sid) of every session of `stage`, first seen first: the session of
    each of its claims (with the claim event's harness) and the writer of each of its
    events (`_of_stage`). harness '' for an event written before events carried it;
    such a pair goes when the same sid is also seen with a harness."""
    seen: dict[tuple[str, str], None] = {}
    for _, ev in events:
        if not _of_stage(ev, stage, state):
            continue
        tool: object = ev.get("harness")
        claimed: object = None
        if ev.get("ev") == "claim":
            claimed = entry_types.stage.fields_of(ev).get("session")
        for sid in (claimed, ev.get("sid")):
            if isinstance(sid, str) and sid.strip():
                seen[(tool if isinstance(tool, str) else "", sid.strip())] = None
    named: set[str] = {s for h, s in seen if h}
    return [(h, s) for h, s in seen if h or s not in named]


def _of_stage(ev: dict[str, object], stage: str, state: core.entry.State) -> bool:
    """Whether an event is one of `stage` or of its entries: of the stage itself, one
    that puts an entry into it, or one on an entry that is in it now."""
    if ev.get("id") == stage or entry_types.stage.fields_of(ev).get("stage") == stage:
        return True
    e: core.entry.Entry | None = state.get(str(ev.get("id")))
    return e is not None and e.stage == stage


def _merged(recs: list[Record], key: str) -> list[Record]:
    """`recs` merged by the value of `key` (first seen first); a later record's
    non-empty fields win (a teammate's start line, then its stop line with the
    transcript)."""
    out: dict[str, Record] = {}
    for r in recs:
        k: str = str(r.get(key))
        out[k] = {**out.get(k, {}), **{f: v for f, v in r.items() if v}}
    return list(out.values())


# ---- a chat of Claude Code ----------------------------------------------------------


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


def _chat_record(role: str, path: Path, **more: object) -> Record:
    """A record as `session_records` gives it, for a chat file found by a search."""
    return {
        "sid": path.stem, "harness": "claude-code", "role": role,
        "transcript": str(path), **more,
    }


def _moment(stamp: str) -> float:
    """The `timestamp` of a chat's line in seconds; 0.0 for none or another format."""
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


# ---- teammates that ran in a pane ---------------------------------------------------


class _ChatLine(TypedDict, total=False):
    """The fields that rk reads of a line in a chat or call log of Claude Code; a line
    without one of them is skipped."""

    timestamp: str
    toolUseResult: dict[str, object]  # of an Agent call: agent_id
    attachment: dict[str, object]  # of a call of Claude Code's own: source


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
                    obj: _ChatLine = json.loads(raw)
                    who: str = str(obj["toolUseResult"]["agent_id"])
                    out.append((who, _moment(str(obj.get("timestamp")))))
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:  # the chat is gone
        pass
    return out


class PaneLeads:
    """The Claude Code leads of a stage and whom they started in a pane. A teammate in a
    pane is a session of its own: its chat names its team and its name there, its record
    from before D-804 calls it a lead and names no parent."""

    def __init__(self, leads: dict[str, list[Path]], repo: Path) -> None:
        """Reads the chats of `leads` (id: its chats)."""
        self.began: dict[str, float] = {}
        self.folders: dict[Path, None] = {}  # where chats of the project lie
        self.started: dict[str, list[tuple[str, float]]] = {}  # agent id: lead, time
        for lead, own in leads.items():
            starts: list[float] = [_moment(_chat_head(c)[2]) for c in own]
            self.began[lead] = min(starts, default=0.0)
            for chat in own:
                if chat.parent not in self.folders:
                    near: list[Path] = _chat_folders(repo, chat.parent)
                    self.folders.update(dict.fromkeys(near))
                if _chat_head(chat)[0]:  # a teammate itself: it starts none in a pane
                    continue
                for who, at in _started(chat):
                    self.started.setdefault(who, []).append((lead, at))

    def mate(self, path: Path) -> tuple[str, Record] | None:
        """(start, record) of the teammate whose chat is `path`; None when no lead here
        has it. A file last changed before a lead's chat began is not for that lead
        (not before its record: that may be hours late)."""
        try:
            changed: float = path.stat().st_mtime
        except OSError:  # removed a moment ago
            return None
        able: list[str] = [
            s for s, began in self.began.items() if s != path.stem and began <= changed
        ]
        if not able:
            return None
        team, name, start = _chat_head(path)
        lead: str | None = self._lead_of(name, team, _moment(start) or changed, able)
        if lead is None:
            return None
        return start, _chat_record(
            "teammate", path, parent=lead, agent_id=path.stem, name=name
        )

    def _lead_of(
        self, name: str, team: str, born: float, able: list[str]
    ) -> str | None:
        """The one of `able` whose chat says it started that name in that team, of
        several the nearest in time: after a /clear the lead has a new id, its team
        keeps the old one. Else the lead the team is named after, session-<first 8 of
        its id>."""
        near: list[tuple[float, str]] = [
            (abs(born - at), s) for s, at in self.started.get(f"{name}@{team}", ())
            if s in able and self.began[s] <= born  # not the same name before a /clear
        ]
        if near:
            return min(near, key=lambda x: x[0])[1]
        return next((s for s in able if team == f"session-{s[:8]}"), None)


def pane_mates(leads: dict[str, list[Path]], repo: Path) -> list[Record]:
    """Records of the teammates of the Claude Code `leads` (id: its chats) that ran in
    a pane, by start (DB-298)."""
    known: PaneLeads = PaneLeads(leads, repo)
    found: list[tuple[str, Record]] = [
        mate for folder in known.folders for path in folder.glob("*.jsonl")
        if (mate := known.mate(path)) is not None
    ]
    return [r for _, r in sorted(found, key=lambda x: (x[0], str(x[1]["sid"])))]


# ---- helpers that ran inside a session ----------------------------------------------


def _helper_records(chat: Path) -> list[Record]:
    """Records of the helpers that ran inside the Claude Code session of `chat`, by
    their files agent-<agent id>.jsonl in <sid>/subagents/ beside it, those of a
    Workflow in workflows/<run>/ there."""
    below: Path = chat.with_suffix("") / "subagents"
    return [
        _chat_record(
            "teammate", f, sid=f.stem[6:], agent_id=f.stem[6:], parent=chat.stem
        )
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
            obj: _ChatLine = json.loads(raw)
            if obj["attachment"]["source"] in ("recap", "compact"):
                at: str = obj["timestamp"].replace("Z", "+00:00")
                out.append(datetime.fromisoformat(at).timestamp())
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return tuple(out)


def _is_own_call(r: Record) -> bool:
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


# ---- the rows of rk stage-sessions --------------------------------------------------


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


def _session_row(r: Record, who: str) -> str:
    """One row: harness, role, `who`, then the transcript with exists yes/no, its size
    and a flag over 100 MB; else the export command."""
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


def _mate_row(r: Record) -> str:
    """The row of a teammate, by its name or its agent id."""
    return _session_row(r, str(r.get("name") or r.get("agent_id")))


class StageChats:
    """The sessions of a stage, each with its teammates and the transcripts."""

    def __init__(self, repo: Path, ref: str) -> None:
        """Reads the ledger and the records, searches for what no record names; `ref`
        names the stage."""
        events: entry_types.stage.Events = persistence.reading.read_events(repo)
        state: core.entry.State = entry_types.fold.fold(events)
        self.stage: str = entry_types.naming.resolve(state, ref, stage=True)
        self.recs: list[Record] = session_records(repo)
        self.pairs: list[tuple[str, str]] = stage_sessions(events, self.stage, state)
        searched: dict[str, list[Path]] = self._search_leads(repo)
        # what a start recorded counts (D-804), the search adds what it left out
        recorded: set[object] = {
            r.get("sid") for r in self.recs
            if r.get("role") == "teammate" and r.get("parent")
        }
        self.recs += [
            r for r in pane_mates(searched, repo) if r["sid"] not in recorded
        ]
        sids: set[object] = {s for _, s in self.pairs}
        panes: list[Record] = _merged([  # a pane teammate's chat is named by its id
            r for r in self.recs if r.get("role") == "teammate"
            and Path(str(r.get("transcript"))).stem == r.get("sid")
            and (r.get("parent") in searched or r.get("sid") in sids)
        ], "sid")
        for p in panes:
            self.recs += _helper_records(Path(str(p["transcript"])))
        # the sessions whose teammates stand below them
        self.heads: set[str] = {
            *(s for h, s in self.pairs if self._records("lead", h, s)),
            *searched,
            *(str(p["sid"]) for p in panes),
        }
        self.recs = [
            r for r in self.recs
            if r.get("parent") not in self.heads or not _is_own_call(r)
        ]
        self.pairs = [  # a teammate's own id (its shell's rk writes): listed under its
            # lead; a worker's worker (its parent a teammate) keeps its own row (DB-270
            # N1)
            (h, s) for h, s in self.pairs
            if not any(
                r.get("parent") in self.heads for r in self._records("teammate", h, s)
            )
        ]

    def _records(self, role: str, h: str, sid: str) -> list[Record]:
        """The records of `role` with `sid`; with harness `h` unless it is ''."""
        return [
            r for r in self.recs if r.get("role") == role and r.get("sid") == sid
            and (not h or r.get("harness") == h)
        ]

    def _search_leads(self, repo: Path) -> dict[str, list[Path]]:
        """Claude Code's leads and where the chats of each are; adds a record for a lead
        without one, by its id, and for the helpers of each."""
        searched: dict[str, list[Path]] = {}
        for h, sid in self.pairs:
            if h not in ("", "claude-code") or self._records("teammate", h, sid):
                continue
            if self._records("lead", h, sid):
                searched[sid] = list(dict.fromkeys(
                    Path(str(r["transcript"]))
                    for r in self._records("lead", "claude-code", sid)
                    if r.get("transcript")
                ))
            else:
                chats: list[Path] = [d / f"{sid}.jsonl" for d in _chat_folders(repo)]
                there: list[Path] = [c for c in chats if c.is_file()]
                self.recs += [_chat_record("lead", c) for c in there]
                searched[sid] = there or chats  # gone: its teammates may still be there
            for chat in searched[sid]:
                self.recs += _helper_records(chat)
        return searched

    def rows(self) -> Iterator[str]:
        """What rk stage-sessions prints, line by line."""
        lone: int = sum(  # a teammate row whose lead is not of the stage (DB-270 N3)
            1 for h, s in self.pairs
            if not self._records("lead", h, s) and self._records("teammate", h, s)
        )
        yield (
            f"{self.stage}: {len(self.pairs) - lone} sessions (its claims and events); "
            f"records: {constants.SESSIONS_REL}"
        )
        for h, sid in self.pairs:
            leads: list[Record] = self._records("lead", h, sid)
            yield from self._lead(sid, leads) if leads else self._no_lead(h, sid)

    def _lead(self, sid: str, leads: list[Record]) -> Iterator[str]:
        """The rows of a session with the records `leads`, its teammates below it."""
        tools: list[str] = sorted({str(r.get("harness")) for r in leads})
        if len(tools) > 1:  # an old event names no harness: every match is shown
            yield f"note: {sid} has records of {', '.join(tools)}: check which ran it"
        for tool in tools:
            mine: list[Record] = [r for r in leads if r.get("harness") == tool]
            for r in _merged(mine, "transcript"):
                yield _session_row(r, sid)
            yield from self._mates(sid, tool)

    def _no_lead(self, h: str, sid: str) -> Iterator[str]:
        """The rows of a session that no record calls a lead: a teammate whose lead is
        not of the stage, or one without any record."""
        mates: list[Record] = self._records("teammate", h, sid)
        for r in _merged(mates, "agent_id"):
            yield _mate_row(r)
        if mates and sid in self.heads:  # a pane teammate of a lead not listed here
            for k in self._below(sid, str(mates[0].get("harness"))):
                yield "  " + _mate_row(k)
        if not mates:
            yield f"{h or '-'}  lead  {sid}  no record"
            # only there they are searched for
            yield from self._mates(sid, "claude-code")

    def _mates(self, sid: str, tool: str) -> Iterator[str]:
        """The rows of a lead's teammates, below one that ran in a pane its helpers."""
        for r in self._below(sid, tool):
            yield "  " + _mate_row(r)
            if r.get("sid") in self.heads:
                for k in self._below(str(r["sid"]), tool):
                    yield "    " + _mate_row(k)

    def _below(self, sid: str, tool: str) -> list[Record]:
        """The teammates of session `sid` of harness `tool`, one record for each."""
        return _merged([
            r for r in self.recs if r.get("role") == "teammate"
            and r.get("parent") == sid and r.get("harness") == tool
        ], "agent_id")


def cmd_stage_sessions(a: argparse.Namespace) -> int:
    """rk stage-sessions S-n (D-532): each session of the stage with its teammates and
    the transcript each recorded at its start, for Claude Code also what no record
    names: a lead's chat by its id, teammates that ran in a pane, the helpers of both
    (DB-298); writes nothing."""
    for row in StageChats(arguments.checks.repo_of(a), a.id).rows():
        print(row)
    return 0


# ---- rk token -----------------------------------------------------------------------


def _code(st: core.entry.Entry) -> str:
    """A stage's code (`03b` of `03b-paper-x`); its id for a title without one."""
    if ledger.constants.STAGE_RE.match(st.title):
        return st.title.split("-", 1)[0]
    return st.id


def token(state: core.entry.State, sess: str) -> str:
    """The file token of session `sess` (D-154, R7): the code of the stage it
    claims, else its short token (`sid_token`); '' without an id."""
    mine: core.entry.Entry | None = entry_types.stage.claimed_stage(state, sess)
    return _code(mine) if mine is not None else core.entry.sid_token(sess)


def cmd_token(a: argparse.Namespace) -> int:
    """rk token, read-only: the calling session's file token (nothing without a session
    id); --stages: `S-n <code> <claiming session's token or ->` per open stage
    (hooks)."""
    state: core.entry.State = persistence.reading.load(arguments.checks.repo_of(a))
    if not a.stages:
        if tok := token(state, project.session.session_id()):
            print(tok)
        return 0
    for st in sorted(
        entry_types.stage.stages(state, "open"), key=lambda x: x.lines[0]
    ):
        print(f"{st.id} {_code(st)} {core.entry.sid_token(st.claim) or '-'}")
    return 0


# ---- the options --------------------------------------------------------------------


def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk stage-sessions."""
    commands.add_parser(
        "stage-sessions",
        parents=[common],
        description="Read-only: every session of stage ID (its claims, the writers "
        "of its and its entries' events), each with its teammates and the transcript "
        f"each recorded at its start ({constants.SESSIONS_REL}): path, exists, size, a "
        "flag over 100 MB; opencode's export command; 'no record' for a session that "
        "recorded nothing; Claude Code chats without a record are searched for.",
    ).add_argument("id")


def token_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk token."""
    commands.add_parser(
        "token",
        parents=[common],
        description="Read-only: the file token of the calling session (the code of "
        "the stage it claims, else the first 8 characters of "
        f"{ledger.constants.SID_NAMES} (an opencode id, ses_..., gives its last 8); "
        "nothing without one), for handoff-<date>-<token>.md, auto-<stamp>-<token>.md "
        "and pm/logs/team/<run>-<token>/.",
    ).add_argument(
        "--stages",
        action="store_true",
        help="one line per open stage: S-n, its code, the claiming sid8 or -",
    )

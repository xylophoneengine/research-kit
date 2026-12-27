"""Why a stage opens, and the record of a closed one, made from what the ledger holds.

A part of the ledger store: __init__.py lists all of them.

A `StageRecord` is the text of LEDGER.md in the folder of a closed stage. It is made
from the ledger lines up to the close, so that it is the same whenever it is made again.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import time
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, persistence, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import importing, jsonl

Spans = list[tuple[int, int]]  # (open line, close line) of each time a stage was open

# line 2 of the record of a reopened stage: which close the record is of
RECORD_MARK: str = "<!-- rk:stage-record {sid} close {end} -->"
WHY_FORMS: str = (  # T-508: what a stage needs when it opens
    "--why TEXT (one or two sentences, in the user's words when they gave a reason), "
    "--why-by user|agent (whose words they are) and --from D-n[,D-n] (the decisions "
    "it comes from)"
)


# ---- why a stage opens --------------------------------------------------------------


def from_ids(
    state: core.entry.State, given: list[str], st: core.entry.Entry | None = None
) -> list[str]:
    """--from: the decisions a stage comes from, also replaced ones, as real ids. `st`:
    the stage when it is there already."""
    ids: list[str] = arguments.checks.real_links(state, given, "--from")
    for i in ids:
        _check_origin(state[i], st)
    return ids


def _check_origin(x: core.entry.Entry, st: core.entry.Entry | None) -> None:
    """Refuses `x` when stage `st` cannot come from it: no decision, a dropped one, the
    stage's own sign-off. For a closed stage an event will do (what the day
    arranged)."""
    closed: bool = st is not None and st.status == "done"
    if x.type != "decision" and not (closed and x.type == "event"):
        way: str = (
            f" (rk set {x.id} --type decision, with --owner, --then and --because, "
            "makes it one)" if x.type == "event" else ""
        )
        raise ledger.errors.LedgerError(
            f"--from: {x.id} is {entry_types.naming.with_article(x.type)}; a stage "
            "comes from "
            f"decisions{way}"
        )
    if x.status == "dropped":
        raise ledger.errors.LedgerError(
            f"--from: {x.id} is dropped; it decided nothing"
        )
    if st and entry_types.stage.signed_off(st, x):
        raise ledger.errors.LedgerError(
            f"--from: {x.id} signed {st.id} off; name what it was opened from, "
            "or leave --from out"
        )


def opening_fields(
    state: core.entry.State,
    a: argparse.Namespace | arguments.request.NewEntry,
    cmd: str,
    links: list[str],
) -> dict[str, object]:
    """The fields that say why a stage opens; its `links` get the decisions. Refuses
    when one of --why, --why-by and --from is missing."""
    ids: list[str] = from_ids(state, a.from_)
    if a.why is None or a.why_by is None or not ids:
        raise ledger.errors.LedgerError(f"{cmd} needs {WHY_FORMS}")
    return {
        "why": arguments.checks.one_line(a.why, "--why"),
        "why_by": a.why_by,
        "why_from": ", ".join(ids),
        "links": core.entry.union(links, ids),
    }


# ---- the spans of a record ----------------------------------------------------------


def _record_spans(
    events: entry_types.stage.Events, sid: str, add: int
) -> entry_types.stage.OpenSpans:
    """A stage's spans as its record counts them: a stage added planned starts
    at its stage-open (the planned add is no close, the open no reopen); any
    other stage as `with_add_span`."""
    found: entry_types.stage.OpenSpans
    found = entry_types.stage.stage_spans(events, {sid})[sid]
    if entry_types.stage.fields_of(dict(events)[add]).get("status") == "planned":
        return found
    return entry_types.stage.with_add_span(found, add)


# ---- the text of the record ---------------------------------------------------------


class StageRecord:
    """The record of a closed stage as of its last close. Only a later change of the
    title is read from behind the close (D-43): the head keeps the title of the close,
    a line below it names the new one."""

    def __init__(self, events: entry_types.stage.Events, sid: str) -> None:
        """Reads from `events` what the record of stage `sid` needs."""
        upto: entry_types.stage.Events = entry_types.stage.until_close(events, sid)
        self.later: entry_types.stage.Events = events[len(upto):]
        self.end: int = upto[-1][0]
        self.by_line: dict[int, dict[str, object]] = dict(upto)
        self.state: core.entry.State = entry_types.fold.fold(upto)
        self.st: core.entry.Entry = self.state[sid]
        self.spans: Spans = [
            (lo, self.end if hi is None else hi)
            for lo, hi in _record_spans(upto, sid, self.st.lines[0])
        ]
        # the add line, or the stage-open of a planned add
        self.first: int = self.spans[0][0]
        # weekly files: where the lines of `spans` stand
        # (`persistence.reading.places_of`)
        self.places: dict[int, str] = {}
        # the lines are in the order of their times, not of their numbers
        at: dict[int, int] = {n: k for k, (n, _) in enumerate(upto)}
        self.window: list[dict[str, object]] = [
            ev for n, ev in upto
            if any(at[lo] <= at[n] <= at[hi] for lo, hi in self.spans)
        ]

    def text(self) -> str:
        """The whole record: the entries of the stage, those touched while it was open,
        the decisions by owner, what is left open, the kits, sessions and rules seen."""
        st: core.entry.Entry = self.st
        touched: set[object] = {ev.get("id") for ev in self.window} - {st.id}
        mine: list[core.entry.Entry] = [
            e for e in self.state.values() if e.stage == st.id and e.id != st.id
        ]
        other: list[core.entry.Entry] = [
            e for e in self.state.values() if e.id in touched and e.stage != st.id
        ]
        every: list[core.entry.Entry] = [*mine, *other]
        return "\n".join([
            *self._head(),
            *_part(f"Entries of the stage ({len(mine)})", [_line(e) for e in mine]),
            *_part(
                f"Entries touched in the window, not of the stage ({len(other)})",
                [f"{_line(e)} [{entry_types.stage.stage_word(e)}]" for e in other],
            ),
            *_part("Decisions by owner", _by_owner(every)),
            *_part("Left open", [_line(e) for e in every if core.entry.is_open(e)]),
            "",
            "## Seen in the window",
            f"kit: {self._seen('kit')}",
            f"sid: {self._seen('sid')}",
            f"rules at open: {_stamps(self.by_line[self.first])}",
            f"rules at close: {_stamps(self.by_line[self.end])}",
        ]) + "\n"

    def _at(self, line: int) -> str:
        """How the record names a line of the ledger."""
        return self.places.get(line, str(line))

    def _head(self) -> list[str]:
        """The lines above the entries. Only a reopened stage has the mark and the part
        that lists its reopens."""
        reopens: list[str] = [
            self._reopen(lo, closed)
            for (lo, _), (_, closed) in zip(self.spans[1:], self.spans)
        ]
        mark: str = RECORD_MARK.format(sid=self.st.id, end=self._at(self.end))
        source: str = ledger.constants.LEDGER_REL
        if self.places:
            source = f"{ledger.constants.DIR_REL}/"
        return [
            f"# Ledger of stage {self.st.id} {self.st.title} (generated)",
            *self._renamed(),
            *([mark] if reopens else []),
            "",
            f"Generated from {source} by rk.py when the stage was closed; frozen",
            "with the stage. Do not edit: hand edits are blocked.",
            self.window_line(),
            *(_part(f"Reopened ({len(reopens)})", reopens) if reopens else []),
        ]

    def _renamed(self) -> list[str]:
        """The line that names the last title given after the close, if it differs."""
        out: list[str] = []
        for _, ev in self.later:
            f: dict[str, object] = entry_types.stage.fields_of(ev)
            if ev.get("id") != self.st.id or "title" not in f:
                continue
            line: str = f"renamed to {f['title']} on {str(ev.get('ts'))[:10]}"
            out = [] if f["title"] == self.st.title else [line]
        return out

    def window_line(self) -> str:
        """The line that says when the stage was open: its times per span, not across
        the gaps."""
        if len(self.spans) == 1:
            return self.one_span_line()
        return "Window: ledger lines " + ", ".join(
            f"{self._at(lo)} to {self._at(hi)} ({self.by_line[lo].get('ts')} to "
            f"{self.by_line[hi].get('ts')})"
            for lo, hi in self.spans
        ) + "."

    def one_span_line(self) -> str:
        """The window line as 0.2.3 wrote it, from the first opening to the close."""
        from_ts: object = (  # created: an imported stage's --date, as in 0.2.4
            self.st.created if self.first == self.st.lines[0]
            else self.by_line[self.first].get("ts")
        )
        return (
            f"Window: ledger lines {self._at(self.first)} to {self._at(self.end)}, "
            f"{from_ts} to {self.st.updated}."
        )

    def _reopen(self, line: int, closed: int) -> str:
        """The reopen at `line` of the stage that was closed at line `closed`: when, by
        whom, why."""
        ev: dict[str, object] = self.by_line[line]
        why: object = entry_types.stage.fields_of(ev).get("reason")
        tail: str = (
            f": {core.entry.cut_note(why)}" if isinstance(why, str)
            and why.strip() else ""
        )
        since: str = f"close at line {self._at(closed)}"
        if closed == self.first:  # imported not open: its add was no close
            then: dict[str, object] = self.by_line[closed]
            status: object = entry_types.stage.fields_of(then).get("status")
            since = f"import at line {self._at(closed)} ({status})"
        return (
            f"- line {self._at(line)}, {str(ev.get('ts'))[:10]}, {ev.get('who')}, "
            f"after the {since}{tail}"
        )

    def _seen(self, key: str) -> str:
        """The values the events of the window have for `key`, each once."""
        vals: list[str] = [str(ev[key]) for ev in self.window if ev.get(key)]
        return ", ".join(dict.fromkeys(vals)) or "none"


def _part(title: str, lines: list[str]) -> list[str]:
    """A part of the record with its heading; `none` when it has no lines."""
    return ["", f"## {title}", *(lines or ["none"])]


def _line(e: core.entry.Entry) -> str:
    """An entry in the record; a dropped or shelved one with its reason."""
    why: object = e.extra.get("reason")
    tail: str = ""
    if e.status in ("dropped", "shelved") and isinstance(why, str) and why:
        tail = f" -- reason: {core.entry.cut_note(why)}"
    return f"- {e.id} {e.type} {e.status} ({e.owner}) {e.title}{tail}"


def _by_owner(entries: list[core.entry.Entry]) -> list[str]:
    """The decisions among `entries` below the name of who made them; the status only of
    one that is no longer in force."""
    decisions: list[core.entry.Entry] = [e for e in entries if e.type == "decision"]
    out: list[str] = []
    for who in sorted({e.owner for e in decisions}):
        out.append(f"### {who}")
        out += [
            f"- {e.id} {e.title}" + ("" if e.status == "done" else f" ({e.status})")
            for e in decisions if e.owner == who
        ]
    return out


def _stamps(ev: dict[str, object]) -> str:
    """The stamps of the rule files that event `ev` carries, `none` without any."""
    rules: object = ev.get("rules")
    if not isinstance(rules, dict) or not rules:
        return "none"
    return ", ".join(f"{k} {v}" for k, v in sorted(rules.items()))


def render_stage_record(
    events: entry_types.stage.Events, sid: str, repo: Path | None = None
) -> str:
    """The record of closed stage `sid` as of its close (`StageRecord`); with `repo` it
    names the lines as a person finds them."""
    return _record(events, sid, repo).text()


def _record(
    events: entry_types.stage.Events, sid: str, repo: Path | None
) -> StageRecord:
    """What `render_stage_record` writes as text."""
    record: StageRecord = StageRecord(events, sid)
    if repo is not None:
        # its own end too: with two closes the span ends at the first of them
        ends: list[int] = [record.end, *(n for span in record.spans for n in span)]
        record.places = persistence.reading.places_of(repo, ends)
    return record


# ---- the file -----------------------------------------------------------------------


def is_current(
    text: str | None, events: entry_types.stage.Events, sid: str,
    repo: Path | None = None,
) -> bool:
    """Whether `text` is the record of the last close of stage `sid`: its head (the
    title at the close, a later one below it) is that of the record made now, and its
    window line ends at the time of that close. Every rk ever wrote that line so; the
    numbers of the ledger lines in it, and the rest of the wording, do not count."""
    if text is None:
        return False
    record: StageRecord = _record(events, sid, repo)
    when: str = re.escape(record.st.updated)
    return _titles(text) == _titles(record.text()) and re.search(
        rf"^Window: .* to {when}\)?\.$", text, re.M
    ) is not None


def _titles(text: str) -> tuple[str, str]:
    """The head of a record and the `renamed to` line below it, "" without one."""
    head, _, rest = text.partition("\n")
    second: str = rest.split("\n", 1)[0]
    return head, second if second.startswith("renamed to ") else ""


def file_text(path: Path) -> str | None:
    """A file's text; None if it is not there or not readable."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _first_line(path: Path) -> str | None:
    """First line of a file; None if it is not there. One that cannot be read raises:
    it may be the user's."""
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            return fh.readline().rstrip("\n")
    except FileNotFoundError:
        return None


def folder_of(repo: Path, st: core.entry.Entry) -> Path | None:
    """The folder for the record of stage `st`; None when its title is no folder
    name (`.`, `..`, odd characters) or an imported stage has no folder."""
    folder: Path = repo / entry_types.stage.stage_dir(st)
    if st.title in (".", "..") or not ledger.constants.NAME_RE.match(st.title):
        return None
    return None if core.entry.is_imported(st) and not os.path.isdir(folder) else folder


def is_lacking(repo: Path, st: core.entry.Entry) -> bool:
    """Whether `st` is a closed stage without the record of its last close, under the
    name it has now."""
    folder: Path | None = folder_of(repo, st)
    if st.status != "done" or folder is None:
        return False
    text: str | None = file_text(folder / ledger.constants.STAGE_RECORD)
    return not is_current(text, persistence.reading.read_events(repo), st.id, repo)


def write_stage_record(repo: Path, st: core.entry.Entry) -> str:
    """Writes LEDGER.md into the folder of the closed stage `st`; the receipt line.
    Refuses to write over a file that is no record of this stage."""
    rel: str = f"{entry_types.stage.stage_dir(st)}{ledger.constants.STAGE_RECORD}"
    folder: Path | None = folder_of(repo, st)
    if folder is None:
        return (
            f"no {ledger.constants.STAGE_RECORD}: {st.id} has no folder "
            f"{entry_types.stage.stage_dir(st)}"
        )
    path: Path = folder / ledger.constants.STAGE_RECORD
    again: str = f"; then run rk stage-close {st.id} to write it"
    try:
        text: str = render_stage_record(
            persistence.reading.read_events(repo), st.id, repo
        )
        have: str | None = _first_line(path)
        # its own record under any title (a rename between closes, bughunt M1)
        own: str = rf"# Ledger of stage {re.escape(st.id)} \S+ \(generated\)"
        if have is not None and not re.fullmatch(own, have):
            raise ledger.errors.LedgerError(
                f"{st.id} is closed, but {rel} is there and is not a generated "
                f"record: not overwritten; move it away{again}"
            )
        folder.mkdir(parents=True, exist_ok=True)
        with jsonl.lock.locked(repo):
            project.place.write_replacing(path, text.encode("utf-8"))
    except (OSError, jsonl.weekly.Unreadable) as err:
        why: str | None = (
            jsonl.weekly.file_error(err.err)
            if isinstance(err, jsonl.weekly.Unreadable)
            else err.strerror
        )
        raise ledger.errors.LedgerError(
            f"{st.id} is closed, but {rel} could not be written: {why}"
            f"; fix that{again}"
        ) from None
    return f"wrote {rel}"


def _is_joined(text: str) -> bool:
    """Whether git put the records of two closes into the one file `text` (merge=union
    in the kit's .gitattributes). Not one with conflict marks: git stopped there, and
    the user settles it."""
    return text.count("\nWindow: ledger lines ") > 1 and "<<<<<<< " not in text


def remake_joined(repo: Path) -> list[str]:
    """Makes the record of each closed stage anew that git joined from two computers'; a
    receipt for each, which waits in the told file until a command or a hook has shown
    it (as in persistence.importing.copies.join_copies). rk's main calls it before a
    command. What cannot
    be done now (git at work, a broken ledger, no right to write) is tried again by the
    next one."""
    joined: list[Path] = [
        x.parent
        for x in repo.glob(f"pm/stages/*/{ledger.constants.STAGE_RECORD}")
        if _is_joined(file_text(x) or "")
    ]
    said: list[str] = []
    until: float = time.monotonic() + jsonl.lock.GIT_MAX_S
    if not joined or not jsonl.lock.let_git_finish(repo, until):
        return said
    stages: list[core.entry.Entry] = []
    with contextlib.suppress(ledger.errors.LedgerError, OSError):
        stages = [
            st for st in persistence.reading.load(repo).values()
            if st.type == "stage" and st.status == "done"
            and folder_of(repo, st) in joined
        ]
    for st in stages:
        # each on its own: one that cannot be written stops no other
        with contextlib.suppress(ledger.errors.LedgerError, OSError):
            write_stage_record(repo, st)
            said.append(
                f"{entry_types.stage.stage_dir(st)}{ledger.constants.STAGE_RECORD} was "
                f"made anew from the ledger: {st.id} was closed on two computers; "
                "commit the file"
            )
    importing.notices.keep_told(
        repo, {importing.notices.LATER + x for x in said}, set()
    )
    return said

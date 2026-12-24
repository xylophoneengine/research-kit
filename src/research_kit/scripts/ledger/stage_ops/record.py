"""The record of a closed stage: written from what the ledger holds of it.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core

# line 2 of the record of a reopened stage: which close the record is of
RECORD_MARK: str = "<!-- rk:stage-record {sid} close {end} -->"
RECORD_MARK_RE: re.Pattern[str] = re.compile(
    r"^<!-- rk:stage-record \S+ close [0-9]+ -->$", re.M
)
WHY_FORMS: str = (  # T-508: what a stage needs when it opens
    "--why TEXT (one or two sentences, in the user's words when they gave a reason), "
    "--why-by user|agent (whose words they are) and --from D-n[,D-n] (the decisions "
    "it comes from)"
)


def _from_ids(
    state: dict[str, core.model.Entry],
    given: list[str],
    st: core.model.Entry | None = None,
) -> list[str]:
    """--from: the decisions a stage comes from, also replaced ones, as real ids. For
    a stage `st` that is there already: never its own sign-off, and once it is closed
    an event will do (what the day arranged)."""
    closed: bool = st is not None and st.status == "done"
    ids: list[str] = ledger.inputs._links(state, given, "--from")
    for x in (state[i] for i in ids):
        if x.type != "decision" and not (closed and x.type == "event"):
            way: str = (
                f" (rk set {x.id} --type decision, with --owner, --then and --because, "
                "makes it one)" if x.type == "event" else ""
            )
            raise core.model.LedgerError(
                f"--from: {x.id} is {core.model._a(x.type)}; a stage comes from "
                f"decisions{way}"
            )
        if x.status == "dropped":
            raise core.model.LedgerError(
                f"--from: {x.id} is dropped; it decided nothing"
            )
        if st and core.stage._signed_off(st, x):
            raise core.model.LedgerError(
                f"--from: {x.id} signed {st.id} off; name what it was opened from, "
                "or leave --from out"
            )
    return ids


def _opening(
    state: dict[str, core.model.Entry],
    a: argparse.Namespace | ledger.request.NewEntry,
    cmd: str,
    links: list[str],
) -> dict[str, object]:
    """The fields that say why a stage opens; its `links` get the decisions."""
    ids: list[str] = _from_ids(state, a.from_)
    if a.why is None or a.why_by is None or not ids:
        raise core.model.LedgerError(f"{cmd} needs {WHY_FORMS}")
    return {
        "why": ledger.inputs._one_line(a.why, "--why"), "why_by": a.why_by,
        "why_from": ", ".join(ids), "links": core.model._union(links, ids),
    }  # fmt: skip


def _stamps(ev: dict[str, object] | None) -> str:
    rules: object = ev.get("rules") if ev else None
    if not isinstance(rules, dict) or not rules:
        return "none"
    return ", ".join(f"{k} {v}" for k, v in sorted(rules.items()))


def render_stage_record(
    events: list[tuple[int, dict[str, object]]], sid: str
) -> str:
    """The record of closed stage `sid` as of its close: a function of the ledger
    lines up to the close alone (no clock), so it is the same when made again.
    Stage entries, entries touched in the window (the stage's open spans: add or
    reopen to close), decisions by owner, what is left open, the kit, session
    and rule values seen. A reopened stage's record also carries RECORD_MARK and
    a `Reopened` part; a stage never reopened gets no such line. The one thing
    read after the close (D-43): a later title change adds the line `renamed to
    <title> on <date>` (the last one) below the head, which keeps the title at
    the close."""
    upto: list[tuple[int, dict[str, object]]] = _until_close(events, sid)
    end: int = upto[-1][0]
    at: dict[int, int] = {n: k for k, (n, _) in enumerate(upto)}  # by time, not line
    state: dict[str, core.model.Entry] = core.model.fold(upto)
    st: core.model.Entry = state[sid]
    spans: list[tuple[int, int]] = [
        (lo, end if hi is None else hi)
        for lo, hi in _record_spans(upto, sid, st.lines[0])
    ]
    first: int = spans[0][0]  # the add line, or the stage-open of a planned add
    added_closed: bool = spans[0] == (first, first)  # span 0 is the add line only
    window: list[tuple[int, dict[str, object]]] = [
        (n, v) for n, v in upto if any(at[lo] <= at[n] <= at[hi] for lo, hi in spans)
    ]
    by_line: dict[int, dict[str, object]] = dict(upto)
    from_ts: object = (  # created: an imported stage's --date, as in 0.2.4
        st.created if first == st.lines[0] else by_line[first].get("ts")
    )
    window_line: str = (  # one span: the form of 0.2.3, byte for byte
        f"Window: ledger lines {first} to {end}, {from_ts} to {st.updated}."
        if len(spans) == 1
        else "Window: ledger lines " + ", ".join(  # times per span, not across gaps
            f"{lo} to {hi} ({by_line[lo].get('ts')} to {by_line[hi].get('ts')})"
            for lo, hi in spans
        ) + "."
    )
    add_f: object = by_line[st.lines[0]].get("f")
    add_status: object = add_f.get("status") if isinstance(add_f, dict) else None
    reopens: list[str] = []
    for k, ((lo, _), (_, closed)) in enumerate(zip(spans[1:], spans)):
        ev: dict[str, object] = by_line[lo]
        f: object = ev.get("f")
        why: object = f.get("reason") if isinstance(f, dict) else None
        tail: str = (
            f": {core.model._cut(why)}"
            if isinstance(why, str) and why.strip()
            else ""
        )
        since: str = (  # span 0 of a stage imported not open was no close
            f"import at line {closed} ({add_status})"
            if k == 0 and added_closed
            else f"close at line {closed}"
        )
        reopens.append(
            f"- line {lo}, {str(ev.get('ts'))[:10]}, {ev.get('who')}, after the "
            f"{since}{tail}"
        )
    touched: set[object] = {v.get("id") for _, v in window} - {sid}
    mine: list[core.model.Entry] = [
        e for e in state.values() if e.stage == sid and e.id != sid
    ]
    other: list[core.model.Entry] = [
        e for e in state.values() if e.id in touched and e.stage != sid
    ]

    def line(e: core.model.Entry) -> str:
        why: object = e.extra.get("reason")  # beside a dropped entry: the why
        tail: str = (
            f" -- reason: {core.model._cut(why)}"
            if e.status in ("dropped", "shelved") and isinstance(why, str) and why
            else ""
        )
        return f"- {e.id} {e.type} {e.status} ({e.owner}) {e.title}{tail}"

    def part(title: str, lines: list[str]) -> list[str]:
        return ["", f"## {title}", *(lines or ["none"])]

    decs: list[core.model.Entry] = [
        e for e in [*mine, *other] if e.type == "decision"
    ]
    by_owner: list[str] = []
    for who in sorted({e.owner for e in decs}):
        by_owner += [f"### {who}"] + [
            f"- {e.id} {e.title}" + ("" if e.status == "done" else f" ({e.status})")
            for e in decs
            if e.owner == who
        ]

    def seen(key: str) -> str:
        vals: list[str] = [str(v[key]) for _, v in window if v.get(key)]
        return ", ".join(dict.fromkeys(vals)) or "none"

    close_ev: dict[str, object] = by_line[end]
    renamed: list[str] = []  # D-43: a title change after the close, the last one
    for _, v in events[len(upto):]:
        nf: object = v.get("f")
        if v.get("id") == sid and isinstance(nf, dict) and "title" in nf:
            renamed = [f"renamed to {nf['title']} on {str(v.get('ts'))[:10]}"]
            if nf["title"] == st.title:  # back to the title at the close
                renamed = []
    out: list[str] = [
        _record_head(st),
        *renamed,
        *([RECORD_MARK.format(sid=sid, end=end)] if reopens else []),
        "",
        f"Generated from {ledger.constants.LEDGER_REL} by rk.py when the stage was "
        "closed; frozen",
        "with the stage. Do not edit: hand edits are blocked.",
        window_line,
        *(part(f"Reopened ({len(reopens)})", reopens) if reopens else []),
        *part(f"Entries of the stage ({len(mine)})", [line(e) for e in mine]),
        *part(
            f"Entries touched in the window, not of the stage ({len(other)})",
            [f"{line(e)} [{core.model._stage_word(e)}]" for e in other],
        ),
        *part("Decisions by owner", by_owner),
        *part(
            "Left open",
            [line(e) for e in [*mine, *other] if core.model._is_open(e)],
        ),
        "",
        "## Seen in the window",
        f"kit: {seen('kit')}",
        f"sid: {seen('sid')}",
        f"rules at open: {_stamps(by_line[first])}",
        f"rules at close: {_stamps(close_ev)}",
    ]
    return "\n".join(out) + "\n"


def _record_head(st: core.model.Entry) -> str:
    return f"# Ledger of stage {st.id} {st.title} (generated)"


def _record_current(
    text: str | None, events: list[tuple[int, dict[str, object]]], sid: str
) -> bool:
    """Whether `text` is the record of the last close of stage `sid`: its first
    line (the title at the close) and its RECORD_MARK match the record made now.
    A record without the mark (a stage never reopened, or written by 0.2.3 and
    earlier) matches by its `Window:` line in the 0.2.3 form, frozen here so
    that a later change of the record's wording does not make it stale."""
    if text is None:
        return False
    want: str = render_stage_record(events, sid)
    if text.split("\n", 1)[0] != want.split("\n", 1)[0]:
        return False

    def renamed(t: str) -> str | None:
        """The `renamed to` line below the head (D-43), if there is one."""
        second: list[str] = t.split("\n", 2)[1:2]
        return second[0] if second and second[0].startswith("renamed to ") else None

    if renamed(text) != renamed(want):  # a title change after the close
        return False
    mark: re.Match[str] | None = RECORD_MARK_RE.search(text)
    if mark is not None:
        now: re.Match[str] | None = RECORD_MARK_RE.search(want)
        return now is not None and now.group(0) == mark.group(0)
    upto: list[tuple[int, dict[str, object]]] = _until_close(events, sid)
    end: int = upto[-1][0]
    st: core.model.Entry = core.model.fold(upto)[sid]
    lo: int = _record_spans(upto, sid, st.lines[0])[0][0]  # add line, or the open
    from_ts: object = st.created if lo == st.lines[0] else dict(upto)[lo].get("ts")
    old: str = (  # 0.2.3: one span, add to close; never change this literal
        f"Window: ledger lines {lo} to {end}, {from_ts} to {st.updated}."
    )
    return old in text.split("\n")


def _file_text(path: Path) -> str | None:
    """A file's text; None if it is not there or not readable."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _record_folder(repo: Path, st: core.model.Entry) -> Path | None:
    """The folder for the record of stage `st`; None when its title is no folder
    name (`.`, `..`, odd characters) or an imported stage has no folder."""
    folder: Path = repo / core.model._stage_dir(st)
    if st.title in (".", "..") or not ledger.constants.NAME_RE.match(st.title):
        return None
    return None if core.model._imported(st) and not os.path.isdir(folder) else folder


def _first_line(path: Path) -> str | None:
    """First line of a file; None if it is not there or not readable."""
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            return fh.readline().rstrip("\n")
    except OSError:
        return None


def _write_stage_record(repo: Path, st: core.model.Entry) -> str:
    """Write LEDGER.md into the folder of the closed stage `st`; the receipt line.
    Only stage-close calls this; the file is never edited by hand. A file that
    is there without the generated header is not overwritten."""
    rel: str = f"{core.model._stage_dir(st)}{ledger.constants.STAGE_RECORD}"
    folder: Path | None = _record_folder(repo, st)
    if folder is None:
        return (
            f"no {ledger.constants.STAGE_RECORD}: {st.id} has no folder "
            f"{core.model._stage_dir(st)}"
        )
    tmp: Path = folder / (ledger.constants.STAGE_RECORD + ".tmp")
    again: str = f"; then run rk stage-close {st.id} to write it"
    try:
        text: str = render_stage_record(core.store.read_events(repo), st.id)
        have: str | None = _first_line(folder / ledger.constants.STAGE_RECORD)
        # its own record under any title (a rename between closes, bughunt M1)
        own: re.Pattern[str] = re.compile(
            rf"# Ledger of stage {re.escape(st.id)} \S+ \(generated\)"
        )
        if have is not None and not own.fullmatch(have):
            raise core.model.LedgerError(
                f"{st.id} is closed, but {rel} is there and is not a generated "
                f"record: not overwritten; move it away{again}"
            )
        folder.mkdir(parents=True, exist_ok=True)
        core.model.write_utf8(tmp, text)
        core.model.replace_file(tmp, folder / ledger.constants.STAGE_RECORD)
    except OSError as err:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise core.model.LedgerError(
            f"{st.id} is closed, but {rel} could not be written: {err.strerror}"
            f"; fix that{again}"
        ) from None
    return f"wrote {rel}"


def _close_line(events: list[tuple[int, dict[str, object]]], sid: str) -> int | None:
    """Line of the event that made stage `sid` done (None while it is not)."""
    line: int | None = None
    for n, ev in events:
        f: object = ev.get("f")
        if ev.get("id") == sid and isinstance(f, dict) and "status" in f:
            line = n if f["status"] == "done" else None
    return line


def _until_close(
    events: list[tuple[int, dict[str, object]]], sid: str
) -> list[tuple[int, dict[str, object]]]:
    """The lines up to the one that closed stage `sid`, their last one; [] while it is
    not closed."""
    end: int | None = _close_line(events, sid)
    k: int = next((k for k, (n, _) in enumerate(events, 1) if n == end), 0)
    return events[:k]


def _stage_spans(
    events: list[tuple[int, dict[str, object]]], sids: set[str]
) -> dict[str, list[tuple[int, int | None]]]:
    """For each stage in `sids`: (open line, close line or None) of each time it
    was open, from its add or a reopen to the next close."""
    out: dict[str, list[tuple[int, int | None]]] = {s: [] for s in sids}
    for n, ev in events:
        f: object = ev.get("f")
        sp: list[tuple[int, int | None]] | None = out.get(str(ev.get("id")))
        if sp is None or not isinstance(f, dict):
            continue
        if f.get("status") == "open" and (not sp or sp[-1][1] is not None):
            sp.append((n, None))
        elif f.get("status") == "done" and sp and sp[-1][1] is None:
            sp[-1] = (sp[-1][0], n)
    return out


def _with_add_span(
    found: list[tuple[int, int | None]], add: int
) -> list[tuple[int, int | None]]:
    """A stage's spans as its record and doctor count them: `found` (from
    `_stage_spans`), and for a stage added not open (imported done) its add line
    as span 0, closed on that line, so a later reopen counts as one."""
    return found if found and found[0][0] == add else [(add, add), *found]


def _record_spans(
    events: list[tuple[int, dict[str, object]]], sid: str, add: int
) -> list[tuple[int, int | None]]:
    """A stage's spans as its record counts them: a stage added planned starts
    at its stage-open (the planned add is no close, the open no reopen); any
    other stage as `_with_add_span`."""
    found: list[tuple[int, int | None]] = _stage_spans(events, {sid})[sid]
    f: object = dict(events)[add].get("f")
    if isinstance(f, dict) and f.get("status") == "planned":
        return found
    return _with_add_span(found, add)

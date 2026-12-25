"""The state of an entry as it is shown, the queue, pm/STATUS.md.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import math
import re
import sys
from collections.abc import Iterable
from datetime import datetime
from fractions import Fraction
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core

RECENT_DECISIONS: int = 5
CHECKER_RE: re.Pattern[str] = re.compile(r"^(crit|blind)\d*$")  # a critic's name
STEPS: tuple[str, ...] = ("open", "staged", "done")  # of a repair; running is open
GIVEN_UP: tuple[str, ...] = ("dropped", "shelved", "superseded")
# the sections of STATUS.md for what is open, by type; one that the project declares
# itself comes after them
OPEN_SECTIONS: dict[str, str] = {
    "task": "Open tasks",
    "fetch": "Open fetches",
    "debt": "Open debt",
    "handoff": "Open handoffs",
    "deferred": "Deferred",
}


# ---- what became of an entry --------------------------------------------------------


def decision_state(state: core.model.State, e: core.model.Entry) -> str:
    """What became of decision `e`, worked out from `then`: "to do" while an entry
    it names is unfinished or it says "later", "carried out" when all are done,
    "partly dropped" when one was dropped or shelved, "nothing to do", or
    NOT_RECORDED. An entry counts as shown (D-56): in a shelved stage, shelved."""
    then: str = str(e.extra.get("then", ""))
    if not then:
        return ledger.constants.NOT_RECORDED
    if then.startswith("nothing:"):
        return "nothing to do"
    now: list[str] = [
        shown_status(state, state[i]) if i in state else "open"
        for i in core.model.then_ids(e)
    ]
    if not now or any(s in (*ledger.constants.OPEN_STATUSES, "planned") for s in now):
        return "to do"
    return "carried out" if all(s == "done" for s in now) else "partly dropped"


def proof(e: core.model.Entry) -> str:
    """How we know that finished entry `e` worked: its `checked` text, NOT_CHECKED,
    or NOT_RECORDED for one an older kit or an import finished. A staged entry has
    its text or ""; any other status, a decision, a stage and an event have "".
    This kit writes `checked` whenever it finishes an entry, empty when nothing was
    given, so a missing field tells."""
    if e.type in ("decision", "stage") or e.status not in ("staged", "done"):
        return ""
    if e.type == "event" and "checked" not in e.extra:  # (`own_event`: has it)
        return ""
    if e.status == "staged":
        return str(e.extra.get("checked", ""))
    if "checked" not in e.extra:
        return ledger.constants.NOT_RECORDED
    return str(e.extra["checked"]) or ledger.constants.NOT_CHECKED


def unproved(e: core.model.Entry) -> str:
    """Tail of a close or land receipt when nothing says how we know it worked."""
    if proof(e) != ledger.constants.NOT_CHECKED:
        return ""
    return f" ({ledger.constants.NOT_CHECKED})"


# ---- which tasks repair a debt ------------------------------------------------------


def is_review(e: core.model.Entry) -> bool:
    """Whether `e` is a task that checks others: by its title or by its owner."""
    return e.type == "task" and bool(
        e.title.lower().startswith("review") or CHECKER_RE.match(e.owner)
    )


def fixes(e: core.model.Entry) -> list[str]:
    """The debts that task `e` says it repairs; [] for any other entry."""
    return core.model.ids_of(e.extra.get("fixes")) if e.type == "task" else []


def repairers(
    state: core.model.State, debts: list[str] | None = None
) -> dict[str, list[core.model.Entry]]:
    """{debt: the tasks that say they repair it}, for `debts` or else all; a task that
    was given up repairs nothing."""
    # leaves out entries without a `fixes` link to one of `debts`: they repair none
    which: str = "SELECT src FROM links WHERE kind = 'fixes'"
    if debts is not None:
        which += f" AND dst IN ({', '.join(map(core.book.text, debts))})"
    out: dict[str, list[core.model.Entry]] = {}
    for e in core.book.some(state, f"id IN ({which})").values():
        if e.status not in GIVEN_UP:
            for i in fixes(e):
                out.setdefault(i, []).append(e)
    return out


def step(e: core.model.Entry) -> int:
    """How far the work on `e` is, as a place in STEPS."""
    return STEPS.index(e.status) if e.status in STEPS else 0


def repaired(tasks: list[core.model.Entry]) -> str:
    """The status that `tasks`, which repair one debt, say it has: that of the one that
    is least far; "open" without a task."""
    return STEPS[min(map(step, tasks), default=0)]


def repaired_by(tasks: list[core.model.Entry]) -> str:
    """Why a debt is staged or done that `tasks` repair."""
    return f"repaired by {', '.join(t.id for t in tasks)}"


def repair_command(debt: core.model.Entry, tasks: list[core.model.Entry]) -> str:
    """The command that makes `debt` by hand staged or done, as `tasks` say it is."""
    cmd: str = "land" if debt.status == "staged" else "close"
    if repaired(tasks) == "staged":
        cmd = "staged"
    desc: str = "" if debt.desc else ' --desc "<for a human>"'
    return f'rk {cmd} {debt.id} --note "{repaired_by(tasks)}"{desc}'


# ---- the queue of the planned stages ------------------------------------------------


def _place(e: core.model.Entry) -> Fraction:
    """The place of planned stage `e` in the queue, stored as text."""
    return Fraction(str(e.extra.get("queue", "0")))


def plan_queue(state: core.model.State) -> list[core.model.Entry]:
    """The plan queue: the planned stages by their `queue` value (a Fraction as
    a string), then by id. A shelved stage's stale value is not looked at."""
    # leaves out all but planned stages: the queue has nothing else
    planned: core.model.State = core.book.some(
        state, "type = 'stage' AND status = 'planned'"
    )
    return sorted(
        (x for x in planned.values() if x.type == "stage" and x.status == "planned"),
        key=lambda x: (_place(x), core.model.num(x.id)),
    )


def queue_end(state: core.model.State) -> str:
    """The queue value of a newly planned stage: after the last planned one."""
    q: list[core.model.Entry] = plan_queue(state)
    return str(math.floor(_place(q[-1])) + 1) if q else "1"


def queue_slot(state: core.model.State, before: str | None, after: str | None) -> str:
    """The queue value for a place: midway between planned stage `before` and its
    predecessor (its value - 1 when it is first), or between `after` and its
    successor (its value + 1 when it is last); the end when neither is given.
    The caller leaves the moved stage out of `state`."""
    ref: str | None = before if before is not None else after
    if ref is None:
        return queue_end(state)
    flag, step = ("--before", -1) if before is not None else ("--after", 1)
    tid: str = core.model.resolve(state, ref, stage=True)
    if state[tid].status != "planned":
        raise core.model.LedgerError(
            f"{flag} {ref}: {tid} is {state[tid].status}; the target must be a "
            "planned stage"
        )
    q: list[core.model.Entry] = plan_queue(state)
    i: int = [x.id for x in q].index(tid)
    at: Fraction = _place(q[i])
    if 0 <= i + step < len(q):
        return str((at + _place(q[i + step])) / 2)
    return str(at + step)


def plan_forecast(state: core.model.State) -> dict[str, str]:
    """`~NN` of each planned stage in queue order, as stage-open would give it
    now: the next free NN after `_max_nn` per plain stage; a follow-up (field
    `follows`, a stage with an NN) takes the next free letter of that NN and no
    place in the count. Shelved stages have none. Nothing is stored."""
    used: set[str] = set()
    out: dict[str, str] = {}
    for e in plan_queue(state):
        t: core.model.Entry | None = state.get(str(e.extra.get("follows", "")))
        if t is not None and not ledger.constants.STAGE_RE.match(t.title):
            t = None
        code: str | None = next(
            (c for c in core.model.free_codes(state, t) if c not in used), None
        )
        if code is not None:  # none: the letters b to z are all taken
            used.add(code)
            out[e.id] = f"~{code}"
    return out


# ---- the status and the age that are shown ------------------------------------------


def age(ts: str, now: datetime) -> str:
    """'45m', '5h' or '3d'; a date-only ts counts from local midnight. '?' when it is no
    time, or one that this computer's calendar cannot hold (the year 1 in another
    zone)."""
    try:
        then: datetime = datetime.fromisoformat(ts).astimezone()
    except (ValueError, OverflowError, OSError):
        return "?"
    secs: int = max(int((now - then).total_seconds()), 0)
    if secs < 3600:
        return f"{secs // 60}m"
    if secs < 86400:
        return f"{secs // 3600}h"
    return f"{secs // 86400}d"


def since(e: core.model.Entry) -> str:
    """Age base: a running entry counts from its latest start, others from creation."""
    return e.started if e.status == "running" and e.started else e.created


def shown_status(state: core.model.State, e: core.model.Entry) -> str:
    """The status shown (D-56; display only, nothing stored): an open entry
    that is not a stage, in a planned or shelved stage, shows that stage's
    status; a claimed (open) stage shows running (R4); any other entry its
    stored status."""
    if e.claim:
        return "running"
    st: core.model.Entry | None = state.get(e.stage) if e.stage else None
    if e.type != "stage" and e.status == "open" and st is not None:
        if st.status in ("planned", "shelved"):
            return st.status
    return e.status


def shown_with_claim(state: core.model.State, e: core.model.Entry) -> str:
    """`shown_status`, and for a claimed stage the session's short token (`sid_token`):
    `running aaaaaaaa` (R4: rk list, STATUS.md)."""
    return shown_status(state, e) + (
        f" {core.model.sid_token(e.claim)}" if e.claim else ""
    )


def line_word(e: core.model.Entry, word: str, own: str) -> str:
    """`word`, the status in a line that does not name the type: `event` in place of
    `done` for rk's event (D-641), which would read like a decision. `own`:
    `own_event` of the repo."""
    return "event" if e.type == "event" and word == "done" and not own else word


def has_status(state: core.model.State, e: core.model.Entry, status: str) -> bool:
    """`--status` match: the shown status; a claimed stage shows running but is
    stored open, so --status open lists it too (DB-111 F3)."""
    return shown_status(state, e) == status or (bool(e.claim) and e.status == status)


def shown_open(state: core.model.State, e: core.model.Entry) -> bool:
    """In the open list and its counts (rk list, STATUS.md): shown open."""
    return shown_status(state, e) in ledger.constants.OPEN_STATUSES


def sort_key(e: core.model.Entry) -> tuple[int, int, str, int]:
    """Running first, then open, then the rest; then type order, then id number."""
    rank: int = 0 if e.status == "running" else 1 if core.model.is_open(e) else 2
    builtin: list[str] = list(ledger.constants.BUILTIN_TYPES)
    trank: int = builtin.index(e.type) if e.type in builtin else len(builtin)
    return (rank, trank, e.type, core.model.num(e.id))


# ---- one line about an entry --------------------------------------------------------


def clip(line: str, width: int = ledger.constants.LINE_MAX) -> str:
    """`line`, cut to `width` characters with "..." at its end when it is longer."""
    return line if len(line) <= width else line[: width - 3] + "..."


def _item(
    e: core.model.Entry, now: datetime, width: int = ledger.constants.LINE_MAX
) -> str:
    """The line of an entry in STATUS.md: id, owner, age, title."""
    mark: str = " [imported]" if core.model.is_imported(e) else ""
    return clip(f"- {e.id} ({e.owner}, {age(since(e), now)}) {e.title}{mark}", width)


def _staged_item(e: core.model.Entry, now: datetime) -> str:
    """Staged block line: the item, then ` -- ` and the note. Over LINE_MAX the
    note (first line, at most 40 characters) stays whole and the title is cut."""
    reason: str = str(e.extra.get("reason") or "-")
    line: str = f"{_item(e, now)} -- {core.model.cut_note(reason)}"
    if len(line) <= ledger.constants.LINE_MAX:
        return line
    tail: str = f" -- {reason.splitlines()[0][:40]}"
    return clip(_item(e, now, ledger.constants.LINE_MAX - len(tail)) + tail)


def _stage_line(e: core.model.Entry, state: core.model.State, now: datetime) -> str:
    """The line of an open stage: its status and age, how many tasks it has open."""
    mine: list[str] = [
        x.status for x in state.values() if x.type == "task" and x.stage == e.id
    ]
    tasks: str = ", ".join(
        f"{mine.count(s)} {s}"
        for s in ledger.constants.OPEN_STATUSES[::-1] if s in mine
    )
    return clip(
        f"- {e.id} {e.title} ({shown_with_claim(state, e)} {age(since(e), now)}; "
        f"tasks: {tasks or 'none'})"
    )


def open_entries(state: core.model.State, stage: core.model.Entry) -> int:
    """How many open or running entries (any type) belong to `stage`."""
    return sum(
        1 for x in state.values() if x.stage == stage.id and core.model.is_open(x)
    )


def planned_line(state: core.model.State) -> str:
    """`planned 3: ~03 paper-scan (2 entries), ~04 paper-draft (1), ...` in
    queue order, the open entries of each stage when not 0 (D-56; the first such
    count names its unit), cut between items to LINE_MAX with `+k more`; ""
    when no stage is planned."""
    fc: dict[str, str] = plan_forecast(state)
    items: list[str] = []
    first: bool = True  # the first count names its unit
    for e in plan_queue(state):
        k: int = open_entries(state, e)
        unit: str = (" entry" if k == 1 else " entries") if first else ""
        first = first and not k
        tail: str = f" ({k}{unit})" if k else ""
        items.append(f"{fc.get(e.id, '~?')} {e.title}{tail}")
    n: int = len(items)
    line: str = ""
    for k in range(n, -1, -1):  # k = items shown; k = 0 always fits
        more: list[str] = (
            [f"+{n - k} more: rk list --status planned"] if k < n else []
        )
        line = f"planned {n}: " + ", ".join(items[:k] + more)
        if len(line) <= ledger.constants.LINE_MAX:
            break
    return line if n else ""


# ---- pm/STATUS.md -------------------------------------------------------------------


def render_status(state: core.model.State, now: datetime) -> str:
    """The text of pm/STATUS.md at the time `now`; a section without a line is left
    out. `state` is the ledger as it is stored: with changes laid on top of the
    index LAST_DECISIONS would still name the five from before them."""

    def items(entries: Iterable[core.model.Entry]) -> list[str]:
        """A line for each entry."""
        return [_item(e, now) for e in entries]

    # leaves out entries that are finished and no recent decision: no section has them
    state = core.book.some(
        state, f"{core.book.SHOWN} OR {core.book.LAST_DECISIONS}"
    )
    open_: list[core.model.Entry] = sorted(  # shown open: D-56
        (e for e in state.values() if shown_open(state, e)), key=sort_key
    )
    rest: list[core.model.Entry] = [e for e in open_ if e.type != "stage"]
    staged: list[core.model.Entry] = [e for e in rest if e.status == "staged"]
    users: list[core.model.Entry] = [
        e for e in rest if e.owner == "user" and e.status != "staged"
    ]
    others: list[core.model.Entry] = [e for e in rest if e.owner != "user"]
    todo: list[core.model.Entry] = [e for e in others if e.status == "open"]
    shelved: list[core.model.Entry] = sorted(  # known, not planned now
        (e for e in state.values() if shown_status(state, e) == "shelved"),
        key=sort_key,
    )
    declared: list[str] = sorted(
        {e.type for e in rest} - set(ledger.constants.BUILTIN_TYPES)
    )
    titles: dict[str, str] = {**OPEN_SECTIONS, **{t: f"Open {t}" for t in declared}}
    sections: list[tuple[str, list[str]]] = [
        ("Stages", [_stage_line(e, state, now) for e in open_ if e.type == "stage"]),
        # D-49: work done, not on the base branch yet; the note says where
        ("Staged (done, not landed)", [_staged_item(e, now) for e in staged]),
        ("Running", items(e for e in others if e.status == "running")),
        ("Needs you", items(users)),
        *((x, items(e for e in todo if e.type == typ)) for typ, x in titles.items()),
        ("Planned stages", _planned_items(state, now)),
        ("Shelved", items(shelved)),
        ("Recent decisions", _recent_decisions(state)),
    ]
    out: list[str] = [
        "# Status (generated)",
        "",
        f"Generated from {ledger.constants.LEDGER_REL} by rk.py at "
        f"{now.isoformat(timespec='seconds')}. "
        f"Do not edit: hand edits are blocked and overwritten. Open: {len(open_)}.",
    ]
    for title, lines in sections:
        if lines:
            out += ["", f"## {title}", *lines]
    return "\n".join(out) + "\n"


def _planned_items(state: core.model.State, now: datetime) -> list[str]:
    """The planned stages in queue order, each with its entries shown planned (D-56)
    behind it."""
    fc: dict[str, str] = plan_forecast(state)
    out: list[str] = []
    for e in plan_queue(state):
        out.append(
            clip(
                f"- {fc.get(e.id, '~?')} {e.id} {e.title} "
                f"(entries: {open_entries(state, e)})"
            )
        )
        out += [
            clip(f"  {_item(x, now)}")
            for x in sorted(state.values(), key=sort_key)
            if x.stage == e.id and shown_status(state, x) == "planned"
        ]
    return out


def _recent_decisions(state: core.model.State) -> list[str]:
    """The last RECENT_DECISIONS decisions in force, the newest first: `state` is in
    the order they were added."""
    decs: list[core.model.Entry] = [
        e for e in state.values() if e.type == "decision" and e.status == "done"
    ]
    return [
        clip(f"- {e.id} ({e.owner}, {e.created[:10]}) {e.title}")
        for e in decs[::-1][:RECENT_DECISIONS]
    ]


def write_status(
    repo: Path, state: core.model.State, after_write: bool = False
) -> None:
    """Regenerate STATUS.md. `after_write`: ledger lines were just written. Then a
    file error (a full disk; on Windows a STATUS.md that a sync client, an editor or
    a scanner keeps locked past replace_file's retries) is a warning on stderr, not an
    error: the ledger is right and `rk render` catches up (D-130)."""
    path: Path = repo / ledger.constants.STATUS_REL
    tmp: Path = path.with_name(path.name + ".tmp")
    try:
        core.model.write_utf8(tmp, render_status(state, datetime.now().astimezone()))
        core.model.replace_file(tmp, path)
    except OSError as err:
        if not after_write:
            raise
        try:
            tmp.unlink(missing_ok=True)  # ours, written just above
        except OSError:
            pass
        why: str = f"could not be written ({err.strerror})"
        if ledger.constants.WINDOWS and isinstance(err, PermissionError):
            why = "is locked by another process"
        print(
            f"warning: ledger written, but {ledger.constants.STATUS_REL} {why} and was "
            "not refreshed; "
            "run rk render later",
            file=sys.stderr,
        )

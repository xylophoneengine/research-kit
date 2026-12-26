"""The state of an entry as it is shown: open, done, proven, repaired."""

from __future__ import annotations

import re
from datetime import datetime

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.core import entry_types


def then_ids(e: core.entry.Entry) -> list[str]:
    """The entries that carry decision `e` out; [] for "later", "nothing" or none."""
    return core.entry.ids_of(e.extra.get("then"))

CHECKER_RE: re.Pattern[str] = re.compile(r"^(crit|blind)\d*$")  # a critic's name
STEPS: tuple[str, ...] = ("open", "staged", "done")  # of a repair; running is open


# ---- what became of an entry --------------------------------------------------------
def decision_state(state: core.entry.State, e: core.entry.Entry) -> str:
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
        for i in then_ids(e)
    ]
    if not now or any(s in (*ledger.constants.OPEN_STATUSES, "planned") for s in now):
        return "to do"
    return "carried out" if all(s == "done" for s in now) else "partly dropped"


def proof(e: core.entry.Entry) -> str:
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


def unproved(e: core.entry.Entry) -> str:
    """Tail of a close or land receipt when nothing says how we know it worked."""
    if proof(e) != ledger.constants.NOT_CHECKED:
        return ""
    return f" ({ledger.constants.NOT_CHECKED})"


# ---- which tasks repair a debt ------------------------------------------------------
def is_review(e: core.entry.Entry) -> bool:
    """Whether `e` is a task that checks others: by its title or by its owner."""
    return e.type == "task" and bool(
        e.title.lower().startswith("review") or CHECKER_RE.match(e.owner)
    )


def fixes(e: core.entry.Entry) -> list[str]:
    """The debts that task `e` says it repairs; [] for any other entry."""
    return core.entry.ids_of(e.extra.get("fixes")) if e.type == "task" else []


def repairers(
    state: core.entry.State, debts: list[str] | None = None
) -> dict[str, list[core.entry.Entry]]:
    """{debt: the tasks that say they repair it}, for `debts` or else all; a task that
    was given up repairs nothing."""
    if isinstance(state, entry_types.questions.Answers):
        state = state.repairing(debts)
    out: dict[str, list[core.entry.Entry]] = {}
    for e in state.values():
        if e.status not in ledger.constants.GIVEN_UP:
            for i in fixes(e):
                out.setdefault(i, []).append(e)
    return out


def step(e: core.entry.Entry) -> int:
    """How far the work on `e` is, as a place in STEPS."""
    return STEPS.index(e.status) if e.status in STEPS else 0


def repaired(tasks: list[core.entry.Entry]) -> str:
    """The status that `tasks`, which repair one debt, say it has: that of the one that
    is least far; "open" without a task."""
    return STEPS[min(map(step, tasks), default=0)]


def repaired_by(tasks: list[core.entry.Entry]) -> str:
    """Why a debt is staged or done that `tasks` repair."""
    return f"repaired by {', '.join(t.id for t in tasks)}"


def repair_command(debt: core.entry.Entry, tasks: list[core.entry.Entry]) -> str:
    """The command that makes `debt` by hand staged or done, as `tasks` say it is."""
    cmd: str = "land" if debt.status == "staged" else "close"
    if repaired(tasks) == "staged":
        cmd = "staged"
    desc: str = "" if debt.desc else ' --desc "<for a human>"'
    return f'rk {cmd} {debt.id} --note "{repaired_by(tasks)}"{desc}'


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


def since(e: core.entry.Entry) -> str:
    """Age base: a running entry counts from its latest start, others from creation."""
    return e.started if e.status == "running" and e.started else e.created


def shown_status(state: core.entry.State, e: core.entry.Entry) -> str:
    """The status shown (D-56; display only, nothing stored): an open entry
    that is not a stage, in a planned or shelved stage, shows that stage's
    status; a claimed (open) stage shows running (R4); any other entry its
    stored status."""
    if e.claim:
        return "running"
    st: core.entry.Entry | None = state.get(e.stage) if e.stage else None
    if e.type != "stage" and e.status == "open" and st is not None:
        if st.status in ("planned", "shelved"):
            return st.status
    return e.status


def shown_with_claim(state: core.entry.State, e: core.entry.Entry) -> str:
    """`shown_status`, and for a claimed stage the session's short token (`sid_token`):
    `running aaaaaaaa` (R4: rk list, STATUS.md)."""
    return shown_status(state, e) + (
        f" {core.entry.sid_token(e.claim)}" if e.claim else ""
    )


def line_word(e: core.entry.Entry, word: str, own: str) -> str:
    """`word`, the status in a line that does not name the type: `event` in place of
    `done` for rk's event (D-641), which would read like a decision. `own`:
    `own_event` of the repo."""
    return "event" if e.type == "event" and word == "done" and not own else word


def has_status(state: core.entry.State, e: core.entry.Entry, status: str) -> bool:
    """`--status` match: the shown status; a claimed stage shows running but is
    stored open, so --status open lists it too (DB-111 F3)."""
    return shown_status(state, e) == status or (bool(e.claim) and e.status == status)


def shown_open(state: core.entry.State, e: core.entry.Entry) -> bool:
    """In the open list and its counts (rk list, STATUS.md): shown open."""
    return shown_status(state, e) in ledger.constants.OPEN_STATUSES


def sort_key(e: core.entry.Entry) -> tuple[int, int, str, int]:
    """Running first, then open, then the rest; then type order, then id number."""
    rank: int = 0 if e.status == "running" else 1 if core.entry.is_open(e) else 2
    builtin: list[str] = list(ledger.constants.BUILTIN_TYPES)
    trank: int = builtin.index(e.type) if e.type in builtin else len(builtin)
    return (rank, trank, e.type, core.change.num(e.id))


# ---- one line about an entry --------------------------------------------------------
def clip(line: str, width: int = ledger.constants.LINE_MAX) -> str:
    """`line`, cut to `width` characters with "..." at its end when it is longer."""
    return line if len(line) <= width else line[: width - 3] + "..."


def item(
    e: core.entry.Entry, now: datetime, width: int = ledger.constants.LINE_MAX
) -> str:
    """The line of an entry in STATUS.md: id, owner, age, title."""
    mark: str = " [imported]" if core.entry.is_imported(e) else ""
    return clip(f"- {e.id} ({e.owner}, {age(since(e), now)}) {e.title}{mark}", width)


def staged_item(e: core.entry.Entry, now: datetime) -> str:
    """Staged block line: the item, then ` -- ` and the note. Over LINE_MAX the
    note (first line, at most 40 characters) stays whole and the title is cut."""
    reason: str = str(e.extra.get("reason") or "-")
    line: str = f"{item(e, now)} -- {core.entry.cut_note(reason)}"
    if len(line) <= ledger.constants.LINE_MAX:
        return line
    tail: str = f" -- {reason.splitlines()[0][:40]}"
    return clip(item(e, now, ledger.constants.LINE_MAX - len(tail)) + tail)


def stage_line(e: core.entry.Entry, state: core.entry.State, now: datetime) -> str:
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


def open_entries(state: core.entry.State, stage: core.entry.Entry) -> int:
    """How many open or running entries (any type) belong to `stage`."""
    return sum(
        1 for x in state.values() if x.stage == stage.id and core.entry.is_open(x)
    )

"""The state of an entry as it is shown, the queue, pm/STATUS.md.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import itertools
import math
import string
import sys
from collections.abc import Iterator
from datetime import datetime
from fractions import Fraction
from pathlib import Path

from research_kit.scripts import ledger

RECENT_DECISIONS: int = 5


def decision_state(state: dict[str, ledger.model.Entry], e: ledger.model.Entry) -> str:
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
        for i in ledger.model.then_ids(e)
    ]
    if not now or any(s in (*ledger.constants.OPEN_STATUSES, "planned") for s in now):
        return "to do"
    return "carried out" if all(s == "done" for s in now) else "partly dropped"


def proof(e: ledger.model.Entry) -> str:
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


def _checked_of(a: argparse.Namespace | ledger.add.NewEntry) -> str:
    """--checked (close, staged, land), "" when it is not given."""
    return ledger.inputs.no_placeholder(
        (getattr(a, "checked", None) or "").strip(), "--checked"
    )


def _unproved(e: ledger.model.Entry) -> str:
    """Tail of a close or land receipt when nothing says how we know it worked."""
    return (
        f" ({ledger.constants.NOT_CHECKED})"
        if proof(e) == ledger.constants.NOT_CHECKED
        else ""
    )


def _queue(state: dict[str, ledger.model.Entry]) -> list[ledger.model.Entry]:
    """The plan queue: the planned stages by their `queue` value (a Fraction as
    a string), then by id. A shelved stage's stale value is not looked at."""
    return sorted(
        (x for x in state.values() if x.type == "stage" and x.status == "planned"),
        key=lambda x: (
            Fraction(str(x.extra.get("queue", "0"))),
            ledger.model._num(x.id),
        ),
    )


def _queue_end(state: dict[str, ledger.model.Entry]) -> str:
    """The queue value of a newly planned stage: after the last planned one."""
    q: list[ledger.model.Entry] = _queue(state)
    if not q:
        return "1"
    return str(math.floor(Fraction(str(q[-1].extra.get("queue", "0")))) + 1)


def _queue_slot(
    state: dict[str, ledger.model.Entry], before: str | None, after: str | None
) -> str:
    """The queue value for a place: midway between planned stage `before` and its
    predecessor (its value - 1 when it is first), or between `after` and its
    successor (its value + 1 when it is last); the end when neither is given.
    The caller leaves the moved stage out of `state`."""
    ref: str | None = before if before is not None else after
    if ref is None:
        return _queue_end(state)
    flag: str = "--before" if before is not None else "--after"
    tid: str = ledger.model.resolve(state, ref, stage=True)
    if state[tid].status != "planned":
        raise ledger.model.LedgerError(
            f"{flag} {ref}: {tid} is {state[tid].status}; the target must be a "
            "planned stage"
        )
    q: list[ledger.model.Entry] = _queue(state)
    vals: list[Fraction] = [Fraction(str(x.extra.get("queue", "0"))) for x in q]
    i: int = [x.id for x in q].index(tid)
    if before is not None:
        return str((vals[i - 1] + vals[i]) / 2 if i else vals[i] - 1)
    return str((vals[i] + vals[i + 1]) / 2 if i + 1 < len(vals) else vals[i] + 1)


def _forecast(state: dict[str, ledger.model.Entry]) -> dict[str, str]:
    """`~NN` of each planned stage in queue order, as stage-open would give it
    now: the next free NN after `_max_nn` per plain stage; a follow-up (field
    `follows`, a stage with an NN) takes the next free letter of that NN and no
    place in the count. Shelved stages have none. Nothing is stored."""
    used: set[str] = set()
    out: dict[str, str] = {}
    for e in _queue(state):
        t: ledger.model.Entry | None = state.get(str(e.extra.get("follows", "")))
        codes: Iterator[str] = (
            f"{n:02d}" for n in itertools.count(ledger.model._max_nn(state) + 1)
        )
        if t is not None and ledger.constants.STAGE_RE.match(t.title):
            nn: str = t.title.split("-", 1)[0].rstrip(string.ascii_lowercase)
            codes = iter([nn + c for c in string.ascii_lowercase[1:]])
        code: str | None = next(
            (c for c in codes if c not in used and not ledger.model._matches(state, c)),
            None,
        )
        if code is not None:  # none: the letters b to z are all taken
            used.add(code)
            out[e.id] = f"~{code}"
    return out


# public names for the viewer (ui.py); the private ones stay for the tests
plan_queue = _queue
plan_forecast = _forecast


def age(ts: str, now: datetime) -> str:
    """'45m', '5h' or '3d'; a date-only ts counts from local midnight."""
    try:
        then: datetime = datetime.fromisoformat(ts).astimezone()
    except ValueError:
        return "?"
    secs: int = max(int((now - then).total_seconds()), 0)
    if secs < 3600:
        return f"{secs // 60}m"
    if secs < 86400:
        return f"{secs // 3600}h"
    return f"{secs // 86400}d"


def _since(e: ledger.model.Entry) -> str:
    """Age base: a running entry counts from its latest start, others from creation."""
    return e.started if e.status == "running" and e.started else e.created


def shown_status(state: dict[str, ledger.model.Entry], e: ledger.model.Entry) -> str:
    """The status shown (D-56; display only, nothing stored): an open entry
    that is not a stage, in a planned or shelved stage, shows that stage's
    status; a claimed (open) stage shows running (R4); any other entry its
    stored status."""
    if e.claim:
        return "running"
    st: ledger.model.Entry | None = state.get(e.stage) if e.stage else None
    if e.type != "stage" and e.status == "open" and st is not None:
        if st.status in ("planned", "shelved"):
            return st.status
    return e.status


def _shown_with_claim(
    state: dict[str, ledger.model.Entry], e: ledger.model.Entry
) -> str:
    """`shown_status`, and for a claimed stage the session's short token (`sid_token`):
    `running aaaaaaaa` (R4: rk list, STATUS.md)."""
    return shown_status(state, e) + (
        f" {ledger.model.sid_token(e.claim)}" if e.claim else ""
    )


def _line_word(e: ledger.model.Entry, word: str, own: str) -> str:
    """`word`, the status in a line that does not name the type: `event` in place of
    `done` for rk's event (D-641), which would read like a decision. `own`:
    `own_event` of the repo."""
    return "event" if e.type == "event" and word == "done" and not own else word


def _has_status(
    state: dict[str, ledger.model.Entry], e: ledger.model.Entry, status: str
) -> bool:
    """`--status` match: the shown status; a claimed stage shows running but is
    stored open, so --status open lists it too (DB-111 F3)."""
    return shown_status(state, e) == status or (bool(e.claim) and e.status == status)


def _shown_open(state: dict[str, ledger.model.Entry], e: ledger.model.Entry) -> bool:
    """In the open list and its counts (rk list, STATUS.md): shown open."""
    return shown_status(state, e) in ledger.constants.OPEN_STATUSES


def _sort_key(e: ledger.model.Entry) -> tuple[int, int, str, int]:
    """Running first, then open, then the rest; then type order, then id number."""
    rank: int = 0 if e.status == "running" else 1 if ledger.model._is_open(e) else 2
    builtin: list[str] = list(ledger.constants.BUILTIN_TYPES)
    trank: int = builtin.index(e.type) if e.type in builtin else len(builtin)
    return (rank, trank, e.type, ledger.model._num(e.id))


def _clip(line: str, width: int = ledger.constants.LINE_MAX) -> str:
    return line if len(line) <= width else line[: width - 3] + "..."


def _item(
    e: ledger.model.Entry, now: datetime, width: int = ledger.constants.LINE_MAX
) -> str:
    return _clip(
        f"- {e.id} ({e.owner}, {age(_since(e), now)}) {e.title}"
        + (" [imported]" if ledger.model._imported(e) else ""),
        width,
    )


def _staged_item(e: ledger.model.Entry, now: datetime) -> str:
    """Staged block line: the item, then ` -- ` and the note. Over LINE_MAX the
    note (first line, at most 40 characters) stays whole and the title is cut."""
    reason: str = str(e.extra.get("reason") or "-")
    line: str = f"{_item(e, now)} -- {ledger.model._cut(reason)}"
    if len(line) <= ledger.constants.LINE_MAX:
        return line
    tail: str = f" -- {reason.splitlines()[0][:40]}"
    return _clip(_item(e, now, ledger.constants.LINE_MAX - len(tail)) + tail)


def _stage_line(
    e: ledger.model.Entry, state: dict[str, ledger.model.Entry], now: datetime
) -> str:
    mine: list[ledger.model.Entry] = [
        x for x in state.values() if x.type == "task" and x.stage == e.id
    ]
    parts: list[str] = [
        f"{n} {s}"
        for s in ledger.constants.OPEN_STATUSES[::-1]
        if (n := sum(1 for x in mine if x.status == s))
    ]
    tasks: str = ", ".join(parts) or "none"
    return _clip(
        f"- {e.id} {e.title} ({_shown_with_claim(state, e)} {age(_since(e), now)}; "
        f"tasks: {tasks})"
    )


def _open_entries(
    state: dict[str, ledger.model.Entry], stage: ledger.model.Entry
) -> int:
    """How many open or running entries (any type) belong to `stage`."""
    return sum(
        1 for x in state.values() if x.stage == stage.id and ledger.model._is_open(x)
    )


def _planned_line(state: dict[str, ledger.model.Entry]) -> str:
    """`planned 3: ~03 paper-scan (2 entries), ~04 paper-draft (1), ...` in
    queue order, the open entries of each stage when not 0 (D-56; the first such
    count names its unit), cut between items to LINE_MAX with `+k more`; ""
    when no stage is planned."""
    fc: dict[str, str] = _forecast(state)
    items: list[str] = []
    first: bool = True  # the first count names its unit
    for e in _queue(state):
        k: int = _open_entries(state, e)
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


def render_status(state: dict[str, ledger.model.Entry], now: datetime) -> str:
    open_: list[ledger.model.Entry] = sorted(  # shown open: D-56
        (e for e in state.values() if _shown_open(state, e)), key=_sort_key
    )
    stages: list[ledger.model.Entry] = [e for e in open_ if e.type == "stage"]
    rest: list[ledger.model.Entry] = [e for e in open_ if e.type != "stage"]
    stamp: str = now.isoformat(timespec="seconds")
    out: list[str] = [
        "# Status (generated)",
        "",
        f"Generated from {ledger.constants.LEDGER_REL} by rk.py at {stamp}. "
        f"Do not edit: hand edits are blocked and overwritten. Open: {len(open_)}.",
    ]

    def section(title: str, lines: list[str]) -> None:
        if lines:
            out.extend(["", f"## {title}", *lines])

    section("Stages", [_stage_line(e, state, now) for e in stages])
    section(  # D-49: work done, not on the base branch yet; the note says where
        "Staged (done, not landed)",
        [_staged_item(e, now) for e in rest if e.status == "staged"],
    )
    section(
        "Running",
        [_item(e, now) for e in rest if e.status == "running" and e.owner != "user"],
    )
    section(
        "Needs you",
        [_item(e, now) for e in rest if e.owner == "user" and e.status != "staged"],
    )
    fixed: dict[str, str] = {
        "task": "Open tasks",
        "fetch": "Open fetches",
        "debt": "Open debt",
        "handoff": "Open handoffs",
        "deferred": "Deferred",
    }
    declared: list[str] = sorted(
        {e.type for e in rest} - set(ledger.constants.BUILTIN_TYPES)
    )
    for typ, title in [*fixed.items(), *((t, f"Open {t}") for t in declared)]:
        section(
            title,
            [
                _item(e, now)
                for e in rest
                if e.type == typ and e.status == "open" and e.owner != "user"
            ],
        )
    fc: dict[str, str] = _forecast(state)
    planned: list[str] = []
    for e in _queue(state):  # each stage, then its entries shown planned (D-56)
        planned.append(
            _clip(
                f"- {fc.get(e.id, '~?')} {e.id} {e.title} "
                f"(entries: {_open_entries(state, e)})"
            )
        )
        planned += [
            _clip(f"  {_item(x, now)}")
            for x in sorted(state.values(), key=_sort_key)
            if x.stage == e.id and shown_status(state, x) == "planned"
        ]
    section("Planned stages", planned)
    shelved: list[ledger.model.Entry] = (
        sorted(  # known, not planned now: not in the open view
            (e for e in state.values() if shown_status(state, e) == "shelved"),
            key=_sort_key,
        )
    )
    section("Shelved", [_item(e, now) for e in shelved])
    decs: list[ledger.model.Entry] = [
        e for e in state.values() if e.type == "decision" and e.status == "done"
    ]
    decs.reverse()  # the newest first: `state` is in the order they were added
    section(
        "Recent decisions",
        [
            _clip(f"- {e.id} ({e.owner}, {e.created[:10]}) {e.title}")
            for e in decs[:RECENT_DECISIONS]
        ],
    )
    return "\n".join(out) + "\n"


def write_status(
    repo: Path, state: dict[str, ledger.model.Entry], after_write: bool = False
) -> None:
    """Regenerate STATUS.md. `after_write`: ledger lines were just written. Then a
    file error (a full disk; on Windows a STATUS.md that a sync client, an editor or
    a scanner keeps locked past replace_file's retries) is a warning on stderr, not an
    error: the ledger is right and `rk render` catches up (D-130)."""
    path: Path = repo / ledger.constants.STATUS_REL
    tmp: Path = path.with_name(path.name + ".tmp")
    try:
        ledger.model.write_utf8(tmp, render_status(state, datetime.now().astimezone()))
        ledger.model.replace_file(tmp, path)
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

"""How the changes of a ledger become its entries."""

from __future__ import annotations

from fractions import Fraction

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core

CHECK_FIELDS: tuple[str, ...] = ("result_check", "check_by", "check_key", "unchecked")

# texts of several parts: two computers that each add one keep both, so no line takes a
# part away by leaving it out (`constants.DROPPED` does it)
JOINED: tuple[str, ...] = ("signed_off", "rests_on", "checked_again")


# ---- folding: the lines become entries ----------------------------------------------
def fold(
    events: list[core.change.Line], state: core.entry.Folding | None = None
) -> core.entry.Folding:
    """Fold events into a new state, or into `state` in place when given: in the
    order of their times (`by_time`). A line that fails and was written by a newer
    kit says so (`newer_kit`)."""
    try:
        return fold_as_given(
            core.change.by_time(events), {} if state is None else state
        )
    except ledger.errors.LedgerError as err:
        core.change.newer_kit(events, err)
        raise


def fold_as_given(
    events: list[core.change.Line], state: core.entry.Folding
) -> core.entry.Folding:
    """`state` with `events` put into it in the order given; refuses a line that is
    broken or does not fit the lines before it."""
    for n, ev in events:
        ts, eid, f = core.entry.checked_line(n, ev)
        _check_queue(n, f.get("queue"))
        entry: core.entry.Entry | None = _entry_of(state, n, ev, ts, eid, f)
        if entry is None:  # ignored: the entry's age and lines stay (DB-113)
            continue
        if ev["ev"] != "claim":
            put_fields(entry, _own_fields(entry, f), n)
        if f.get("status") == "running":
            entry.started = ts
        if entry.status != "open":  # stage-close, drop or shelve end a claim
            entry.claim = entry.unclaimed = ""
        if core.entry.later(ts, entry.updated):
            entry.updated = ts
        entry.lines.append(n)
    return state


def _check_queue(n: int, queue: object) -> None:
    """Refuses a place in the queue of the stages that `plan_queue` cannot read."""
    if queue is None:
        return
    try:
        Fraction(queue if isinstance(queue, str) else "")
    except (ValueError, ZeroDivisionError):
        raise ledger.errors.bad_line(
            n, f"bad queue {queue!r}: want a number like 2 or 3/2"
        ) from None


def _entry_of(
    state: core.entry.Folding,
    n: int,
    ev: core.change.Event,
    ts: str,
    eid: str,
    f: dict[str, object],
) -> core.entry.Entry | None:
    """The entry that a line is about, a new one for an add; None for a line without
    effect. Refuses a change of an entry that is not there."""
    if ev["ev"] == "add":
        return core.entry.added_entry(state, n, ts, eid, f)
    if ev["ev"] == "claim":
        return _claim(state, eid, f, n, ev.get("kit"))
    e: core.entry.Entry | None = state.get(eid)
    if e is None and ev["ev"] != "renumber":  # there its add stands further down
        raise ledger.errors.bad_line(n, f"set on unknown id {eid}")
    return e


def _claim(
    state: core.entry.State, eid: str, f: dict[str, object], n: int, kit: object = None
) -> core.entry.Entry | None:
    """A claim line (D-153, D-165): session f["session"] takes open stage `eid`;
    its claim on any other stage ends (one stage per session). A claim on a
    stage that is not open has no effect (None: fold skips the line, `updated`
    and `lines` stay; doctor names it, `_ignored_claims`): a union merge of two
    branches can put it after the stage's close (crit1 W3 F2). An empty session
    (rk stage-unclaim, D-217) ends the stage's claim; `unclaimed` keeps the
    holder until the next claim or status change."""
    sess: object = f.get("session")
    if set(f) != {"session"} or not isinstance(sess, str):
        raise ledger.errors.bad_line(
            n,
            'a claim needs f {"session": <session id>} only',
            ledger.errors.hint_for(kit),
        )
    e: core.entry.Entry | None = state.get(eid)
    if e is None or e.type != "stage":
        raise ledger.errors.bad_line(n, f"claim on {eid}: not a stage")
    if e.status != "open":
        return None
    if not sess:  # a stage that holds no claim keeps `unclaimed` (crit3 m1)
        e.unclaimed, e.claim = e.claim or e.unclaimed, ""
        return e
    for x in state.values():
        if x.claim == sess:
            x.claim = ""
    e.claim, e.unclaimed = sess, ""
    return e


def checks_another(e: core.entry.Entry, f: dict[str, object]) -> bool:
    """Whether `f` holds verdicts for another draft than the one stage `e` has now: the
    other computer had stored its own meanwhile. Verdicts name their draft by its key
    (`cmd_stage_result`); those of a line that names none count for no draft."""
    return bool(f.get("result_check")) and (
        f.get("check_key") != e.extra.get("result_key", "")
    )


def _own_fields(e: core.entry.Entry, f: dict[str, object]) -> dict[str, object]:
    """`f` without the verdicts when they are for another draft than `e` has."""
    if not checks_another(e, f):
        return f
    return {k: v for k, v in f.items() if k not in CHECK_FIELDS}


def put_fields(e: core.entry.Entry, f: dict[str, object], n: int) -> None:
    """`apply_fields`, where a field of JOINED keeps the parts that it had before."""
    core.entry.apply_fields(e, {
        k: _joined(k, e, f) if k in JOINED and isinstance(v, (str, bool)) else v
        for k, v in f.items()
    }, n)


def _joined(key: str, e: core.entry.Entry, f: dict[str, object]) -> str:
    """The value that the field `key` of JOINED has in `e` once a line has set `f`: with
    the ids, or the lines of an answer, that it had before; without the decisions that
    were taken out of `rests_on`."""
    old, new = e.extra.get(key), f[key]
    if key == ledger.constants.ANSWERS:
        return "\n".join(
            core.entry.union(str(old or "").splitlines(), str(new).splitlines())
        )
    out: list[str] = []
    if key == "rests_on":
        out = core.entry.ids_of(
            f.get(ledger.constants.DROPPED, e.extra.get(ledger.constants.DROPPED))
        )
    return ", ".join(
        i
        for i in core.entry.union(core.entry.ids_of(old), core.entry.ids_of(new))
        if i not in out
    )

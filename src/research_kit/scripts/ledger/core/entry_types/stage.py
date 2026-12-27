"""What a stage is: its reason and result, its number, when it was open,
its place in the queue."""

from __future__ import annotations

import itertools
import math
import re
import string
from collections.abc import Iterator
from fractions import Fraction

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.core import entry_types


def stages(state: core.entry.State, *statuses: str) -> list[core.entry.Entry]:
    """The stages, only those of `statuses` when some are given."""
    if isinstance(state, entry_types.questions.Answers):
        state = state.stages(*statuses)
    return [
        e for e in state.values()
        if e.type == "stage" and (not statuses or e.status in statuses)
    ]


def claimed_stage(state: core.entry.State, sess: str) -> core.entry.Entry | None:
    """The stage session `sess` claims (none for ''); only an open one holds a claim."""
    return next((x for x in stages(state, "open") if sess and x.claim == sess), None)


# ---- the number and the folder of a stage -------------------------------------------
def _nn(title: str) -> str:
    """The digits a stage title NN[letter]-<kind>-<topic> begins with."""
    return title.split("-", 1)[0].rstrip(string.ascii_lowercase)


def _max_nn(state: core.entry.State) -> int:
    """The highest NN of a stage title NN[letter]-<kind>-<topic>, imported stages
    too (else the next NN can hit a legacy folder); 0 if none."""
    return max(
        (
            int(_nn(x.title))
            for x in stages(state)
            if ledger.constants.STAGE_RE.match(x.title)
        ),
        default=0,
    )


def free_codes(
    state: core.entry.State, follows: core.entry.Entry | None
) -> Iterator[str]:
    """The codes a new stage can get, the first one first: the numbers after `_max_nn`,
    or for a stage that `follows` one with an NN, that NN with the letters b to z. A
    code that already names an entry (a label, an imported stage) is left out."""
    codes: Iterator[str] = (f"{n:02d}" for n in itertools.count(_max_nn(state) + 1))
    if follows is not None:
        nn: str = _nn(follows.title)
        codes = iter([nn + c for c in string.ascii_lowercase[1:]])
    return (c for c in codes if not entry_types.naming.matches(state, c))


def stage_dir(e: core.entry.Entry) -> str:
    """The folder of stage `e`: pm/stages/P-<n>-<kind>-<topic>/ (n of S-n) for a
    planned title (not imported), else pm/stages/<title>/. The folder keeps the number
    the stage was planned with when it gets another one."""
    if not core.entry.is_imported(e) and ledger.constants.PLAN_RE.match(e.title):
        first: str = (core.entry.numbers_before(e) or [e.id])[0]
        return f"pm/stages/P-{core.change.num(first)}-{e.title}/"
    return f"pm/stages/{e.title}/"


def stage_word(e: core.entry.Entry) -> str:
    """The stage of `e` as a receipt names it."""
    return f"stage {e.stage}" if e.stage else "no stage"

STAGE_FORM: str = "NN[letter]-<kind>-<topic>, e.g. 03b-paper-scan"


# ---- when a stage was open ----------------------------------------------------------
Events = list[tuple[int, dict[str, object]]]  # the lines of the ledger, with numbers
# (open line, close line or None while it is still open) of each time
OpenSpans = list[tuple[int, "int | None"]]


def fields_of(ev: dict[str, object]) -> dict[str, object]:
    """The fields an event sets; none when it has no such part."""
    f: object = ev.get("f")
    return f if isinstance(f, dict) else {}


def close_line(events: Events, sid: str) -> int | None:
    """Line of the event that made stage `sid` done (None while it is not)."""
    line: int | None = None
    for n, ev in events:
        if ev.get("id") == sid and "status" in (f := fields_of(ev)):
            line = n if f["status"] == "done" else None
    return line


def until_close(events: Events, sid: str) -> Events:
    """The lines up to the one that closed stage `sid`, their last one; [] while it is
    not closed."""
    end: int | None = close_line(events, sid)
    k: int = next((k for k, (n, _) in enumerate(events, 1) if n == end), 0)
    return events[:k]


def stage_spans(events: Events, sids: set[str]) -> dict[str, OpenSpans]:
    """For each stage in `sids`: (open line, close line or None) of each time it
    was open, from its add or a reopen to the next close."""
    out: dict[str, OpenSpans] = {s: [] for s in sids}
    for n, ev in events:
        sp: OpenSpans | None = out.get(str(ev.get("id")))
        if sp is None:
            continue
        status: object = fields_of(ev).get("status")
        is_open: bool = bool(sp) and sp[-1][1] is None
        if status == "open" and not is_open:
            sp.append((n, None))
        elif status == "done" and is_open:
            sp[-1] = (sp[-1][0], n)
    return out


def with_add_span(found: OpenSpans, add: int) -> OpenSpans:
    """A stage's spans as its record and doctor count them: `found` (from
    `stage_spans`), and for a stage added not open (imported done) its add line
    as span 0, closed on that line, so a later reopen counts as one."""
    return found if found and found[0][0] == add else [(add, add), *found]


# ---- which entries a stage takes ----------------------------------------------------
def _to_open(st: core.entry.Entry) -> str:
    """The commands that open the planned or shelved stage `st`."""
    if st.status == "planned":
        return f"rk stage-open {st.id}"
    return f"rk set {st.id} --status planned, then rk stage-open {st.id}"


def check_open(
    state: core.entry.State,
    sid: str,
    typ: str,
    status: str,
    fix: str,
    imported: bool = False,
) -> None:
    """Refuse putting an open or running task (or stage) into a stage that is
    done. Only tasks block a stage close; for any other type `stage` means
    "raised in", and an open one may sit in (or be set into) a closed stage. A
    stage entry keeps the old rule: no open stage inside a done one. D-32 (work
    runs only in an open stage): a dropped stage takes no entry, a planned or
    shelved one no running or staged entry; both not for `imported` history (as
    it was)."""
    st: core.entry.Entry | None = state.get(sid) if sid else None
    if st is None:
        return
    if st.status == "dropped" and not imported:
        raise ledger.errors.LedgerError(f"{sid} is dropped and takes no entry: {fix}")
    if (
        st.status in ("planned", "shelved")
        and status in ("running", "staged")
        and not imported
    ):
        # an imported shelved stage is not planned again
        way: str = (
            fix if core.entry.is_imported(st) else f"open the stage: {_to_open(st)}"
        )
        raise ledger.errors.LedgerError(
            f"{sid} is {st.status}: a {status} {typ} cannot go into it (work runs "
            f"only in an open stage): close or shelve it first, or {way}"
        )
    if (
        st.status == "done"
        and typ in ("task", "stage")
        and status in ledger.constants.OPEN_STATUSES
    ):
        art: str = "an" if status == "open" else "a"
        raise ledger.errors.LedgerError(
            f"{sid} is closed (done); {art} {status} {typ} cannot go into it: {fix}"
        )


def check_startable(state: core.entry.State, e: core.entry.Entry) -> None:
    """Refuse starting `e` (rk start, task-brief, brief-check) while its stage is not
    open: work runs only in an open stage. An imported shelved stage cannot be planned
    again, so its text gives no way back. Refuse it also while a decision it rests on
    no longer counts."""
    entry_types.basis.check_startable(state, e)
    st: core.entry.Entry | None = state.get(e.stage) if e.stage else None
    if st is None or st.status not in ("planned", "shelved"):
        check_open(  # done or dropped
            state, e.stage, e.type, "running",
            f"re-stage it first: set {e.id} --stage S-<x>",
        )
        return
    if st.status == "planned":
        raise ledger.errors.LedgerError(
            f"stage {st.id} is planned: {_to_open(st)} first"
        )
    way: str = "" if core.entry.is_imported(st) else f": {_to_open(st)}"
    raise ledger.errors.LedgerError(f"stage {st.id} is shelved{way}")


# ---- the number of a stage that opens -----------------------------------------------
def open_title(state: core.entry.State, topic: str, follows: str | None) -> str:
    """The title of `add stage <kind>-<topic> --open`: the next NN, or with
    `follows` (a stage NN[letter]-...) its NN plus the next letter from b. A code
    that already names an entry (a label, an imported stage) is skipped."""
    st: core.entry.Entry | None = (
        None if follows is None else _followed(state, follows)
    )
    code: str | None = next(free_codes(state, st), None)
    if code is None:
        raise ledger.errors.LedgerError(
            f"--follows {follows}: the letters b to z are all taken"
        )
    return f"{code}-{topic}"


def _followed(state: core.entry.State, follows: str) -> core.entry.Entry:
    """The stage that --follows names; refuses one that has no NN or was given up."""
    st: core.entry.Entry = state[entry_types.naming.resolve(state, follows, stage=True)]
    if st.status == "planned":
        raise ledger.errors.LedgerError(
            f"--follows {follows}: {st.id} ({st.title}) is planned and has no NN "
            "yet; follow an opened stage"
        )
    if st.status not in ("open", "done"):
        raise ledger.errors.LedgerError(
            f"--follows {follows}: {st.id} ({st.title}) is {st.status}; follow an "
            "open or done stage"
        )
    if not ledger.constants.STAGE_RE.match(st.title):
        raise ledger.errors.LedgerError(
            f"--follows {follows}: {st.id} ({st.title}) has no NN title "
            f"({STAGE_FORM})"
        )
    return st


# ---- why a stage was opened, and its checked result (T-508, D-637) ------------------
def sentences(e: core.entry.Entry) -> list[tuple[str, list[str], str]]:
    """The result of stage `e`, one (text, ids, verdict) per sentence. The ids stand
    at its end, "... released (T-5, D-3)"; without such a list the text is the whole
    line. The verdict is "" while nobody has checked it."""
    checks: list[str] = str(e.extra.get("result_check", "")).splitlines()
    out: list[tuple[str, list[str], str]] = []
    for k, line in enumerate(str(e.extra.get("result", "")).splitlines()):
        text, ids = line, []
        if m := core.entry.records_match(line):
            text, ids = m[1] + m[3], [x.strip() for x in m[2].split(",")]
        out.append((text, ids, checks[k] if k < len(checks) else ""))
    return out


def result_gap(e: core.entry.Entry) -> str:
    """Why the result of stage `e` does not count as checked, "" when it does."""
    said: list[tuple[str, list[str], str]] = sentences(e)
    if not said:
        return "has no result"
    if not e.extra.get("result_check"):
        return "has a result that is not checked"
    bad: list[str] = [
        f"{k}. {v}" for k, (_, _, v) in enumerate(said, 1) if v != "supported"
    ]
    return f"has a result that does not hold: {'; '.join(bad)}" if bad else ""


def changed_since_check(
    events: list[core.change.Line], e: core.entry.Entry
) -> list[str]:
    """The sentences of stage `e` with a record that ended (`_ended`) after the line of
    the last check, as `1. It uses A. (D-2 superseded by D-3)`. [] for a result that is
    not checked."""
    if not e.extra.get("result_check"):
        return []
    was: dict[str, object] = {}  # id -> its status so far
    since: dict[str, str] = {}  # id -> how it ended after the check
    for _, ev in events:
        eid: str = str(ev.get("id"))
        f: object = ev.get("f")
        if not isinstance(f, dict):
            continue
        if (
            eid == e.id
            and f.get("result_check")
            and not entry_types.fold.checks_another(e, f)
        ):
            since.clear()
        if how := _ended(was.get(eid), f):
            since[eid] = how
        was[eid] = f.get("status", was.get(eid))
    return [
        f"{k}. {text} ({', '.join(f'{i} {since[i]}' for i in ids if i in since)})"
        for k, (text, ids, _) in enumerate(sentences(e), 1)
        if any(i in since for i in ids)
    ]


def _ended(old: object, f: dict[str, object]) -> str:
    """How the change `f` ends a record that had the status `old`: superseded, dropped,
    shelved, reopened (closed again or not), or a decision made an event. "" for a new
    entry and for a step forward (running, staged, done, a planned stage opened)."""
    if not old:
        return ""
    new: object = f.get("status", old)
    if new in (old, "running", "staged", "done") or (old, new) == ("planned", "open"):
        return "an event now" if f.get("type") == "event" else ""
    if new == "open":
        return "reopened"
    return f"{new} by {f['superseded_by']}" if f.get("superseded_by") else str(new)


def stage_texts(e: core.entry.Entry) -> dict[str, str]:
    """STAGE_FIELDS of stage `e` as show prints them, those without a value left out;
    what an older kit did not ask for is NOT_RECORDED, a draft "not checked"."""
    f: dict[str, str] = {
        k: str(e.extra.get(k, "")) for k in ledger.constants.STAGE_FIELDS
    }
    if e.type == "stage" and e.status in ("open", "done"):
        if f["result"] and not f["result_check"]:
            f["result_check"] = "not checked"
        if e.status == "done" and not f["result"] and not f["unchecked"]:
            f["result"] = ledger.constants.NOT_RECORDED
        f["why"] = f["why"] or ledger.constants.NOT_RECORDED
    return {k: v for k, v in f.items() if v}


def signed_off(st: core.entry.Entry, d: core.entry.Entry) -> bool:
    """Whether decision `d` signed stage `st` off. Up to 0.3.8 the note says so, with
    the number the decision had then."""
    if d.id in core.entry.ids_of(st.extra.get("signed_off")):
        return True
    return d.id in st.links and any(
        re.search(rf"\bsign-off {i}\b", st.note)
        for i in (d.id, *core.entry.numbers_before(d))
    )


# ---- the queue of the planned stages ------------------------------------------------
def _place(e: core.entry.Entry) -> Fraction:
    """The place of planned stage `e` in the queue, stored as text."""
    return Fraction(str(e.extra.get("queue", "0")))


def plan_queue(state: core.entry.State) -> list[core.entry.Entry]:
    """The plan queue: the planned stages by their `queue` value (a Fraction as
    a string), then by id. A shelved stage's stale value is not looked at."""
    return sorted(
        stages(state, "planned"), key=lambda x: (_place(x), core.change.num(x.id))
    )


def queue_end(state: core.entry.State) -> str:
    """The queue value of a newly planned stage: after the last planned one."""
    q: list[core.entry.Entry] = plan_queue(state)
    return str(math.floor(_place(q[-1])) + 1) if q else "1"


def queue_slot(state: core.entry.State, before: str | None, after: str | None) -> str:
    """The queue value for a place: midway between planned stage `before` and its
    predecessor (its value - 1 when it is first), or between `after` and its
    successor (its value + 1 when it is last); the end when neither is given.
    The caller leaves the moved stage out of `state`."""
    ref: str | None = before if before is not None else after
    if ref is None:
        return queue_end(state)
    flag, step = ("--before", -1) if before is not None else ("--after", 1)
    tid: str = entry_types.naming.resolve(state, ref, stage=True)
    if state[tid].status != "planned":
        raise ledger.errors.LedgerError(
            f"{flag} {ref}: {tid} is {state[tid].status}; the target must be a "
            "planned stage"
        )
    q: list[core.entry.Entry] = plan_queue(state)
    i: int = [x.id for x in q].index(tid)
    at: Fraction = _place(q[i])
    if 0 <= i + step < len(q):
        return str((at + _place(q[i + step])) / 2)
    return str(at + step)


def plan_forecast(state: core.entry.State) -> dict[str, str]:
    """`~NN` of each planned stage in queue order, as stage-open would give it
    now: the next free NN after `_max_nn` per plain stage; a follow-up (field
    `follows`, a stage with an NN) takes the next free letter of that NN and no
    place in the count. Shelved stages have none. Nothing is stored."""
    used: set[str] = set()
    out: dict[str, str] = {}
    for e in plan_queue(state):
        t: core.entry.Entry | None = state.get(str(e.extra.get("follows", "")))
        if t is not None and not ledger.constants.STAGE_RE.match(t.title):
            t = None
        code: str | None = next(
            (c for c in free_codes(state, t) if c not in used), None
        )
        if code is not None:  # none: the letters b to z are all taken
            used.add(code)
            out[e.id] = f"~{code}"
    return out


def planned_line(state: core.entry.State) -> str:
    """`planned 3: ~03 paper-scan (2 entries), ~04 paper-draft (1), ...` in
    queue order, the open entries of each stage when not 0 (D-56; the first such
    count names its unit), cut between items to LINE_MAX with `+k more`; ""
    when no stage is planned."""
    fc: dict[str, str] = plan_forecast(state)
    items: list[str] = []
    first: bool = True  # the first count names its unit
    for e in plan_queue(state):
        k: int = entry_types.status.open_entries(state, e)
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

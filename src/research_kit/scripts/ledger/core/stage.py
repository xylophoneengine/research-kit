"""What a stage is: when it opens and starts, its reason and result.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import re

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core

STAGE_FORM: str = "NN[letter]-<kind>-<topic>, e.g. 03b-paper-scan"


# ---- which entries a stage takes ----------------------------------------------------


def _to_open(st: core.model.Entry) -> str:
    """The commands that open the planned or shelved stage `st`."""
    if st.status == "planned":
        return f"rk stage-open {st.id}"
    return f"rk set {st.id} --status planned, then rk stage-open {st.id}"


def _check_stage_open(
    state: core.model.State,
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
    st: core.model.Entry | None = state.get(sid) if sid else None
    if st is None:
        return
    if st.status == "dropped" and not imported:
        raise core.model.LedgerError(f"{sid} is dropped and takes no entry: {fix}")
    if (
        st.status in ("planned", "shelved")
        and status in ("running", "staged")
        and not imported
    ):
        # an imported shelved stage is not planned again
        way: str = (
            fix if core.model._imported(st) else f"open the stage: {_to_open(st)}"
        )
        raise core.model.LedgerError(
            f"{sid} is {st.status}: a {status} {typ} cannot go into it (work runs "
            f"only in an open stage): close or shelve it first, or {way}"
        )
    if (
        st.status == "done"
        and typ in ("task", "stage")
        and status in ledger.constants.OPEN_STATUSES
    ):
        art: str = "an" if status == "open" else "a"
        raise core.model.LedgerError(
            f"{sid} is closed (done); {art} {status} {typ} cannot go into it: {fix}"
        )


def _check_stage_startable(state: core.model.State, e: core.model.Entry) -> None:
    """Refuse starting `e` (rk start, brief-check) while its stage is planned or
    shelved: work runs only in an open stage. An imported shelved stage cannot
    be planned again, so its text gives no way back."""
    st: core.model.Entry | None = state.get(e.stage) if e.stage else None
    if st is None or st.status not in ("planned", "shelved"):
        return
    if st.status == "planned":
        raise core.model.LedgerError(f"stage {st.id} is planned: {_to_open(st)} first")
    way: str = "" if core.model._imported(st) else f": {_to_open(st)}"
    raise core.model.LedgerError(f"stage {st.id} is shelved{way}")


# ---- the number of a stage that opens -----------------------------------------------


def _open_title(state: core.model.State, topic: str, follows: str | None) -> str:
    """The title of `add stage <kind>-<topic> --open`: the next NN, or with
    `follows` (a stage NN[letter]-...) its NN plus the next letter from b. A code
    that already names an entry (a label, an imported stage) is skipped."""
    st: core.model.Entry | None = (
        None if follows is None else _followed(state, follows)
    )
    code: str | None = next(core.model._free_codes(state, st), None)
    if code is None:
        raise core.model.LedgerError(
            f"--follows {follows}: the letters b to z are all taken"
        )
    return f"{code}-{topic}"


def _followed(state: core.model.State, follows: str) -> core.model.Entry:
    """The stage that --follows names; refuses one that has no NN or was given up."""
    st: core.model.Entry = state[core.model.resolve(state, follows, stage=True)]
    if st.status == "planned":
        raise core.model.LedgerError(
            f"--follows {follows}: {st.id} ({st.title}) is planned and has no NN "
            "yet; follow an opened stage"
        )
    if st.status not in ("open", "done"):
        raise core.model.LedgerError(
            f"--follows {follows}: {st.id} ({st.title}) is {st.status}; follow an "
            "open or done stage"
        )
    if not ledger.constants.STAGE_RE.match(st.title):
        raise core.model.LedgerError(
            f"--follows {follows}: {st.id} ({st.title}) has no NN title "
            f"({STAGE_FORM})"
        )
    return st


# ---- why a stage was opened, and its checked result (T-508, D-637) ------------------


def sentences(e: core.model.Entry) -> list[tuple[str, list[str], str]]:
    """The result of stage `e`, one (text, ids, verdict) per sentence. The ids stand
    at its end, "... released (T-5, D-3)"; without such a list the text is the whole
    line. The verdict is "" while nobody has checked it."""
    checks: list[str] = str(e.extra.get("result_check", "")).splitlines()
    out: list[tuple[str, list[str], str]] = []
    for k, line in enumerate(str(e.extra.get("result", "")).splitlines()):
        text, ids = line, []
        if m := core.model._records(line):
            text, ids = m[1] + m[3], [x.strip() for x in m[2].split(",")]
        out.append((text, ids, checks[k] if k < len(checks) else ""))
    return out


def result_gap(e: core.model.Entry) -> str:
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
    events: list[core.model.Line], e: core.model.Entry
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
            and not core.model._checks_another(e, f)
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


def stage_texts(e: core.model.Entry) -> dict[str, str]:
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


def _signed_off(st: core.model.Entry, d: core.model.Entry) -> bool:
    """Whether decision `d` signed stage `st` off. Up to 0.3.8 the note says so, with
    the number the decision had then."""
    if d.id in core.model._ids_of(st.extra.get("signed_off")):
        return True
    return d.id in st.links and any(
        re.search(rf"\bsign-off {i}\b", st.note)
        for i in (d.id, *core.model.numbers_before(d))
    )

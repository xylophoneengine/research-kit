"""What a stage is: when it opens and starts, its reason and result."""

from __future__ import annotations

import itertools
import re
import string
from collections.abc import Iterator

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core

STAGE_FORM: str = "NN[letter]-<kind>-<topic>, e.g. 03b-paper-scan"


def _check_stage_open(
    state: dict[str, core.model.Entry],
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
    if st is not None and not imported and st.status == "dropped":
        raise core.model.LedgerError(f"{sid} is dropped and takes no entry: {fix}")
    if (
        st is not None
        and not imported
        and status in ("running", "staged")
        and st.status in ("planned", "shelved")
    ):
        way: str = "open the stage: " + (
            f"rk stage-open {sid}" if st.status == "planned"
            else f"rk set {sid} --status planned, then rk stage-open {sid}"
        )
        if core.model._imported(st):  # an imported shelved stage is not planned again
            way = fix
        raise core.model.LedgerError(
            f"{sid} is {st.status}: a {status} {typ} cannot go into it (work runs "
            f"only in an open stage): close or shelve it first, or {way}"
        )
    if (
        typ in ("task", "stage")
        and st is not None
        and status in ledger.constants.OPEN_STATUSES
        and st.status == "done"
    ):
        art: str = "an" if status == "open" else "a"
        raise core.model.LedgerError(
            f"{sid} is closed (done); {art} {status} {typ} cannot go into it: {fix}"
        )


def _check_stage_startable(
    state: dict[str, core.model.Entry], e: core.model.Entry
) -> None:
    """Refuse starting `e` (rk start, brief-check) while its stage is planned or
    shelved: work runs only in an open stage. An imported shelved stage cannot
    be planned again, so its text gives no way back."""
    st: core.model.Entry | None = state.get(e.stage) if e.stage else None
    if st is None or st.status not in ("planned", "shelved"):
        return
    if st.status == "planned":
        raise core.model.LedgerError(
            f"stage {st.id} is planned: rk stage-open {st.id} first"
        )
    way: str = (
        "" if core.model._imported(st)
        else f": rk set {st.id} --status planned, then rk stage-open {st.id}"
    )
    raise core.model.LedgerError(f"stage {st.id} is shelved{way}")


def _open_title(
    state: dict[str, core.model.Entry], topic: str, follows: str | None
) -> str:
    """The title of `add stage <kind>-<topic> --open`: the next NN, or with
    `follows` (a stage NN[letter]-...) its NN plus the next letter from b. A code
    that already names an entry (a label, an imported stage) is skipped."""
    codes: Iterator[str] = (
        f"{n:02d}" for n in itertools.count(core.model._max_nn(state) + 1)
    )
    if follows is not None:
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
        nn: str = st.title.split("-", 1)[0].rstrip(string.ascii_lowercase)
        codes = iter([nn + c for c in string.ascii_lowercase[1:]])
    for code in codes:
        if not core.model._matches(state, code):
            return f"{code}-{topic}"
    raise core.model.LedgerError(
        f"--follows {follows}: the letters b to z are all taken"
    )


# ---- why a stage was opened, and its checked result (T-508, D-637) -----------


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
    events: list[tuple[int, dict[str, object]]], e: core.model.Entry
) -> list[str]:
    """The sentences of stage `e` with a record that ended after the line of the last
    check, as `1. It uses A. (D-2 superseded by D-3)`: superseded, dropped, shelved,
    reopened (closed again or not), or a decision made an event. A step forward
    (running, staged, done, a planned stage opened) ends nothing. [] for a result
    that is not checked."""
    if not e.extra.get("result_check"):
        return []
    was: dict[str, object] = {}
    since: dict[str, str] = {}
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
        old: object = was.get(eid)
        new: object = f.get("status", old)
        if old and new not in (old, "running", "staged", "done") and (old, new) != (
            "planned", "open"
        ):
            by: str = f" by {f['superseded_by']}" if f.get("superseded_by") else ""
            since[eid] = "reopened" if new == "open" else f"{new}{by}"
        elif old and f.get("type") == "event":
            since[eid] = "an event now"
        was[eid] = new
    return [
        f"{k}. {text} ({', '.join(f'{i} {since[i]}' for i in ids if i in since)})"
        for k, (text, ids, _) in enumerate(sentences(e), 1)
        if any(i in since for i in ids)
    ]


def stage_texts(e: core.model.Entry) -> dict[str, str]:
    """STAGE_FIELDS of stage `e` as show prints them, those without a value left out;
    what an older kit did not ask for is NOT_RECORDED, a draft "not checked"."""
    f: dict[str, str] = {
        k: str(e.extra.get(k, "")) for k in ledger.constants.STAGE_FIELDS
    }
    if e.type != "stage" or e.status not in ("open", "done"):
        return {k: v for k, v in f.items() if v}
    if f["result"] and not f["result_check"]:
        f["result_check"] = "not checked"
    if e.status == "done" and not f["result"] and not f["unchecked"]:
        f["result"] = ledger.constants.NOT_RECORDED
    f["why"] = f["why"] or ledger.constants.NOT_RECORDED
    return {k: v for k, v in f.items() if v}


def _signed_off(st: core.model.Entry, d: core.model.Entry) -> bool:
    """Whether decision `d` signed stage `st` off. Up to 0.3.8 the note says so, with
    the number the decision had then."""
    return (
        d.id in core.model._ids_of(st.extra.get("signed_off"))
        or d.id in st.links
        and any(
            re.search(rf"\bsign-off {i}\b", st.note)
            for i in (d.id, *core.model.numbers_before(d))
        )
    )

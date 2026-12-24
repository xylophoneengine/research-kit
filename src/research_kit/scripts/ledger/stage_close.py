"""The result of a stage, and its close.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from research_kit.scripts import ledger

RULE_WORD_RE: re.Pattern[str] = re.compile(r"\b(always|never|only)\b", re.I)
VERDICT_RE: re.Pattern[str] = re.compile(r"supported|(?:too strong|wrong):\s*\S.*")


def _sign_off_problems(
    state: dict[str, ledger.model.Entry], sid: str, sign: str | None, reopened: int = 0
) -> list[str]:
    """Why `sign` is not a valid sign-off for stage `sid` (empty = valid).
    `reopened`: ledger line of a reopen of the stage after `sign` was logged (0:
    none, `_reopen_line`); it signed off the earlier close, not this one."""
    fix: str = (
        f"ask the user to sign off {sid}: show the user the result with the question "
        f"(rk show {sid} --field result); only after the user has given it, log "
        f'it (add decision "sign-off: {state[sid].title}" --owner user --desc <text> '
        f'--then "nothing:<why>" --because <the user\'s words> --link {sid}) and pass '
        "its id. Never log a sign-off the user has not given"
    )
    if not sign:
        return [f"needs --sign-off D-<m>, a user decision with --link {sid}; {fix}"]
    d: ledger.model.Entry | None = state.get(sign)
    if d is None or d.type != "decision":
        return [f"{sign} is not a decision; {fix}"]
    out: list[str] = []
    if d.owner != "user":
        out.append(f"{sign} has owner {d.owner}; the sign-off needs owner user")
    if d.status != "done":
        out.append(f"{sign} is {d.status}, not in force")
    if sid not in d.links:  # its stage field alone is not enough: decisions
        # default to the caller's open stage, so any user decision would pass
        out.append(f"{sign} does not link {sid} (--link {sid}); {fix}")
    elif sid in ledger.model.then_ids(
        d
    ):  # linked as the work that carries the decision out
        out.append(f"{sign} names {sid} in --then, so it does not sign it off; {fix}")
    elif sign in str(state[sid].extra.get("why_from", "")).split(", "):  # T-508
        out.append(f"{sign} is what {sid} was opened from, not its sign-off; {fix}")
    if reopened:
        out.append(
            f"{sign} was logged before {sid} was reopened (line {reopened}); a "
            f"reopened stage needs a new sign-off; {fix}"
        )
    return out


def _reopen_line(
    events: list[tuple[int, dict[str, object]]], sid: str, sign: str
) -> int:
    """Line of the last reopen of stage `sid` (a set to open) after decision `sign`
    was logged; 0 if none. The stage-open of a planned stage (planned -> open) is no
    reopen."""
    line: int = 0
    was: object = None
    for n, ev in events:
        if ev.get("id") == sign and ev.get("ev") == "add":
            line = 0
        f: object = ev.get("f")
        if ev.get("id") != sid or not isinstance(f, dict):
            continue
        if ev.get("ev") == "set" and f.get("status") == "open" and was != "planned":
            line = n
        was = f.get("status", was)
    return line


def _stage_checks(repo: Path, ref: str, local: bool, hard_only: bool = False) -> None:
    """The doctor checks of one open stage, before it is closed: prints what
    they find; refuses (LedgerError) on a missing ref or stage folder.
    `local`: pm/ is local only (`_findings`). `hard_only`: the rerun under the
    lock (DB-21), silent unless it refuses."""
    raw: bytes = (repo / ledger.constants.LEDGER_REL).read_bytes()
    events: list[tuple[int, dict[str, object]]] = ledger.store._parse(raw)
    state: dict[str, ledger.model.Entry] = ledger.model.fold(events)
    sid: str = ledger.model.resolve(state, ref, stage=True)
    if state[sid].status != "open":
        return  # refused below, with the reason
    found, notes = ledger.checks._findings(repo, raw, events, state, sid, False, local)
    if not found or (hard_only and not any(h for h, _, _ in found)):
        return  # the git and pm notes alone are not worth a line (D-73)
    n_hard: int = ledger.checks._print_findings(found, notes, f"checks {sid}")
    if n_hard:
        raise ledger.model.LedgerError(
            f"stage-close {sid} refused: {n_hard} HARD finding(s) above; a missing "
            "ref: restore the file or set <id> --ref-drop <path>; a missing stage "
            f"folder: restore {ledger.model._stage_dir(state[sid])}"
        )


def _named_by(state: dict[str, ledger.model.Entry], e: ledger.model.Entry) -> list[str]:
    """The entries logged after `e` that link it (`state` is in the order they were
    added)."""
    ids: list[str] = list(state)
    return [i for i in ids[ids.index(e.id) + 1:] if e.id in state[i].links]


def event_candidates(
    state: dict[str, ledger.model.Entry], sid: str
) -> list[ledger.model.Entry]:
    """Events of stage `sid` that may be decisions (D-641): a later entry links
    them, or their title reads like a rule. In ledger order."""
    return [
        e for e in state.values()
        if e.type == "event" and e.stage == sid and e.status == "done"
        and (RULE_WORD_RE.search(e.title) or _named_by(state, e))
    ]


def _say_candidates(repo: Path, state: dict[str, ledger.model.Entry], sid: str) -> None:
    found: list[ledger.model.Entry] = event_candidates(state, sid)
    if not found or ledger.model.own_event(repo):
        return
    what: str = "1 event may be a decision"
    if len(found) > 1:
        what = f"{len(found)} events may be decisions"
    print(
        f"{what} (a later entry names it, or it reads like a rule); ask the user, "
        "then: rk set ID --type decision --owner NAME --desc TEXT --then WHAT "
        "--because TEXT"
    )
    for e in found:
        by: str = ", ".join(_named_by(state, e))
        print(f"- {e.id} {e.title}{f' (named by {by})' if by else ''}")


RESULT_STEPS: str = (
    "rk stage-result {sid} --file DRAFT stores it, then rk stage-result {sid} "
    "--verdicts FILE --who NAME stores the check by an agent that did not do the work"
)


def _file_lines(name: str, flag: str) -> list[str]:
    """The lines of a text file an agent wrote, stripped, without the empty ones."""
    try:
        text: str = Path(name).read_text(encoding="utf-8-sig")
    except OSError as err:
        raise ledger.model.LedgerError(f"{flag} {name}: {err.strerror}") from None
    except UnicodeDecodeError:
        raise ledger.model.LedgerError(f"{flag} {name}: not UTF-8 text") from None
    return [x.strip() for x in text.splitlines() if x.strip()]


def _record_state(state: dict[str, ledger.model.Entry], eid: str) -> str:
    """`T-5 done (ran the tests): title`: what the ledger says of a record now."""
    e: ledger.model.Entry | None = state.get(eid)
    if e is None:
        return f"{eid} unknown"
    more: str = ledger.status.proof(e)
    if e.status == "superseded":
        more = f"by {e.extra.get('superseded_by', '?')}"
    elif e.type == "decision" and e.status == "done":
        more = ledger.status.decision_state(state, e)
    return (
        f"{eid} {ledger.status.shown_status(state, e)}{f' ({more})' if more else ''}"
        f": {e.title}"
    )


def _no_record(state: dict[str, ledger.model.Entry], ids: list[str]) -> str:
    """Why no verdict makes a sentence with these `ids` supported, "" when one can."""
    gone: list[str] = [i for i in ids if i not in state]
    if gone:
        return f"{', '.join(gone)} {'does' if len(gone) == 1 else 'do'} not exist"
    return "" if ids else "no existing record at its end, as in (T-5, D-3)"


def _next_result(e: ledger.model.Entry, rest: str) -> str:
    """The next `rk stage-result` call for stage `e`, open or closed."""
    late: str = " --afterwards" if e.status == "done" else ""
    return f"rk stage-result {e.id}{late} {rest}"


def _say_result(state: dict[str, ledger.model.Entry], e: ledger.model.Entry) -> None:
    """The result of stage `e` with what the ledger says of each record: what the
    agent that checks it starts from."""
    said: list[tuple[str, list[str], str]] = ledger.record.sentences(e)
    s: str = "" if len(said) == 1 else "s"
    print(f"stored the result of {e.id}: {len(said)} sentence{s}, not checked")
    for k, (text, ids, _) in enumerate(said, 1):
        print(f"{k}. {text}")
        for i in ids:
            print(f"   {_record_state(state, i)}")
        if lack := _no_record(state, ids):
            print(f"   unsupported: {lack}; no verdict makes it supported")
    print(
        "next: an agent that did not do the work compares each sentence with its "
        "records and writes one line per sentence into a file: supported, too "
        "strong: WHY, or wrong: WHY; then "
        + _next_result(e, "--verdicts FILE --who NAME")
    )


def _draft_closed(repo: Path, e: ledger.model.Entry) -> bool:
    """The draft of stage `e` is older than its close: it stays as it is."""
    events: list[tuple[int, dict[str, object]]] = ledger.store.read_events(repo)
    upto: list[tuple[int, dict[str, object]]] = ledger.record._until_close(events, e.id)
    return bool(upto and e.extra.get("result")) and not any(
        ev.get("id") == e.id and isinstance(f := ev.get("f"), dict) and f.get("result")
        for _, ev in events[len(upto):]
    )


def _say_verdicts(repo: Path, e: ledger.model.Entry) -> None:
    """Every sentence with its verdict and records: whoever checked sees when the
    verdicts went to another draft than the one that was read."""
    said: list[tuple[str, list[str], str]] = ledger.record.sentences(e)
    n: int = sum(1 for _, _, v in said if v == "supported")
    print(f"checked {e.id}: {n} of {len(said)} sentences supported")
    for k, (text, ids, v) in enumerate(said, 1):
        print(f"{k}. {text}: {v}" + (f" ({', '.join(ids)})" if ids else ""))
    if n < len(said) and _draft_closed(repo, e):
        print(
            "next: the draft is from before the close and stays; rk set "
            f"{e.id} --correction TEXT puts a line beside it"
        )
    elif n < len(said):
        print(f"next: correct the draft, then {_next_result(e, '--file DRAFT')}")


def _check_afterwards(repo: Path, e: ledger.model.Entry, a: argparse.Namespace) -> None:
    """What --afterwards still writes (T-508, D-644): what the stage lacks, in any
    order. A checked result, one from before the close, and a why, origin or turns
    that are there stay."""
    beside: str = f"rk set {e.id} --correction TEXT puts a line beside it"
    for flag, given, key in (
        ("--why", a.why is not None, "why"), ("--from", a.from_, "why_from"),
        ("--turns", a.turns, "turns"),
    ):
        if given and e.extra.get(key):
            raise ledger.model.LedgerError(
                f"{flag}: {e.id} has this already and keeps it; {beside}"
            )
    if a.file is None and a.verdicts is None:
        return
    if not ledger.record.result_gap(e):
        raise ledger.model.LedgerError(
            f"the result of {e.id} is checked and stays; {beside}"
        )
    if a.file is not None and _draft_closed(repo, e):
        raise ledger.model.LedgerError(
            f"the result of {e.id} is from before the close; {beside}"
        )


def _cmd_stage_result(a: argparse.Namespace) -> int:
    """The result of a stage (T-508, D-637): the draft, the verdicts on it, the turning
    points; a closed stage takes them with --afterwards, which also gives a stage,
    open or closed, the why it lacks."""
    repo: Path = ledger.inputs._repo(a)
    who: str = ledger.model._name(a.who, "--who")
    ledger.inputs._check_stages_allowed(repo)
    late: str = (  # opened by an older kit
        "a stage that opened without a why takes it with --afterwards (rk "
        f"stage-result {a.id} --afterwards --why TEXT --from D-n)"
    )
    if (a.why is not None or a.from_) and not a.afterwards:
        raise ledger.model.LedgerError(
            f"--why and --from: a stage gets them at stage-open and keeps them; {late}"
        )
    if a.file is None and a.verdicts is None and not (a.turns or a.why or a.from_):
        raise ledger.model.LedgerError(
            "stage-result needs --file DRAFT, --verdicts FILE or --turns ID[,ID...]"
        )
    draft: list[str] = [] if a.file is None else _file_lines(a.file, "--file")
    if a.file is not None and not draft:
        raise ledger.model.LedgerError(f"--file {a.file}: no sentence in it")
    if len(draft) > ledger.constants.RESULT_MAX:
        raise ledger.model.LedgerError(
            f"--file {a.file}: {len(draft)} sentences; a result has at most "
            f"{ledger.constants.RESULT_MAX}, one per line"
        )
    checks: list[str] = (
        [] if a.verdicts is None else _file_lines(a.verdicts, "--verdicts")
    )
    for k, line in enumerate(checks, 1):
        if not VERDICT_RE.fullmatch(line):
            raise ledger.model.LedgerError(
                f"--verdicts line {k}, {line!r}: want supported, too strong: WHY, or "
                "wrong: WHY"
            )
    made: list[str] = []

    def build(state: dict[str, ledger.model.Entry]) -> list[dict[str, object]]:
        e: ledger.model.Entry = state[ledger.model.resolve(state, a.id, stage=True)]
        if e.status not in ("open", "done"):
            raise ledger.model.LedgerError(f"{e.id} is {e.status}: it has no result")
        if e.status == "done" and not a.afterwards:
            raise ledger.model.LedgerError(
                f"{e.id} is closed: --afterwards writes what it lacks"
            )
        if e.status == "open" and a.afterwards and (
            a.file is not None or a.verdicts is not None or a.turns
        ):
            raise ledger.model.LedgerError(
                f"{e.id} is open: it takes --file, --verdicts and --turns without "
                "--afterwards, which here takes --why and --from only"
            )
        if a.afterwards:
            _check_afterwards(repo, e, a)  # under append's lock
        f: dict[str, object] = {}
        if a.why is not None:
            f.update(why=ledger.inputs._one_line(a.why, "--why"), why_by="afterwards")
        if a.from_:
            ids: list[str] = ledger.record._from_ids(state, a.from_, e)
            f.update(why_from=", ".join(ids), links=ledger.model._union(e.links, ids))
        if draft:
            f.update(result="\n".join(draft), result_by=who, result_check="",
                     check_by="")  # fmt: skip
            # its text, author and time: the same words on another computer may name
            # other entries, so they are another draft
            key: str = ledger.model.line_key(
                ledger.model.make_event(who, "set", e.id, f)
            )
            f["result_key"] = key[:ledger.constants.ON_HEX]
        if a.verdicts is not None:
            f.update(_verdict_fields(state, e, checks, who))
        if a.turns:
            turns: list[str] = ledger.inputs._links(state, a.turns, "--turns")
            if not 0 < len(turns) <= ledger.constants.TURNS_MAX:
                raise ledger.model.LedgerError(
                    f"--turns names {len(turns)} entries: want at least one and at "
                    f"most {ledger.constants.TURNS_MAX}"
                )
            f["turns"] = ", ".join(turns)
        made.append(e.id)
        return [ledger.model.make_event(who, "set", e.id, f)]

    state: dict[str, ledger.model.Entry] = ledger.store.append(repo, build)
    e: ledger.model.Entry = state[made[0]]
    for key, given in (("why", a.why), ("why_from", a.from_), ("turns", a.turns)):
        if given:
            print(f"stored for {e.id}: {key}: {e.extra[key]}")
    if draft:
        _say_result(state, e)
    if a.verdicts is not None:
        _say_verdicts(repo, e)
    return 0


def _verdict_fields(
    state: dict[str, ledger.model.Entry],
    e: ledger.model.Entry,
    checks: list[str],
    who: str,
) -> dict[str, object]:
    """--verdicts: one line per sentence of the result of `e`, not by its author. A
    sentence without a record, or with one that does not exist, is unsupported,
    whatever the check says."""
    said: list[tuple[str, list[str], str]] = ledger.record.sentences(e)
    n: int = len(said)
    if not n:
        raise ledger.model.LedgerError(
            f"--verdicts: {e.id} has no result yet (--file DRAFT)"
        )
    if who.lower() == str(e.extra.get("result_by", "")).lower():
        raise ledger.model.LedgerError(
            f"--verdicts: {who} wrote the result of {e.id}; an agent that did not do "
            "the work checks it (--who NAME)"
        )
    if len(checks) != n:
        raise ledger.model.LedgerError(
            f"--verdicts: {len(checks)} line{'' if len(checks) == 1 else 's'} for "
            f"{n} sentence{'' if n == 1 else 's'}; want one line each"
        )
    bare: list[str] = [
        f"{k}. {text} ({lack})" for k, (text, ids, _) in enumerate(said, 1)
        if checks[k - 1] == "supported" and (lack := _no_record(state, ids))
    ]
    if bare:
        raise ledger.model.LedgerError(
            f"--verdicts: supported, but a record is missing: {'; '.join(bare)}; a new "
            "draft names the record or leaves the sentence out"
        )
    f: dict[str, object] = {
        "result_check": "\n".join(checks), "check_by": who,
        "check_key": e.extra.get("result_key", ""),
    }
    if e.extra.get("unchecked") and all(x == "supported" for x in checks):
        f["unchecked"] = ""  # closed without the check, which is there now
    return f


def _cmd_stage_close(a: argparse.Namespace) -> int:
    repo: Path = ledger.inputs._repo(a)
    local: bool = (
        ledger.rules.read_config(repo)["pm"] == "local"
    )  # broken: refused, no write
    who: str = ledger.model._name(a.who, "--who")
    unchecked: str = (
        ""
        if a.unchecked is None
        else ledger.inputs._one_line(a.unchecked, "--unchecked")
    )
    a.ref = ledger.refs._check_refs(repo, a.ref)
    state: dict[str, ledger.model.Entry] = ledger.store.load(repo)
    st: ledger.model.Entry = state[ledger.model.resolve(state, a.id, stage=True)]
    folder: Path | None = ledger.record._record_folder(repo, st)
    if (  # a closed stage without the record of its last close: write it only
        st.status == "done"
        and folder is not None
        and not ledger.record._record_current(
            ledger.record._file_text(folder / ledger.constants.STAGE_RECORD),
            ledger.store.read_events(repo),
            st.id,
        )
    ):
        print(f"{st.id} is already closed; no ledger line written")
        print(ledger.record._write_stage_record(repo, st))
        return 0
    _stage_checks(repo, a.id, local)
    out: list[str] = []
    closed: list[str] = []

    def build(state: dict[str, ledger.model.Entry]) -> list[dict[str, object]]:
        sid: str = ledger.model.resolve(state, a.id, stage=True)
        stage: ledger.model.Entry = state[sid]
        sign: str = a.sign_off or ""
        if sign and sign not in state and ledger.model._matches(state, sign):
            sign = ledger.model.resolve(
                state, sign
            )  # a label; an unknown ref stays as given
        if stage.status != "open":  # the one reason: the rest would not apply
            raise ledger.model.LedgerError(
                f"stage-close {sid} refused: {sid} is {stage.status}, not open"
            )
        _stage_checks(repo, sid, local, hard_only=True)  # R5, DB-21: the lock's view
        problems: list[str] = []
        busy: list[ledger.model.Entry] = sorted(
            (
                e
                for e in state.values()
                if e.type == "task" and e.stage == sid and ledger.model._is_open(e)
            ),
            key=lambda e: ledger.model._num(e.id),
        )
        if busy:
            t: str = busy[0].id
            land: str = (
                "land the staged ones once merged (rk land T-<n>...), "
                if any(e.status == "staged" for e in busy) else ""
            )
            problems.append(
                ", ".join(f"{e.id} {e.status}" for e in busy)
                + f": {land}close, drop, shelve, re-stage (set {t} --stage S-<x>) or "
                f"defer them (add deferred ... --desc T --link {t}, then drop {t} "
                '--note "deferred as DF-<k>")'
            )
        # append's lock
        events: list[tuple[int, dict[str, object]]] = ledger.store.read_events(repo)
        gap: str = ledger.record.result_gap(
            stage
        )  # T-508, D-639: before the sign-off on it
        way: str = RESULT_STEPS.format(sid=sid)
        stale: list[str] = (
            [] if gap else ledger.record.changed_since_check(events, stage)
        )
        if stale:
            gap = "has sentences whose records changed since the check: " + "; ".join(
                stale
            )
            way = f"check it again: rk stage-result {sid} --verdicts FILE --who NAME"
        if gap and not unchecked:
            problems.append(
                f"{sid} {gap} ({way}; --unchecked WHY closes without, and the stage "
                "then shows as not checked)"
            )
        elif unchecked and not gap:
            problems.append(f"the result of {sid} is checked: leave --unchecked out")
        problems += _sign_off_problems(
            state, sid, sign, _reopen_line(events, sid, sign)
        )
        if problems:
            raise ledger.model.LedgerError(
                f"stage-close {sid} refused: " + "; ".join(problems)
            )
        f: dict[str, object] = {
            "status": "done",
            "note": ledger.inputs._note_plus(
                stage.note, "closed"
            ),  # no number: it could move
            "signed_off": ", ".join(
                ledger.model._union(
                    ledger.model._ids_of(stage.extra.get("signed_off")), [sign]
                )
            ),
            "links": ledger.model._union(stage.links, [sign]),
        }
        if "reason" in stage.extra:  # a reopen's why must not stand beside done
            f["reason"] = "closed"
        if unchecked:
            f["unchecked"] = unchecked
        if stale:  # the check no longer holds: --afterwards takes a new one
            f.update(result_check="", check_by="")
        if a.ref:
            f["refs"] = ledger.model._union(stage.refs, a.ref)
        out.append(f"closed {sid}: sign-off {sign}")
        closed.append(sid)
        ev: dict[str, object] = ledger.model.make_event(who, "set", sid, f)
        ev["rules"] = ledger.rules.rule_stamps(repo)
        return [ev]

    state = ledger.store.append(repo, build)
    print(out[0])
    print(ledger.record._write_stage_record(repo, state[closed[0]]))
    _say_candidates(repo, state, closed[0])
    return 0

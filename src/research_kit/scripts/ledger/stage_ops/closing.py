"""rk stage-result and rk stage-close: the result of a stage, and its close.

A part of the ledger store: __init__.py lists all of them.

The result is a draft, one sentence per line with its records; an agent that did not do
the work gives each sentence a verdict; then the user signs the stage off. The functions
that end in _problems return what stands in the way of the close, so that one refusal
names all of it.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git, show, stage_ops

RULE_WORD_RE: re.Pattern[str] = re.compile(r"\b(always|never|only)\b", re.I)
VERDICT_RE: re.Pattern[str] = re.compile(r"supported|(?:too strong|wrong):\s*\S.*")
RESULT_STEPS: str = (
    "rk stage-result {sid} --file DRAFT stores it, then rk stage-result {sid} "
    "--verdicts FILE --who NAME stores the check by an agent that did not do the work"
)
Sentences = list[tuple[str, list[str], str]]  # core.stage.sentences: text, ids, verdict


# ---- the files of rk stage-result ---------------------------------------------------


def _file_lines(name: str, flag: str) -> list[str]:
    """The lines of a text file an agent wrote, stripped, without the empty ones."""
    try:
        text: str = Path(name).read_text(encoding="utf-8-sig")
    except OSError as err:
        raise core.model.LedgerError(f"{flag} {name}: {err.strerror}") from None
    except UnicodeDecodeError:
        raise core.model.LedgerError(f"{flag} {name}: not UTF-8 text") from None
    return [x.strip() for x in text.splitlines() if x.strip()]


def _read_draft(name: str | None) -> list[str]:
    """The sentences of --file, none without it; refuses no sentence or too many."""
    if name is None:
        return []
    draft: list[str] = _file_lines(name, "--file")
    if not draft:
        raise core.model.LedgerError(f"--file {name}: no sentence in it")
    if len(draft) > ledger.constants.RESULT_MAX:
        raise core.model.LedgerError(
            f"--file {name}: {len(draft)} sentences; a result has at most "
            f"{ledger.constants.RESULT_MAX}, one per line"
        )
    return draft


def _read_verdicts(name: str | None) -> list[str]:
    """The lines of --verdicts, none without it; refuses a line that is no verdict."""
    checks: list[str] = [] if name is None else _file_lines(name, "--verdicts")
    for k, line in enumerate(checks, 1):
        if not VERDICT_RE.fullmatch(line):
            raise core.model.LedgerError(
                f"--verdicts line {k}, {line!r}: want supported, too strong: WHY, or "
                "wrong: WHY"
            )
    return checks


# ---- what rk stage-result refuses ---------------------------------------------------


def _check_request(a: argparse.Namespace) -> None:
    """Refuses a command line that asks for nothing, or for a why and an origin
    without --afterwards."""
    if (a.why is not None or a.from_) and not a.afterwards:
        raise core.model.LedgerError(
            "--why and --from: a stage gets them at stage-open and keeps them; "
            # opened by an older kit
            "a stage that opened without a why takes it with --afterwards (rk "
            f"stage-result {a.id} --afterwards --why TEXT --from D-n)"
        )
    if a.file is None and a.verdicts is None and not (a.turns or a.why or a.from_):
        raise core.model.LedgerError(
            "stage-result needs --file DRAFT, --verdicts FILE or --turns ID[,ID...]"
        )


def _check_takes(repo: Path, e: core.model.Entry, a: argparse.Namespace) -> None:
    """Refuses what stage `e` does not take while it is open, or closed."""
    if e.status not in ("open", "done"):
        raise core.model.LedgerError(f"{e.id} is {e.status}: it has no result")
    if e.status == "done" and not a.afterwards:
        raise core.model.LedgerError(
            f"{e.id} is closed: --afterwards writes what it lacks"
        )
    if e.status == "open" and a.afterwards and (
        a.file is not None or a.verdicts is not None or a.turns
    ):
        raise core.model.LedgerError(
            f"{e.id} is open: it takes --file, --verdicts and --turns without "
            "--afterwards, which here takes --why and --from only"
        )
    if a.afterwards:
        _check_afterwards(repo, e, a)


def _check_afterwards(repo: Path, e: core.model.Entry, a: argparse.Namespace) -> None:
    """What --afterwards still writes (T-508, D-644): what the stage lacks, in any
    order. A checked result, one from before the close, and a why, origin or turns
    that are there stay."""
    beside: str = f"rk set {e.id} --correction TEXT puts a line beside it"
    for flag, given, key in (
        ("--why", a.why is not None, "why"),
        ("--from", a.from_, "why_from"),
        ("--turns", a.turns, "turns"),
    ):
        if given and e.extra.get(key):
            raise core.model.LedgerError(
                f"{flag}: {e.id} has this already and keeps it; {beside}"
            )
    if a.file is None and a.verdicts is None:
        return
    if not core.stage.result_gap(e):
        raise core.model.LedgerError(
            f"the result of {e.id} is checked and stays; {beside}"
        )
    if a.file is not None and _draft_closed(repo, e):
        raise core.model.LedgerError(
            f"the result of {e.id} is from before the close; {beside}"
        )


def _draft_closed(repo: Path, e: core.model.Entry) -> bool:
    """Whether the draft of stage `e` is older than its close: it stays as it is."""
    events: stage_ops.record.Events = core.store.read_events(repo)
    upto: stage_ops.record.Events = stage_ops.record._until_close(events, e.id)
    return bool(upto and e.extra.get("result")) and not any(
        ev.get("id") == e.id and stage_ops.record.fields_of(ev).get("result")
        for _, ev in events[len(upto):]
    )


# ---- the fields that rk stage-result stores -----------------------------------------


def _origin_fields(
    state: core.model.State, e: core.model.Entry, a: argparse.Namespace
) -> dict[str, object]:
    """--why and --from, for a stage that opened without them."""
    f: dict[str, object] = {}
    if a.why is not None:
        f.update(why=ledger.inputs._one_line(a.why, "--why"), why_by="afterwards")
    if a.from_:
        ids: list[str] = stage_ops.record._from_ids(state, a.from_, e)
        f.update(why_from=", ".join(ids), links=core.model._union(e.links, ids))
    return f


def _draft_fields(
    e: core.model.Entry, draft: list[str], who: str, others: dict[str, object]
) -> dict[str, object]:
    """--file: the draft by `who`, without a check; `others`: what the same event sets
    beside it."""
    f: dict[str, object] = {
        "result": "\n".join(draft), "result_by": who, "result_check": "", "check_by": ""
    }
    # its text, author and time: the same words on another computer may name
    # other entries, so they are another draft
    key: str = core.model.line_key(
        core.model.make_event(who, "set", e.id, {**others, **f})
    )
    return {**f, "result_key": key[:ledger.constants.ON_HEX]}


def _verdict_fields(
    state: core.model.State, e: core.model.Entry, checks: list[str], who: str
) -> dict[str, object]:
    """--verdicts: one line per sentence of the result of `e`, not by its author. A
    sentence without a record, or with one that does not exist, is unsupported,
    whatever the check says."""
    said: Sentences = core.stage.sentences(e)
    n: int = len(said)
    if not n:
        raise core.model.LedgerError(
            f"--verdicts: {e.id} has no result yet (--file DRAFT)"
        )
    if who.lower() == str(e.extra.get("result_by", "")).lower():
        raise core.model.LedgerError(
            f"--verdicts: {who} wrote the result of {e.id}; an agent that did not do "
            "the work checks it (--who NAME)"
        )
    if len(checks) != n:
        raise core.model.LedgerError(
            f"--verdicts: {len(checks)} line{'' if len(checks) == 1 else 's'} for "
            f"{n} sentence{'' if n == 1 else 's'}; want one line each"
        )
    bare: list[str] = [
        f"{k}. {text} ({lack})" for k, (text, ids, _) in enumerate(said, 1)
        if checks[k - 1] == "supported" and (lack := _no_record(state, ids))
    ]
    if bare:
        raise core.model.LedgerError(
            f"--verdicts: supported, but a record is missing: {'; '.join(bare)}; a new "
            "draft names the record or leaves the sentence out"
        )
    f: dict[str, object] = {
        "result_check": "\n".join(checks),
        "check_by": who,
        "check_key": e.extra.get("result_key", ""),
    }
    if e.extra.get("unchecked") and all(x == "supported" for x in checks):
        f["unchecked"] = ""  # closed without the check, which is there now
    return f


def _turns_field(state: core.model.State, given: list[str]) -> str:
    """--turns as the ledger holds it; refuses none and too many."""
    turns: list[str] = ledger.inputs._links(state, given, "--turns")
    if not 0 < len(turns) <= ledger.constants.TURNS_MAX:
        raise core.model.LedgerError(
            f"--turns names {len(turns)} entries: want at least one and at "
            f"most {ledger.constants.TURNS_MAX}"
        )
    return ", ".join(turns)


# ---- what rk stage-result prints ----------------------------------------------------


def _record_state(state: core.model.State, eid: str) -> str:
    """`T-5 done (ran the tests): title`: what the ledger says of a record now."""
    e: core.model.Entry | None = state.get(eid)
    if e is None:
        return f"{eid} unknown"
    more: str = core.status.proof(e)
    if e.status == "superseded":
        more = f"by {e.extra.get('superseded_by', '?')}"
    elif e.type == "decision" and e.status == "done":
        more = core.status.decision_state(state, e)
    tail: str = f" ({more})" if more else ""
    return f"{eid} {core.status.shown_status(state, e)}{tail}: {e.title}"


def _no_record(state: core.model.State, ids: list[str]) -> str:
    """Why no verdict makes a sentence with these `ids` supported, "" when one can."""
    gone: list[str] = [i for i in ids if i not in state]
    if gone:
        return f"{', '.join(gone)} {'does' if len(gone) == 1 else 'do'} not exist"
    return "" if ids else "no existing record at its end, as in (T-5, D-3)"


def _next_result(e: core.model.Entry, rest: str) -> str:
    """The next `rk stage-result` call for stage `e`, open or closed."""
    late: str = " --afterwards" if e.status == "done" else ""
    return f"rk stage-result {e.id}{late} {rest}"


def _say_result(state: core.model.State, e: core.model.Entry) -> None:
    """Prints the result of stage `e` with what the ledger says of each record: what
    the agent that checks it starts from."""
    said: Sentences = core.stage.sentences(e)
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


def _say_verdicts(repo: Path, e: core.model.Entry) -> None:
    """Prints every sentence with its verdict and records: whoever checked sees when
    the verdicts went to another draft than the one that was read."""
    said: Sentences = core.stage.sentences(e)
    n: int = sum(1 for _, _, v in said if v == "supported")
    print(f"checked {e.id}: {n} of {len(said)} sentences supported")
    for k, (text, ids, v) in enumerate(said, 1):
        print(f"{k}. {text}: {v}" + (f" ({', '.join(ids)})" if ids else ""))
    if n == len(said):
        return
    if _draft_closed(repo, e):
        print(
            "next: the draft is from before the close and stays; rk set "
            f"{e.id} --correction TEXT puts a line beside it"
        )
    else:
        print(f"next: correct the draft, then {_next_result(e, '--file DRAFT')}")


# ---- rk stage-result ----------------------------------------------------------------


def _cmd_stage_result(a: argparse.Namespace) -> int:
    """rk stage-result (T-508, D-637): stores the draft, the verdicts on it, the turning
    points; with --afterwards what a closed stage lacks, or the why of an open one."""
    repo: Path = ledger.inputs._repo(a)
    who: str = core.model._name(a.who, "--who")
    ledger.inputs._check_stages_allowed(repo)
    _check_request(a)
    draft: list[str] = _read_draft(a.file)
    checks: list[str] = _read_verdicts(a.verdicts)
    made: list[str] = []

    def build(state: core.model.State) -> list[dict[str, object]]:
        """The event that stores what was given."""
        e: core.model.Entry = state[core.model.resolve(state, a.id, stage=True)]
        _check_takes(repo, e, a)  # under append's lock
        f: dict[str, object] = _origin_fields(state, e, a)
        if draft:
            f.update(_draft_fields(e, draft, who, f))
        if a.verdicts is not None:
            f.update(_verdict_fields(state, e, checks, who))
        if a.turns:
            f["turns"] = _turns_field(state, a.turns)
        made.append(e.id)
        return [core.model.make_event(who, "set", e.id, f)]

    state: core.model.State = core.store.append(repo, build)
    e: core.model.Entry = state[made[0]]
    for key, given in (("why", a.why), ("why_from", a.from_), ("turns", a.turns)):
        if given:
            print(f"stored for {e.id}: {key}: {e.extra[key]}")
    if draft:
        _say_result(state, e)
    if a.verdicts is not None:
        _say_verdicts(repo, e)
    return 0


# ---- what stands in the way of a close ----------------------------------------------


def _stage_checks(repo: Path, ref: str, local: bool, hard_only: bool = False) -> None:
    """The doctor checks of one open stage, before it is closed: prints what
    they find; refuses (LedgerError) on a missing ref or stage folder.
    `local`: pm/ is local only (`_findings`). `hard_only`: the rerun under the
    lock (DB-21), silent unless it refuses."""
    raw: bytes = (repo / ledger.constants.LEDGER_REL).read_bytes()
    events: stage_ops.record.Events = core.store._parse(raw)
    state: core.model.State = core.model.fold(events)
    sid: str = core.model.resolve(state, ref, stage=True)
    if state[sid].status != "open":
        return  # refused later, with the reason
    found, notes = show.doctor._findings(repo, raw, events, state, sid, False, local)
    if not found or (hard_only and not any(h for h, _, _ in found)):
        return  # the git and pm notes alone are not worth a line (D-73)
    n_hard: int = show.doctor._print_findings(found, notes, f"checks {sid}")
    if n_hard:
        raise core.model.LedgerError(
            f"stage-close {sid} refused: {n_hard} HARD finding(s) above; a missing "
            "ref: restore the file or set <id> --ref-drop <path>; a missing stage "
            f"folder: restore {core.model._stage_dir(state[sid])}"
        )


def _task_problems(state: core.model.State, sid: str) -> list[str]:
    """The tasks of stage `sid` that are not finished, with the ways out."""
    busy: list[core.model.Entry] = sorted(
        (
            e for e in state.values()
            if e.type == "task" and e.stage == sid and core.model._is_open(e)
        ),
        key=lambda e: core.model._num(e.id),
    )
    if not busy:
        return []
    t: str = busy[0].id
    land: str = ""
    if any(e.status == "staged" for e in busy):
        land = "land the staged ones once merged (rk land T-<n>...), "
    return [
        ", ".join(f"{e.id} {e.status}" for e in busy)
        + f": {land}close, drop, shelve, re-stage (set {t} --stage S-<x>) or "
        f"defer them (add deferred ... --desc T --link {t}, then drop {t} "
        '--note "deferred as DF-<k>")'
    ]


def _result_problems(
    stage: core.model.Entry, stale: list[str], unchecked: str
) -> list[str]:
    """Why the result of `stage` does not let it close: it is missing, not checked, or
    `stale` (the sentences whose records changed since). `unchecked`, the reason to
    close without, is refused when nothing is wrong."""
    gap: str = core.stage.result_gap(stage)
    way: str = RESULT_STEPS.format(sid=stage.id)
    if stale:
        gap = f"has sentences whose records changed since the check: {'; '.join(stale)}"
        way = f"check it again: rk stage-result {stage.id} --verdicts FILE --who NAME"
    if gap and not unchecked:
        return [
            f"{stage.id} {gap} ({way}; --unchecked WHY closes without, and the stage "
            "then shows as not checked)"
        ]
    if unchecked and not gap:
        return [f"the result of {stage.id} is checked: leave --unchecked out"]
    return []


def _sign_off_problems(
    state: core.model.State, sid: str, sign: str, reopened: int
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
    d: core.model.Entry | None = state.get(sign)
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
    elif sid in core.model.then_ids(d):  # linked as the work that carries it out
        out.append(f"{sign} names {sid} in --then, so it does not sign it off; {fix}")
    elif sign in str(state[sid].extra.get("why_from", "")).split(", "):  # T-508
        out.append(f"{sign} is what {sid} was opened from, not its sign-off; {fix}")
    if reopened:
        out.append(
            f"{sign} was logged before {sid} was reopened (line {reopened}); a "
            f"reopened stage needs a new sign-off; {fix}"
        )
    return out


def _reopen_line(events: stage_ops.record.Events, sid: str, sign: str) -> int:
    """Line of the last reopen of stage `sid` (a set to open) after decision `sign`
    was logged; 0 if none. The stage-open of a planned stage (planned -> open) is no
    reopen."""
    line: int = 0
    was: object = None
    for n, ev in events:
        if ev.get("id") == sign and ev.get("ev") == "add":
            line = 0
        if ev.get("id") != sid:
            continue
        status: object = stage_ops.record.fields_of(ev).get("status")
        if ev.get("ev") == "set" and status == "open" and was != "planned":
            line = n
        was = status or was
    return line


# ---- events that may be decisions ---------------------------------------------------


def _named_by(state: core.model.State, e: core.model.Entry) -> list[str]:
    """The entries logged after `e` that link it (`state` is in the order they were
    added)."""
    ids: list[str] = list(state)
    return [i for i in ids[ids.index(e.id) + 1:] if e.id in state[i].links]


def event_candidates(state: core.model.State, sid: str) -> list[core.model.Entry]:
    """Events of stage `sid` that may be decisions (D-641): a later entry links
    them, or their title reads like a rule. In ledger order."""
    return [
        e for e in state.values()
        if e.type == "event" and e.stage == sid and e.status == "done"
        and (RULE_WORD_RE.search(e.title) or _named_by(state, e))
    ]


def _say_candidates(repo: Path, state: core.model.State, sid: str) -> None:
    """Prints the events that may be decisions, for the user to judge; nothing in a
    project with an event type of its own."""
    found: list[core.model.Entry] = event_candidates(state, sid)
    if not found or core.model.own_event(repo):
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


# ---- rk stage-close -----------------------------------------------------------------


def _lacks_record(repo: Path, st: core.model.Entry) -> bool:
    """Whether `st` is a closed stage without the record of its last close."""
    folder: Path | None = stage_ops.record._record_folder(repo, st)
    if st.status != "done" or folder is None:
        return False
    text: str | None = stage_ops.record._file_text(
        folder / ledger.constants.STAGE_RECORD
    )
    return not stage_ops.record._record_current(
        text, core.store.read_events(repo), st.id
    )


def _sign_off_id(state: core.model.State, given: str | None) -> str:
    """The id of the decision that --sign-off names, also by its label; a name that no
    entry has stays as given."""
    sign: str = given or ""
    if sign and sign not in state and core.model._matches(state, sign):
        return core.model.resolve(state, sign)
    return sign


def _close_fields(
    stage: core.model.Entry, sign: str, refs: list[str], unchecked: str, stale: bool
) -> dict[str, object]:
    """The fields that close `stage`; `stale`: its check no longer holds."""
    signed: list[str] = core.model._ids_of(stage.extra.get("signed_off"))
    f: dict[str, object] = {
        "status": "done",
        # no number in the note: it could move
        "note": ledger.inputs._note_plus(stage.note, "closed"),
        "signed_off": ", ".join(core.model._union(signed, [sign])),
        "links": core.model._union(stage.links, [sign]),
    }
    if "reason" in stage.extra:  # a reopen's why must not stand beside done
        f["reason"] = "closed"
    if unchecked:
        f["unchecked"] = unchecked
    if stale:  # --afterwards takes a new check
        f.update(result_check="", check_by="")
    if refs:
        f["refs"] = core.model._union(stage.refs, refs)
    return f


def _cmd_stage_close(a: argparse.Namespace) -> int:
    """rk stage-close: closes a stage that the user signed off and writes its record; a
    closed stage without the record of its last close only gets that."""
    repo: Path = ledger.inputs._repo(a)
    # a broken config: refused here, before anything is written
    local: bool = core.config.read_config(repo)["pm"] == "local"
    who: str = core.model._name(a.who, "--who")
    unchecked: str = ""
    if a.unchecked is not None:
        unchecked = ledger.inputs._one_line(a.unchecked, "--unchecked")
    refs: list[str] = git.files._check_refs(repo, a.ref)
    state: core.model.State = core.store.load(repo)
    st: core.model.Entry = state[core.model.resolve(state, a.id, stage=True)]
    if _lacks_record(repo, st):
        print(f"{st.id} is already closed; no ledger line written")
        print(stage_ops.record._write_stage_record(repo, st))
        return 0
    _stage_checks(repo, a.id, local)
    closed: list[tuple[str, str]] = []  # (the stage, its sign-off)

    def build(state: core.model.State) -> list[dict[str, object]]:
        """The event that closes the stage; refuses with all that stands in the way."""
        sid: str = core.model.resolve(state, a.id, stage=True)
        stage: core.model.Entry = state[sid]
        sign: str = _sign_off_id(state, a.sign_off)
        if stage.status != "open":  # the one reason: the rest would not apply
            raise core.model.LedgerError(
                f"stage-close {sid} refused: {sid} is {stage.status}, not open"
            )
        _stage_checks(repo, sid, local, hard_only=True)  # R5, DB-21: the lock's view
        events: stage_ops.record.Events = core.store.read_events(repo)
        stale: list[str] = []
        if not core.stage.result_gap(stage):
            stale = core.stage.changed_since_check(events, stage)
        problems: list[str] = [
            *_task_problems(state, sid),
            # T-508, D-639: before the sign-off on it
            *_result_problems(stage, stale, unchecked),
            *_sign_off_problems(state, sid, sign, _reopen_line(events, sid, sign)),
        ]
        if problems:
            raise core.model.LedgerError(
                f"stage-close {sid} refused: " + "; ".join(problems)
            )
        closed.append((sid, sign))
        event: dict[str, object] = core.model.make_event(
            who, "set", sid, _close_fields(stage, sign, refs, unchecked, bool(stale))
        )
        event["rules"] = core.config.rule_stamps(repo)
        return [event]

    state = core.store.append(repo, build)
    sid, sign = closed[0]
    print(f"closed {sid}: sign-off {sign}")
    print(stage_ops.record._write_stage_record(repo, state[sid]))
    _say_candidates(repo, state, sid)
    return 0


# ---- the options --------------------------------------------------------------------


def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk stage-close and stage-result."""
    p: argparse.ArgumentParser = commands.add_parser("stage-close", parents=[common])
    p.add_argument("id")
    p.add_argument("--sign-off", default=None)
    p.add_argument("--ref", action="append", default=[])
    p.add_argument(
        "--unchecked", default=None, metavar="WHY",
        help="close without a checked result: why; the stage shows as not checked",
    )
    p = commands.add_parser(
        "stage-result",
        parents=[common],
        description="The result of stage ID. --file stores the draft and prints what "
        "the ledger says of the records each sentence names; an agent that did not do "
        "the work reads this and writes the verdicts; stage-close needs every one "
        "`supported`. A closed stage takes what it lacks with --afterwards; an open "
        "one takes only a missing why and origin that way.",
    )
    p.add_argument("id")
    drafts = p.add_mutually_exclusive_group()
    drafts.add_argument(
        "--file", default=None, metavar="DRAFT",
        help=f"a text file: at most {ledger.constants.RESULT_MAX} lines, one "
        "sentence each, its records at the end, as in `... released (T-5, D-3)`; "
        "clears the verdicts",
    )
    drafts.add_argument(
        "--verdicts", default=None, metavar="FILE",
        help="a text file, one line per sentence: supported, too strong: WHY, or "
        "wrong: WHY; --who names who checked, not the author of the draft",
    )
    p.add_argument(
        "--turns", action="append", default=[], metavar="ID[,ID...]",
        help=f"the turning points of the stage, at most {ledger.constants.TURNS_MAX} "
        "(repeatable)",
    )
    p.add_argument(
        "--afterwards", action="store_true",
        help="stores what the stage lacks, in any order; a checked result, a why, an "
        "origin and turns that are there stay; an open stage takes only --why and "
        "--from this way; on a closed one --from also takes events",
    )
    p.add_argument(
        "--why", default=None, metavar="TEXT",
        help="with --afterwards: why the stage was opened, when nothing says so",
    )
    ledger.options.origin(p)

"""Start, close, drop, reopen, staged, land, set, supersede.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

from research_kit.scripts import ledger


def _cmd_start(a: argparse.Namespace) -> int:
    repo: Path = ledger.inputs._repo(a)
    who: str = ledger.model._name(a.who, "--who")
    owner: str | None = ledger.model._name(a.owner, "--owner") if a.owner else None
    if a.branch is not None and not ledger.constants.GITNAME_RE.match(a.branch):
        raise ledger.model.LedgerError(f"--branch {a.branch}: not a branch name")
    if a.desc is not None and not a.desc.strip():
        raise ledger.model.LedgerError(
            "--desc needs text: full sentences for a human reader"
        )
    desc: str = ledger.inputs._desc_of(
        a
    )  # T-422: start takes --desc; it replaces the desc
    out: list[str] = []

    def build(state: dict[str, ledger.model.Entry]) -> list[dict[str, object]]:
        out.clear()
        ids, bad = ledger.inputs._ids(state, a.ids)
        given: list[str] = [
            g for g, v in (("--branch", a.branch), ("--desc", desc)) if v
        ]
        bad += ledger.inputs._refusal(
            lambda: ledger.inputs._one_id(len(ids) + len(bad), given)
        )
        evs: list[dict[str, object] | None] = ledger.inputs._all_or_none(
            ids, lambda i: one(state, state[i]), bad
        )
        return [ev for ev in evs if ev is not None]

    def one(
        state: dict[str, ledger.model.Entry], e: ledger.model.Entry
    ) -> dict[str, object] | None:
        if e.type == "stage":
            raise ledger.model.LedgerError(
                f"{e.id} is a stage: stages are not started; it stays open "
                "until stage-close"
            )
        if e.status == "running":
            out.append(f"{e.id} already running")
            more: dict[str, object] = {}
            if a.branch is not None and a.branch != e.branch:
                more["branch"] = a.branch
                out[-1] += f"; branch {a.branch} recorded"
            if desc and desc != e.desc:
                more["desc"] = desc
                out[-1] += "; desc recorded"
            if owner is not None and owner != e.owner:
                out[-1] += (
                    f"; owner stays {e.owner} (rk set {e.id} --owner {owner} "
                    "changes it)"
                )
            return ledger.model.make_event(who, "set", e.id, more) if more else None
        if e.status not in ("open", "staged"):  # staged: more work, a fix round
            raise ledger.model.LedgerError(f"{e.id} is {e.status}: use reopen first")
        ledger.stages._check_stage_startable(
            state, e
        )  # first: its text names stage-open
        ledger.stages._check_stage_open(
            state, e.stage, e.type, "running",
            f"re-stage it first: set {e.id} --stage S-<x>",
        )
        f: dict[str, object] = {"status": "running"}
        if owner is not None:
            f["owner"] = owner
        if a.branch is not None:
            f["branch"] = a.branch
        if desc:
            f["desc"] = desc
        out.append(f"started {e.id}: {e.title}")
        return ledger.model.make_event(who, "set", e.id, f)

    ledger.store.append(repo, build)
    print("\n".join(out))
    if any(x.startswith("started ") for x in out):  # stderr: the receipts stay pinned
        print(
            "note: running ends with rk staged, then rk land (work on a branch), "
            "or rk close (landed, or no branch); staged and close need --desc",
            file=sys.stderr,
        )
    return 0


def _close_drop_reopen(a: argparse.Namespace) -> int:
    repo: Path = ledger.inputs._repo(a)
    who: str = ledger.model._name(a.who, "--who")
    note: str = ledger.inputs._need_note(a)
    a.ref = ledger.refs._check_refs(repo, a.ref)
    cmd: str = a.cmd
    desc: str = ledger.inputs._desc_of(a)
    checked: str = ledger.status._checked_of(a)
    new: str = {
        "close": "done", "drop": "dropped", "shelve": "shelved", "reopen": "open"
    }[cmd]
    ids: list[str] = []
    keeps: list[str] = []  # entries that keep their own desc (several ids)
    said: list[str] = []  # the claim of a reopened stage

    def build(state: dict[str, ledger.model.Entry]) -> list[dict[str, object]]:
        nonlocal desc
        ids[:], bad = ledger.inputs._ids(state, a.ids)
        n: int = len(ids) + len(bad)
        given: list[str] = [
            g for g, v in (("--desc", desc), ("--commit", getattr(a, "commit", [])))
            if v and cmd == "close"
        ]  # fmt: skip
        bad += ledger.inputs._refusal(lambda: ledger.inputs._one_id(n, given))
        if n > 1 and given:  # the entries are checked without what was refused
            desc = "-" if desc else ""  # (a stand-in: no "needs --desc" per entry)
            a.commit = []
        if n > 1 and cmd != "reopen":  # a bad --link: one line, not per id
            bad += ledger.inputs._refusal(lambda: ledger.inputs._links(state, a.link))
        reopened: list[ledger.model.Entry] = []  # stages this call reopens
        evs: list[dict[str, object]] = ledger.inputs._all_or_none(
            ids, lambda i: one(state, state[i], reopened), bad
        )
        if reopened:  # R2: the session claims it (several: the last one named)
            evs += ledger.model._claim_event(who, state, reopened[-1].id, said)
        return evs

    def one(
        state: dict[str, ledger.model.Entry],
        e: ledger.model.Entry,
        reopened: list[ledger.model.Entry],
    ) -> dict[str, object]:
        if e.type == "stage" and cmd != "reopen" and e.status == "planned":
            raise ledger.model.LedgerError(
                f"{e.id} is a planned stage: use rk set {e.id} --status "
                "shelved|dropped --note ..."
            )
        if e.type == "stage" and cmd != "reopen" and e.status == "shelved":
            back: str = "" if ledger.model._imported(e) else " (or --status planned)"
            raise ledger.model.LedgerError(
                f"{e.id} is a shelved stage: use rk set {e.id} --status dropped "
                f"--note ...{back}"
            )
        if e.type == "stage" and cmd != "reopen":
            raise ledger.model.LedgerError(f"{e.id} is a stage: use stage-close")
        if e.type == "decision" and cmd != "drop":  # shelve: Q1, every type but this
            raise ledger.model.LedgerError(
                f"{e.id} is a decision; decisions are in force when logged: "
                "supersede or drop"
            )
        event: bool = e.type == "event" and not ledger.model.own_event(repo)
        if event and cmd != "drop":
            raise ledger.model.LedgerError(
                f"{e.id} is an event: it has happened, there is nothing to {cmd}; "
                f"rk drop {e.id} takes back one that was logged by mistake"
            )
        allowed: tuple[str, ...] = {
            "close": ledger.constants.OPEN_STATUSES,
            "drop": ledger.constants.OPEN_STATUSES + ("shelved",)
            + (("done",) if e.type == "decision" or event else ()),
            "shelve": ledger.constants.OPEN_STATUSES,
            "reopen": (
                ("done",) if e.type == "stage"
                else ("done", "dropped", "shelved", "staged", "running")  # DB-127
            ),
        }[cmd]
        if e.status not in allowed:
            how: str = ""
            if cmd == "reopen" and e.type == "stage" and not ledger.model._imported(e):
                how = {
                    "planned": f": rk stage-open {e.id}",
                    "shelved": f": rk set {e.id} --status planned, then rk "
                    f"stage-open {e.id}",
                }.get(e.status, "")
            raise ledger.model.LedgerError(
                f"cannot {cmd} {e.id}: it is {e.status}{how}"
            )
        stage_e: ledger.model.Entry | None = state.get(e.stage) if e.stage else None
        if cmd == "reopen" and not (  # DB-103 m4: its closed stage reopens here too
            stage_e is not None and stage_e.id in ids and stage_e.status == "done"
        ):
            both: str = (  # D-207: a closed stage reopens in the same call
                f", or reopen its stage with it: rk reopen {e.stage} {e.id}"
                if stage_e is not None and stage_e.type == "stage"
                and stage_e.status == "done" else ""
            )
            ledger.stages._check_stage_open(
                state, e.stage, e.type, "open",
                f"re-stage it first: set {e.id} --stage S-<x>{both}",
            )
        if cmd == "reopen" and e.type == "stage":
            if e.title in (".", "..") or not ledger.constants.NAME_RE.match(e.title):
                raise ledger.model.LedgerError(
                    f"cannot reopen {e.id}: its title '{e.title}' is no folder "
                    "name, so it can have no stage record (an imported stage); add "
                    "a new stage"
                )
            folder: Path | None = ledger.record._record_folder(repo, e)
            if folder is None or not folder.is_dir():
                raise ledger.model.LedgerError(
                    f"cannot reopen {e.id}: no folder {ledger.model._stage_dir(e)} (an "
                    "imported or folderless stage); restore it or add a new stage"
                )
            reopened.append(e)
        if cmd != "reopen" and not event:
            ledger.inputs._need_desc(cmd, e, desc)
        f: dict[str, object] = {
            "status": new,
            "note": ledger.inputs._note_plus(e.note, note),
            "reason": note,  # why it has this status now; the next one replaces it
        }
        if desc and len(ids) > 1 and e.desc:  # Q3: a shared desc fills, keeps
            if desc != e.desc:
                keeps.append(e.id)
        elif desc:
            f["desc"] = desc
        if cmd == "close":
            # also empty (`proof`); a staged entry keeps what staged stored
            f["checked"] = checked or (
                ledger.status.proof(e) if e.status == "staged" else ""
            )
            f.update(ledger.git.trace_fields(repo, state, e, a))  # --commit: its files
        if a.ref:
            f["refs"] = ledger.model._union(e.refs, a.ref)
        links: list[str] = ledger.inputs._links(
            state, [] if cmd == "reopen" else a.link
        )
        if links:
            f["links"] = ledger.model._union(e.links, links)
        if e.type == "stage":  # T-508: a reopened one needs a new check to close
            f.update({k: "" for k in ("result_check", "check_by", "unchecked")
                      if e.extra.get(k)})
        return ledger.model.make_event(who, "set", e.id, f)

    state: dict[str, ledger.model.Entry] = ledger.store.append(repo, build)
    verb: str = {
        "close": "closed", "drop": "dropped", "shelve": "shelved", "reopen": "reopened"
    }[cmd]
    for i in ids:
        print(
            f"{verb} {i}: {ledger.model._cut(note)}{ledger.add.in_stage(state[i])}"
            f"{ledger.status._unproved(state[i])}"
        )
    ledger.inputs._say(said)
    for i in keeps:
        print(f"note: {i} keeps its desc; rk set {i} --desc replaces it",
              file=sys.stderr)
    for i in ids if cmd == "close" else []:
        if not a.commit:  # close reads no branch: say so when one has work
            ledger.git._warn_unmerged(repo, state, state[i])
        ledger.git._warn_uncommitted(repo, state[i])
    return 0


def _bare_land(state: dict[str, ledger.model.Entry], sid: str) -> list[str]:
    """The staged entries a `land` without ids lands (D-240): those of stage
    `sid` (--stage), else of the stage the calling session claims, else of the
    single open stage. Without such a stage it refuses and lists every staged
    id per stage, unless nothing is staged (landed 0)."""
    staged: list[ledger.model.Entry] = sorted(
        (e for e in state.values() if e.status == "staged"), key=lambda x: x.lines[0]
    )
    scope: str = sid or ledger.inputs._default_stage(state, "task", False)
    if scope or not staged:
        return [e.id for e in staged if e.stage == scope]
    sess: str = ledger.model.session_id()
    who: str = (
        "this session claims no stage" if sess
        else f"no session id ({ledger.constants.SID_NAMES} unset)"
    )
    k: int = sum(1 for e in state.values() if e.type == "stage" and e.status == "open")
    opens: str = "no stage is open" if not k else f"{k} stages are open"
    by: dict[str, list[str]] = {}
    for e in staged:
        by.setdefault(e.stage, []).append(e.id)
    parts: str = "; ".join(
        f"{s or 'no stage'}: {', '.join(ids)}" for s, ids in by.items()
    )
    raise ledger.model.LedgerError(
        "a bare land lands the staged entries of this session's stage only: "
        f"{who} and {opens}; staged: {parts}; name them (rk land ID... --note T) "
        "or pass --stage S-<n>"
    )


def _cmd_staged_land(a: argparse.Namespace) -> int:
    """`staged ID...`: open or running -> staged (D-49/D-50, work done, not
    landed). `land [ID...] [--stage S]`: staged -> done, all staged entries or
    the named ones, within one stage with --stage (D-51). One locked write, one
    receipt line per entry; any refusal refuses the whole call."""
    repo: Path = ledger.inputs._repo(a)
    who: str = ledger.model._name(a.who, "--who")
    note: str = ledger.inputs._need_note(a)
    a.ref = ledger.refs._check_refs(repo, a.ref)
    staging: bool = a.cmd == "staged"
    desc: str = ledger.inputs._desc_of(a)
    checked: str = ledger.status._checked_of(a)
    ids: list[str] = []

    def build(state: dict[str, ledger.model.Entry]) -> list[dict[str, object]]:
        sid: str = ledger.model.resolve(state, a.stage, stage=True) if a.stage else ""
        named: list[str]
        named, bad = ledger.inputs._ids(state, a.ids)  # DB-102: every bad id is listed
        if not staging and not named and not bad:
            named = _bare_land(state, sid)

        def check(i: str) -> str:
            e: ledger.model.Entry = state[i]
            if staging and e.type == "stage":
                raise ledger.model.LedgerError(
                    f"{i} is a stage: a stage closes with stage-close"
                )
            if staging and e.type == "decision":
                raise ledger.model.LedgerError(
                    f"{i} is a decision: decisions are in force when logged"
                )
            if staging and e.status not in ("open", "running"):
                raise ledger.model.LedgerError(f"cannot stage {i}: it is {e.status}")
            if not staging and e.status != "staged":
                raise ledger.model.LedgerError(
                    f"cannot land {i}: it is {e.status}, not staged"
                )
            if not staging and sid and e.stage != sid:
                raise ledger.model.LedgerError(
                    f"cannot land {i}: it is in {e.stage or 'no stage'}, not {sid}"
                )
            if staging:  # D-32: no work in a planned or shelved stage
                st: ledger.model.Entry | None = state.get(e.stage) if e.stage else None
                if st is not None and st.status in ("planned", "shelved"):
                    way: str = (
                        f"rk stage-open {st.id}"
                        if st.status == "planned"
                        else f"re-stage it: rk set {i} --stage S-<x>"
                        if ledger.model._imported(st)
                        else f"rk set {st.id} --status planned, then rk stage-open "
                        f"{st.id}"
                    )
                    raise ledger.model.LedgerError(
                        f"cannot stage {i}: its stage {st.id} is {st.status} (work "
                        f"runs only in an open stage): {way}"
                    )
                ledger.stages._check_stage_open(
                    state, e.stage, e.type, "staged", "pick an open stage"
                )
            ledger.inputs._need_desc(a.cmd, e, desc)
            return i

        ledger.inputs._all_or_none(named, check, bad)
        if (a.branch or a.commit) and len(named) != 1:
            raise ledger.model.LedgerError(
                "--branch and --commit name the work of one entry: "
                f"{ledger.constants.ONCE}"
            )
        if desc and len(named) > 1 and any(not state[i].desc for i in named):
            # one text, not on several entries
            raise ledger.model.LedgerError(ledger.constants.ONE_ID["--desc"])
        ids[:] = named
        for i in named:
            if desc and state[i].desc and desc != state[i].desc:
                print(f"note: {i} keeps its desc; rk set {i} --desc replaces it",
                      file=sys.stderr)
        return [
            ledger.model.make_event(who, "set", i, {
                "status": "staged" if staging else "done",
                "note": ledger.inputs._note_plus(state[i].note, note),
                "reason": note,  # where the work sits / where it landed
                # also empty (`proof`); a landing keeps what staged stored
                "checked": checked
                or ("" if staging else ledger.status.proof(state[i])),
                # staged/land fill a missing desc; rk set --desc replaces one
                **({"desc": desc} if desc and not state[i].desc else {}),
                **ledger.git.trace_fields(repo, state, state[i], a),
                **(
                    {"refs": ledger.model._union(state[i].refs, a.ref)}
                    if a.ref
                    else {}
                ),
            })
            for i in named
        ]  # fmt: skip

    state: dict[str, ledger.model.Entry] = ledger.store.append(repo, build)
    verb: str = "staged" if staging else "landed"
    for i in ids:
        print(
            f"{verb} {i}: {ledger.model._cut(note)}{ledger.add.in_stage(state[i])}"
            f"{ledger.status._unproved(state[i])}"
        )
    if not ids:
        print(f"{verb} 0")
    return 0


def _stage_status(
    state: dict[str, ledger.model.Entry], e: ledger.model.Entry, status: str
) -> dict[str, object]:
    """The fields of `set S-n --status`: planned -> shelved, shelved -> planned
    (at the queue end, the old reason cleared), planned or shelved -> dropped (no
    open entry left in the stage). Anything else is refused with the command that
    does it; the caller adds the note as `reason`."""
    if e.type != "stage":
        raise ledger.model.LedgerError(
            f"--status {status}: set gives a status to a stage only; for {e.id} "
            "use start, staged, land, close, drop, shelve or reopen"
        )
    if status == "open":
        raise ledger.model.LedgerError(
            f"--status open: only stage-open opens: rk stage-open {e.id}"
        )
    if status == "done":
        raise ledger.model.LedgerError(
            f"--status done: a stage closes with its sign-off: use stage-close {e.id}"
        )
    if (e.status, status) not in (
        ("planned", "shelved"), ("shelved", "planned"),
        ("planned", "dropped"), ("shelved", "dropped"),
    ):
        raise ledger.model.LedgerError(
            f"cannot set {e.id} from {e.status} to {status}: set --status takes "
            "planned -> shelved, shelved -> planned, planned or shelved -> dropped"
        )
    if status == "planned" and ledger.model._imported(
        e
    ):  # Q5: a legacy path, no P- folder
        raise ledger.model.LedgerError(
            f"{e.id} is imported: it has no P- folder and is not planned again; "
            "drop it or plan a new stage"
        )
    if status == "dropped":
        busy: list[ledger.model.Entry] = sorted(
            (x for x in state.values() if x.stage == e.id and ledger.model._is_open(x)),
            key=lambda x: x.lines[0],
        )
        if busy:
            raise ledger.model.LedgerError(
                f"cannot drop {e.id}: entries of it are not closed: "
                + ", ".join(x.id for x in busy)
                + "; close, drop or re-stage each (set ID --stage S-x) first"
            )
    f: dict[str, object] = {"status": status}
    if status == "planned":
        f["queue"] = ledger.status._queue_end(state)
        f["reason"] = ""
    return f


def _check_retype(
    state: dict[str, ledger.model.Entry], e: ledger.model.Entry, to: str
) -> None:
    """Refuse `set --type` on an entry that is neither a decision nor an event, on a
    decision that rk itself or a reader looks for (a spec, a release, the sign-off or
    the origin of a stage, one end of a replacement), and on one that still has work
    to do."""
    if e.type not in ("decision", "event"):
        raise ledger.model.LedgerError(
            f"{e.id} is {ledger.model._a(e.type)}: --type makes a decision an event or "
            "an event a decision"
        )
    if e.type == to or to == "decision":
        return
    label: str = str(e.extra.get("legacy_id", ""))
    stages: list[ledger.model.Entry] = [x for x in state.values() if x.type == "stage"]
    signed: list[str] = [x.id for x in stages if ledger.record._signed_off(x, e)]
    opened: list[str] = [  # T-508
        x.id for x in stages if e.id in str(x.extra.get("why_from", "")).split(", ")
    ]
    why: list[str] = [
        text for text, holds in (
            (f"it has the label {label}", label.endswith("/SPEC")),
            (f"it marks milestone {e.extra.get('milestone')}",
             e.extra.get("milestone")),
            (f"it signed off {', '.join(signed)}", signed),
            (f"{', '.join(opened)} was opened from it", opened),
            (f"it supersedes {e.extra.get('supersedes')}", e.extra.get("supersedes")),
            (f"it was superseded by {e.extra.get('superseded_by')}",
             e.extra.get("superseded_by")),
        ) if holds
    ]
    if why:
        raise ledger.model.LedgerError(f"{e.id} stays a decision: {'; '.join(why)}")
    # an event has no state: forgotten there
    if ledger.status.decision_state(state, e) == "to do":
        now: dict[str, str] = {
            i: ledger.status.shown_status(state, state[i]) if i in state else "open"
            for i in ledger.model.then_ids(e)
        }
        left: list[str] = [
            f"{i} {s}"
            for i, s in now.items()
            if s in (*ledger.constants.OPEN_STATUSES, "planned")
        ]
        raise ledger.model.LedgerError(
            f"{e.id} has work to do: {', '.join(left) or e.extra['then']}; settle it "
            f"first (rk set {e.id} --then ...) or keep it a decision"
        )


def _cmd_set(a: argparse.Namespace) -> int:
    repo: Path = ledger.inputs._repo(a)
    who: str = ledger.model._name(a.who, "--who")
    title: str | None = None
    full: str = ""  # D-549: the uncut title, put at the top of the note
    if a.title is not None:
        title, full = ledger.inputs._cut_title(a.title)
    owner: str | None = (
        ledger.model._name(a.owner, "--owner") if a.owner is not None else None
    )
    label: str | None = (
        ledger.inputs._label(a.label, "--label") if a.label is not None else None
    )
    milestone: str | None = ledger.inputs._milestone(a.milestone)
    if not (
        title is not None
        or owner is not None
        or label is not None
        or a.stage is not None
        or a.note is not None
        or a.note_replace is not None
        or a.desc is not None
        or a.link
        or a.commit
        or a.commit_drop
        or a.ref
        or a.ref_drop
        or a.before is not None
        or a.after is not None
        or a.status is not None
        or a.pin is not None
        or milestone is not None
        or a.then
        or a.then_task
        or a.because is not None
        or a.rejected is not None
        or a.type is not None
        or a.correction is not None
    ):
        raise ledger.model.LedgerError(
            "nothing to set (give --title, --owner, --label, --stage, --status, "
            "--note, --note-replace, --desc, --link, --commit, --commit-drop, --ref, "
            "--ref-drop, --before, --after, --pin, --no-pin, --milestone, --type; on a "
            "decision --then, --then-task, --because or --rejected; on a stage "
            "--correction)"
        )
    if a.correction is not None:
        a.correction = ledger.inputs._one_line(a.correction, "--correction")
    own: str = ledger.model.own_event(repo) if a.type is not None else ""
    if own:
        raise ledger.model.LedgerError(
            f"--type: {own}, a type of this project; rk's own events, which --type "
            "is for, do not exist here"
        )
    if a.desc is not None and not a.desc.strip():
        raise ledger.model.LedgerError(
            "--desc needs text: full sentences for a human reader"
        )
    if a.desc is not None:
        ledger.inputs.no_placeholder(a.desc)
    if a.status in ("shelved", "dropped") and a.note is None:  # Q4
        raise ledger.model.LedgerError(
            f"--status {a.status} needs --note: why (it is stored as the reason)"
        )
    a.ref = ledger.refs._check_refs(repo, a.ref)
    a.ref_drop = ledger.refs._rel_refs(repo, a.ref_drop, "--ref-drop", strict=False)
    if a.note is not None and not a.note.strip():
        raise ledger.model.LedgerError(
            "--note adds a line to the note and needs text; "
            "--note-replace '' clears the note"
        )
    keys: dict[str, list[str]] = {}
    ids: list[str] = []

    def build(state: dict[str, ledger.model.Entry]) -> list[dict[str, object]]:
        nonlocal title, label
        ids[:], bad = ledger.inputs._ids(state, a.ids)
        n: int = len(ids) + len(bad)
        given: list[str] = [  # DB-92 Q2: --note, --ref, --link, --owner, --stage shared
            g for g, v in (
                ("--label", a.label), ("--title", a.title),
                ("--note-replace", a.note_replace), ("--status", a.status),
                ("--before", a.before), ("--after", a.after), ("--desc", a.desc),
                ("--then", a.then or None), ("--then-task", a.then_task or None),
                ("--because", a.because), ("--rejected", a.rejected),
                ("--type decision", True if a.type == "decision" else None),
                ("--correction", a.correction),
            ) if v is not None
        ] + (["--ref-drop"] if a.ref_drop else []) + (  # fmt: skip
            ["--commit"] if a.commit else []
        ) + (["--commit-drop"] if a.commit_drop else [])
        bad += ledger.inputs._refusal(lambda: ledger.inputs._one_id(n, given))
        if n > 1 and given:  # the entries are checked without what was refused
            title = label = None
            a.note_replace = a.status = a.before = a.after = a.desc = None
            a.because = a.rejected = a.type = a.correction = None
            a.then, a.then_task = [], []
            a.ref_drop = []
            a.commit, a.commit_drop = [], []
        if n > 1:  # a bad shared value: one line, not one per id
            bad += ledger.inputs._refusal(lambda: ledger.inputs._links(state, a.link))
            if a.stage is not None:
                bad += ledger.inputs._refusal(
                    lambda: ledger.model.resolve(state, a.stage, stage=True)
                )
        return [
            ev
            for evs in ledger.inputs._all_or_none(
                ids, lambda i: one(state, state[i]), bad
            )
            for ev in evs
        ]

    def one(
        state: dict[str, ledger.model.Entry], e: ledger.model.Entry
    ) -> list[dict[str, object]]:
        f: dict[str, object] = {}
        typ: str = e.type
        if a.type is not None:
            _check_retype(state, e, a.type)
            if a.type != typ:
                f["type"] = typ = a.type
        if a.status is not None:
            f.update(_stage_status(state, e, a.status))
            if a.note is not None:
                f["reason"] = a.note  # why it has this status now
        if a.before is not None or a.after is not None:
            if e.type != "stage" or e.status != "planned":
                what: str = e.status if e.type == "stage" else ledger.model._a(e.type)
                raise ledger.model.LedgerError(
                    f"{e.id} is {what}: --before/--after move a planned stage"
                )
            flag: str = "--before" if a.before is not None else "--after"
            ref: str = a.before if a.before is not None else a.after
            if ledger.model.resolve(state, ref, stage=True) == e.id:
                raise ledger.model.LedgerError(
                    f"{flag} {ref}: a stage cannot move relative to itself"
                )
            others: dict[str, ledger.model.Entry] = {
                k: v for k, v in state.items() if k != e.id
            }
            f["queue"] = ledger.status._queue_slot(others, a.before, a.after)
        if title is not None:
            if e.type == "stage" and not ledger.model._imported(e):
                raise ledger.model.LedgerError(
                    f"{e.id} is a stage: its title is its folder name "
                    f"({ledger.model._stage_dir(e)}) and gives its code; rename it "
                    f"with rk stage-rename {e.id} <kind>-<topic>"
                )
            f["title"] = title
        if owner is not None:
            f["owner"] = owner
        if label is not None:
            old: object = e.extra.get("legacy_id")
            if ledger.model._imported(e) and old not in (None, label):
                raise ledger.model.LedgerError(
                    f"{e.id} is imported with legacy id '{old}', its label and the "
                    "key that stops a second import of its row; it keeps it"
                )
            ledger.inputs._check_label(state, label, e.id)
            f["legacy_id"] = label
        if a.stage is not None:
            sid: str = ledger.model.resolve(state, a.stage, stage=True)
            if sid == e.id:  # bughunt L2
                raise ledger.model.LedgerError(
                    f"{e.id} cannot be in itself: --stage names {sid}"
                )
            if sid != e.stage:  # the same stage again: no event
                ledger.stages._check_stage_open(
                    state, sid, e.type, e.status, "pick an open stage"
                )
                f["stage"] = sid
        if a.note is not None:
            f["note"] = ledger.inputs._note_plus(e.note, a.note)
        elif a.note_replace is not None:
            f["note"] = a.note_replace
        if title is not None and (title != e.title or full):  # D-549, crit1 B1
            body: str = str(f.get("note", e.note))
            if a.note_replace is None:  # the old title's full text goes with it
                body = ledger.inputs._drop_head(body, e.title)
            headed: str = ledger.inputs._full_note(full, body) if full else body
            if headed != e.note:  # (the same long title again: unchanged)
                f["note"] = headed
        if a.desc is not None:
            f["desc"] = a.desc.strip()
        # T-222: written only when it changes the entry (unset pin = False)
        if a.pin is not None and e.extra.get("pin", False) is not a.pin:
            f["pin"] = a.pin
        if milestone is not None and e.extra.get("milestone") != milestone:
            f["milestone"] = milestone
        if a.correction is not None:  # T-508: beside why and result, only added to
            if e.type != "stage":
                raise ledger.model.LedgerError(
                    f"{e.id} is {ledger.model._a(e.type)}: --correction stands beside "
                    "the why and the result of a stage"
                )
            f["corrections"] = ledger.inputs._note_plus(
                str(e.extra.get("corrections", "")), a.correction
            )
        links: list[str] = ledger.inputs._links(state, a.link)
        if links:
            f["links"] = ledger.model._union(e.links, links)
        tasks: list[dict[str, object]] = []  # made by --then-task
        made: bool = f.get("type") == "decision"  # an event so far
        # D-636: replaces what is stored
        if ledger.decisions._check_decision(a, typ, e.id) or made:
            f.update(
                ledger.decisions._why_fields(a, "set --type decision" if made else "")
            )
            tasks = ledger.decisions._then_fields(state, who, a, e.id, f)
        if made and not (e.desc or f.get("desc")):
            raise ledger.model.LedgerError(ledger.constants.NO_DESC)
        if made and owner is None:  # an event has the default owner, or its logger
            raise ledger.model.LedgerError(
                "set --type decision needs --owner: whose decision it is, the user's "
                f"or an agent's ({e.id} is an event of {e.owner} so far)"
            )
        rest: ledger.model.Entry = e
        if a.commit_drop:  # T-555: before --commit, so that old goes and new comes
            less: dict[str, object] = _drop_fields(repo, e, a.commit_drop)
            f.update(less)
            rest = replace(e, extra=dict(e.extra))
            ledger.model._apply(rest, less, 0)
        if a.commit:  # T-422: the files of these commits, on any status
            if e.type == "stage":
                raise ledger.model.LedgerError(
                    f"{e.id} is a stage: a stage records no files"
                )
            f.update(ledger.git.trace_fields(repo, state, rest, a))
        if a.ref or a.ref_drop:
            # compared normalised: an old ref may be stored as typed (L1)
            mine: set[str] = {ledger.refs._norm_ref(r) for r in e.refs}
            unknown: list[str] = [r for r in a.ref_drop if r not in mine]
            if unknown:
                have: str = ", ".join(e.refs) or "none"
                raise ledger.model.LedgerError(
                    f"--ref-drop {', '.join(unknown)}: not a ref of {e.id} "
                    f"(refs: {have})"
                )
            kept: list[str] = [
                r for r in e.refs if ledger.refs._norm_ref(r) not in a.ref_drop
            ]
            f["refs"] = ledger.model._union(kept, a.ref)
        keys[e.id] = ["label" if k == "legacy_id" else k for k in f]
        return [ledger.model.make_event(who, "set", e.id, f), *tasks] if f else []

    state: dict[str, ledger.model.Entry] = ledger.store.append(repo, build)
    for i in ids:
        tail: str = ledger.add.in_stage(state[i])
        if "type" in keys[i]:  # named, so that the user can object at once
            by: str = f" of {state[i].owner}" if state[i].type == "decision" else ""
            tail = f" ({state[i].type}{by}, {ledger.model._stage_word(state[i])})"
        print(f"updated {i}: {', '.join(keys[i])}{tail}" if keys[i]
              else f"unchanged {i}{tail}")
        ledger.decisions._say_then(state, state[i], a)
        if full and title is not None and "title" in keys[i]:
            print(ledger.constants.TITLE_CUT)  # D-549
    folder: str = ledger.model._stage_dir(state[ids[0]])  # --status: one id
    if a.status == "dropped" and "/P-" in folder and (repo / folder).is_dir():
        print(f"folder {folder} is left: move it to pm/waste")  # the waste step
    return 0


def _cmd_supersede(a: argparse.Namespace) -> int:
    repo: Path = ledger.inputs._repo(a)
    who: str = ledger.model._name(a.who, "--who")
    title, full = ledger.inputs._cut_title(a.title)  # D-549
    if a.owner is None:
        raise ledger.model.LedgerError(
            "supersede needs --owner (who decided: user, lead or a teammate name)"
        )
    owner: str = ledger.model._name(a.owner, "--owner")
    if not ledger.inputs._desc_of(a):  # DB-106, D-162
        raise ledger.model.LedgerError(ledger.constants.NO_DESC)
    why_f: dict[str, object] = ledger.decisions._why_fields(a, "supersede")  # D-636
    a.ref = ledger.refs._check_refs(repo, a.ref)
    made: list[str] = []

    def build(state: dict[str, ledger.model.Entry]) -> list[dict[str, object]]:
        old: ledger.model.Entry = ledger.inputs._entry(state, a.id)
        if old.type != "decision":
            raise ledger.model.LedgerError(
                f"{old.id} is {ledger.model._a(old.type)}, not a decision"
            )
        if old.status != "done":
            raise ledger.model.LedgerError(f"{old.id} is {old.status}, not in force")
        links: list[str] = ledger.inputs._links(state, a.link)
        eid: str = ledger.model.next_id(
            state, ledger.constants.BUILTIN_TYPES["decision"]
        )
        f: dict[str, object] = {
            "type": "decision",
            "title": title,
            "status": "done",
            "owner": owner,
            "stage": ledger.inputs._default_stage(state, "decision", False),
            "note": ledger.inputs._full_note(full, a.note or "")
            if full
            else a.note or "",
            "desc": ledger.inputs._desc_of(a),
            "links": ledger.model._union([old.id], links),
            "refs": ledger.model._union([], a.ref),
            "supersedes": old.id,
            **why_f,
        }
        if a.pin or old.extra.get("pin") is True:  # T-222: inherits the pin
            f["pin"] = True
        tasks: list[dict[str, object]] = ledger.decisions._then_fields(
            state, who, a, eid, f
        )
        made.extend([eid, old.id])
        return [
            ledger.model.make_event(who, "add", eid, f),
            ledger.model.make_event(
                who, "set", old.id, {"status": "superseded", "superseded_by": eid}
            ),
            *tasks,
        ]

    state: dict[str, ledger.model.Entry] = ledger.store.append(repo, build)
    new: ledger.model.Entry = state[made[0]]
    print(
        f"logged {made[0]}: {title} (supersedes {made[1]}; "
        f"{ledger.model._stage_word(new)})"
    )
    ledger.decisions._say_then(state, new, a)
    if full:
        print(ledger.constants.TITLE_CUT)  # D-549
    ledger.decisions._note_replaces(state, new)
    return 0


def _same_commit(a: str, b: str) -> bool:
    """Two short forms of one hash: git shows more digits as a repo grows."""
    return a.startswith(b) or b.startswith(a)


def _drop_fields(
    repo: Path, e: ledger.model.Entry, given: list[str]
) -> dict[str, object]:
    """Event fields that take the commits `given` (hashes or their starts) out of `e`,
    with their files and fingerprints (`changes`). Git need not have them any more.
    A later rk staged, land or close may find one again: on the branch, or by a Task:
    line on the base."""
    out: list[str] = []
    unknown: list[str] = []
    for h in given:
        if not ledger.constants.HASH_RE.match(h):
            raise ledger.model.LedgerError(
                f"--commit-drop {h}: want a commit hash (4 to 40 hex digits)"
            )
        hits: list[str] = [c for c in e.commits if _same_commit(c, h.lower())]
        if not all(_same_commit(hits[0], c) for c in hits):
            raise ledger.model.LedgerError(
                f"--commit-drop {h}: names several commits of {e.id} "
                f"({', '.join(hits)}), give more digits"
            )
        out += hits
        unknown += [h] * (not hits)
    if unknown:
        raise ledger.model.LedgerError(
            f"--commit-drop {', '.join(unknown)}: not a commit of {e.id} "
            f"(commits: {', '.join(e.commits) or 'none'})"
        )
    f: dict[str, object] = {
        "commits": [c for c in e.commits if c not in out],
        "files": _files_without(repo, e, out),
    }
    marks: list[str] = [x for x in str(e.extra.get("changes", "")).split(", ") if x]
    left: list[str] = [
        x for x in marks if not any(_same_commit(x.partition(":")[0], c) for c in out)
    ]
    return {**f, "changes": ", ".join(left)} if left != marks else f


def _files_without(
    repo: Path, e: ledger.model.Entry, out: list[str]
) -> list[dict[str, object]]:
    """The files of `e` without what its commits `out` did. A row without a commit is of
    the whole branch (rk staged): then the files of all other commits are read again.
    When git no longer has one of these, the branch's rows stay, and stderr says so."""
    files: list[dict[str, object]] = [x for x in e.files if x["commit"] not in out]
    own: set[object] = {x["commit"] for x in e.files}
    if "" not in own or own.issuperset(out):
        return files
    kept: list[str] = [c for c in e.commits if c not in out]
    here: list[str] = [c for c in kept if ledger.git._short(repo, c)]
    lost: list[str] = [c for c in kept if c not in here and c not in own]
    if lost:
        print(
            f"warning: git does not have {', '.join(lost)}: the files that {e.id} has "
            f"from its branch stay, with what {', '.join(out)} did in them",
            file=sys.stderr,
        )
        return files
    rows: list[dict[str, object]] = ledger.git._trace_commits(repo, here, here)[0]
    merges: set[str] = {c for c in here if ledger.git._short(repo, f"{c}^2")}
    # a merge brought in what the other commits did (no file twice), or the base with
    # the files of other tasks (in no row of the entry so far)
    single: set[object] = {x["path"] for x in rows if x["commit"] not in merges}
    merged: set[object] = {
        x["path"] for x in files if not x["commit"] or x["commit"] in merges
    } - single
    return [
        *(x for x in files if x["commit"] and x["commit"] not in here),
        *(x for x in rows if x["commit"] not in merges or x["path"] in merged),
    ]

"""A stage is opened, claimed, renamed.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import itertools
import os
import string
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

from research_kit.scripts import ledger

STAGE_FORM: str = "NN[letter]-<kind>-<topic>, e.g. 03b-paper-scan"
PLAN_FORM: str = "<kind>-<topic>, e.g. paper-scan"


def _check_stage_open(
    state: dict[str, ledger.model.Entry],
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
    st: ledger.model.Entry | None = state.get(sid) if sid else None
    if st is not None and not imported and st.status == "dropped":
        raise ledger.model.LedgerError(f"{sid} is dropped and takes no entry: {fix}")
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
        if ledger.model._imported(st):  # an imported shelved stage is not planned again
            way = fix
        raise ledger.model.LedgerError(
            f"{sid} is {st.status}: a {status} {typ} cannot go into it (work runs "
            f"only in an open stage): close or shelve it first, or {way}"
        )
    if (
        typ in ("task", "stage")
        and st is not None
        and status in ledger.model.OPEN_STATUSES
        and st.status == "done"
    ):
        art: str = "an" if status == "open" else "a"
        raise ledger.model.LedgerError(
            f"{sid} is closed (done); {art} {status} {typ} cannot go into it: {fix}"
        )


def _check_stage_startable(
    state: dict[str, ledger.model.Entry], e: ledger.model.Entry
) -> None:
    """Refuse starting `e` (rk start, brief-check) while its stage is planned or
    shelved: work runs only in an open stage. An imported shelved stage cannot
    be planned again, so its text gives no way back."""
    st: ledger.model.Entry | None = state.get(e.stage) if e.stage else None
    if st is None or st.status not in ("planned", "shelved"):
        return
    if st.status == "planned":
        raise ledger.model.LedgerError(
            f"stage {st.id} is planned: rk stage-open {st.id} first"
        )
    way: str = (
        "" if ledger.model._imported(st)
        else f": rk set {st.id} --status planned, then rk stage-open {st.id}"
    )
    raise ledger.model.LedgerError(f"stage {st.id} is shelved{way}")


def _open_title(
    state: dict[str, ledger.model.Entry], topic: str, follows: str | None
) -> str:
    """The title of `add stage <kind>-<topic> --open`: the next NN, or with
    `follows` (a stage NN[letter]-...) its NN plus the next letter from b. A code
    that already names an entry (a label, an imported stage) is skipped."""
    codes: Iterator[str] = (
        f"{n:02d}" for n in itertools.count(ledger.model._max_nn(state) + 1)
    )
    if follows is not None:
        st: ledger.model.Entry = state[ledger.model.resolve(state, follows, stage=True)]
        if st.status == "planned":
            raise ledger.model.LedgerError(
                f"--follows {follows}: {st.id} ({st.title}) is planned and has no NN "
                "yet; follow an opened stage"
            )
        if st.status not in ("open", "done"):
            raise ledger.model.LedgerError(
                f"--follows {follows}: {st.id} ({st.title}) is {st.status}; follow an "
                "open or done stage"
            )
        if not ledger.model.STAGE_RE.match(st.title):
            raise ledger.model.LedgerError(
                f"--follows {follows}: {st.id} ({st.title}) has no NN title "
                f"({STAGE_FORM})"
            )
        nn: str = st.title.split("-", 1)[0].rstrip(string.ascii_lowercase)
        codes = iter([nn + c for c in string.ascii_lowercase[1:]])
    for code in codes:
        if not ledger.model._matches(state, code):
            return f"{code}-{topic}"
    raise ledger.model.LedgerError(
        f"--follows {follows}: the letters b to z are all taken"
    )


def _cmd_stage_open(a: argparse.Namespace) -> int:
    """Open planned stage S-n in one locked step: the next NN (a letter with
    --follows), its P- folder renamed to the NN folder, every ref under it
    rewritten; the rename is undone if anything fails before the ledger line is
    written, and kept if something fails after it."""
    repo: Path = ledger.inputs._repo(a)
    who: str = ledger.model._name(a.who, "--who")
    ledger.inputs._check_stages_allowed(repo)
    moves: list[tuple[Path, Path]] = []
    said: list[str] = []

    def build(state: dict[str, ledger.model.Entry]) -> list[dict[str, object]]:
        sid: str = ledger.model.resolve(state, a.id, stage=True)
        st: ledger.model.Entry = state[sid]
        if st.status != "planned":
            how: str = (
                f": rk set {sid} --status planned first"
                if st.status == "shelved" and not ledger.model._imported(st) else ""
            )
            raise ledger.model.LedgerError(
                f"{sid} is {st.status}: only a planned stage opens{how}"
            )
        kept: object = st.extra.get("follows")  # given at plan time
        follows: str | None = (
            a.follows if a.follows is not None
            else kept if isinstance(kept, str) else None
        )
        title: str = ledger.model._title(_open_title(state, st.title, follows))
        ledger.inputs._check_names(state, "stage", title, a)
        old: str = ledger.model._stage_dir(st)
        new: str = f"pm/stages/{title}/"
        refs, k = _folder_move_refs(repo, state, f"stage-open {sid}", old, new)
        ev: dict[str, object] = ledger.model.make_event(
            who, "set", sid,
            {"status": "open", "title": title, "refs": refs.pop(sid, st.refs),
             **ledger.record._opening(state, a, f"stage-open {sid}", st.links)},
        )  # fmt: skip
        ev["rules"] = ledger.rules.rule_stamps(repo)
        said[:] = [f"opened {sid}: {title}", f"folder {old} -> {new}"]
        said.append(f"refs: {k} rewritten")
        evs: list[dict[str, object]] = [ev] + [
            ledger.model.make_event(who, "set", i, {"refs": r}) for i, r in refs.items()
        ] + ledger.model._claim_event(who, state, sid, said)
        _rename_folder(repo, f"stage-open {sid}", old, new, moves)
        return evs

    ledger.refs._append_renaming(repo, build, moves)
    ledger.inputs._say(said)
    return 0


def _cmd_stage_claim(a: argparse.Namespace) -> int:
    """The calling session claims open stage S-n (R3): one claim line; it takes
    the stage over from another session and ends its own claim elsewhere."""
    repo: Path = ledger.inputs._repo(a)
    who: str = ledger.model._name(a.who, "--who")
    if not ledger.model.session_id():
        raise ledger.model.LedgerError(
            f"stage-claim {a.id}: "
            + ledger.model._no_sid("; run it from the session that takes the stage")
        )
    said: list[str] = []

    def build(state: dict[str, ledger.model.Entry]) -> list[dict[str, object]]:
        sid: str = ledger.model.resolve(state, a.id, stage=True)
        st: ledger.model.Entry = state[sid]
        if st.status != "open":
            how: str = f": rk stage-open {sid}" if st.status == "planned" else ""
            raise ledger.model.LedgerError(
                f"{sid} is {st.status}: only an open stage is claimed{how}"
            )
        if st.claim == ledger.model.session_id():
            said.append(f"{sid} is claimed by this session already")
            return []
        return ledger.model._claim_event(who, state, sid, said)

    ledger.store.append(repo, build)
    ledger.inputs._say(said)
    return 0


def _cmd_stage_unclaim(a: argparse.Namespace) -> int:
    """Any session frees open stage S-n (D-214..D-216): the set of reason and
    note, then a claim line with an empty session; the stage is plain open. A
    running task of the stage gets a warning line, never a refusal."""
    repo: Path = ledger.inputs._repo(a)
    who: str = ledger.model._name(a.who, "--who")
    note: str = ledger.inputs._need_note(a)
    said: list[str] = []
    warn: list[str] = []

    def build(state: dict[str, ledger.model.Entry]) -> list[dict[str, object]]:
        sid: str = ledger.model.resolve(state, a.id, stage=True)
        st: ledger.model.Entry = state[sid]
        if st.status != "open":
            raise ledger.model.LedgerError(
                f"{sid} is {st.status}: only an open stage is unclaimed"
            )
        if not st.claim:
            said[:] = [f"{sid} is not claimed"]
            return []
        said[:] = [
            f"unclaimed {sid} from session {ledger.model.sid_token(st.claim)}: "
            f"{ledger.model._cut(note)}"
        ]
        warn[:] = [
            f"warning: {x.id} running (owner {x.owner}): rk staged, shelve or close "
            f"{x.id}"
            for x in sorted(state.values(), key=lambda x: x.lines[0])
            if x.stage == sid and x.status == "running"
        ]
        return [
            ledger.model.make_event(
                who,
                "set",
                sid,
                {"note": ledger.inputs._note_plus(st.note, note), "reason": note},
            ),
            ledger.model.make_event(who, "claim", sid, {"session": ""}),
        ]

    ledger.store.append(repo, build)
    ledger.inputs._say(said)
    for line in warn:
        print(line, file=sys.stderr)
    return 0


def _folder_move_refs(
    repo: Path, state: dict[str, ledger.model.Entry], what: str, old: str, new: str
) -> tuple[dict[str, list[str]], int]:
    """Before stage folder `old` becomes `new` (`what`: the command and id, for
    the refusals): refuse a missing `old` or a `new` that is there (folders are
    never merged); then `_refs_moved` of the two."""
    if not (repo / old).is_dir():
        raise ledger.model.LedgerError(
            f"cannot {what}: no folder {old}; restore it first"
        )
    same: bool = (  # a case-only rename where the file system ignores case
        old.lower() == new.lower()
        and not os.path.islink(repo / new)
        and os.path.lexists(repo / new)
        and os.path.samefile(repo / old, repo / new)
    )
    if os.path.lexists(repo / new) and not same:
        raise ledger.model.LedgerError(
            f"cannot {what}: {new} is there already; folders are not merged: move "
            "it away first"
        )
    return ledger.refs._refs_moved(repo, state, old.rstrip("/"), new.rstrip("/"))


def _rename_folder(
    repo: Path, what: str, old: str, new: str, moves: list[tuple[Path, Path]]
) -> None:
    """The last step of a `build` under `_append_renaming`: rename `old` to `new`
    and list it in `moves`; nothing may fail in `build` after it."""
    try:
        os.rename(repo / old, repo / new)
    except OSError as err:
        raise ledger.model.LedgerError(
            f"cannot {what}: {old} -> {new}: {err.strerror}"
        ) from None
    moves.append((repo / old, repo / new))


def _renamed_title(e: ledger.model.Entry, topic: str) -> str:
    """Stage `e`'s title with its kind-topic part replaced by `topic`: the
    NN[letter]- prefix of an opened or done stage stays; a planned or shelved one
    (no NN; its P-<n> is in the folder name) is just `topic`."""
    if ledger.model.STAGE_RE.match(e.title):
        return f"{e.title.split('-', 1)[0]}-{topic}"
    return topic


def _cmd_stage_rename(a: argparse.Namespace) -> int:
    """Rename a stage's kind-topic in one locked step: the NN or P-<n> stays,
    the folder is renamed, every ref under it rewritten (as stage-open); a done
    stage needs --note and gets its record written again."""
    repo: Path = ledger.inputs._repo(a)
    who: str = ledger.model._name(a.who, "--who")
    if not ledger.model.PLAN_RE.match(a.topic):
        raise ledger.model.LedgerError(
            f"stage-rename {a.id} '{a.topic}': want {PLAN_FORM} (letters, digits, "
            "_ . - in the topic); the NN or P-<n> stays"
        )
    if a.note is not None and not a.note.strip():
        raise ledger.model.LedgerError("--note needs text")
    moves: list[tuple[Path, Path]] = []
    said: list[str] = []
    done: list[str] = []

    def build(state: dict[str, ledger.model.Entry]) -> list[dict[str, object]]:
        sid: str = ledger.model.resolve(state, a.id, stage=True)
        st: ledger.model.Entry = state[sid]
        if ledger.model._imported(st):
            raise ledger.model.LedgerError(
                f"{sid} is imported: its folder is a legacy path and keeps its name"
            )
        if st.status in ("dropped", "superseded"):
            raise ledger.model.LedgerError(
                f"{sid} is {st.status}: a dropped or superseded stage is not renamed"
            )
        if st.status == "done" and a.note is None:
            raise ledger.model.LedgerError(
                f"{sid} is done: renaming a closed stage needs --note: why (text "
                "outside the ledger keeps the old path)"
            )
        title: str = ledger.model._title(_renamed_title(st, a.topic))
        if title == st.title:
            raise ledger.model.LedgerError(
                f"{sid} is named {title} already: nothing to rename"
            )
        others: dict[str, ledger.model.Entry] = {
            k: v for k, v in state.items() if k != sid
        }
        ledger.inputs._check_names(
            others, "stage", title, a
        )  # its own code stays its own
        old: str = ledger.model._stage_dir(st)
        new: str = ledger.model._stage_dir(replace(st, title=title))
        refs, k = _folder_move_refs(repo, state, f"stage-rename {sid}", old, new)
        f: dict[str, object] = {"title": title, "refs": refs.pop(sid, st.refs)}
        if a.note is not None:
            f["note"] = ledger.inputs._note_plus(st.note, a.note)
        evs: list[dict[str, object]] = [ledger.model.make_event(who, "set", sid, f)] + [
            ledger.model.make_event(who, "set", i, {"refs": r}) for i, r in refs.items()
        ]
        _rename_folder(repo, f"stage-rename {sid}", old, new, moves)
        said[:] = [f"renamed {sid}: {st.title} -> {title}", f"folder {old} -> {new}"]
        said.append(f"refs: {k} rewritten")
        done[:] = [sid] if st.status == "done" else []
        return evs

    state: dict[str, ledger.model.Entry] = ledger.refs._append_renaming(
        repo, build, moves
    )
    print("\n".join(said))
    if done:  # its record is written again with the stage-close writer
        print(ledger.record._write_stage_record(repo, state[done[0]]))
    return 0

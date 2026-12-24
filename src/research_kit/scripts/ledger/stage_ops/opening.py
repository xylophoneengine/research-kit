"""A stage is opened, claimed, renamed.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import replace
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git, stage_ops


def _cmd_stage_open(a: argparse.Namespace) -> int:
    """Open planned stage S-n in one locked step: the next NN (a letter with
    --follows), its P- folder renamed to the NN folder, every ref under it
    rewritten; the rename is undone if anything fails before the ledger line is
    written, and kept if something fails after it."""
    repo: Path = ledger.inputs._repo(a)
    who: str = core.model._name(a.who, "--who")
    ledger.inputs._check_stages_allowed(repo)
    moves: list[tuple[Path, Path]] = []
    said: list[str] = []

    def build(state: dict[str, core.model.Entry]) -> list[dict[str, object]]:
        sid: str = core.model.resolve(state, a.id, stage=True)
        st: core.model.Entry = state[sid]
        if st.status != "planned":
            how: str = (
                f": rk set {sid} --status planned first"
                if st.status == "shelved" and not core.model._imported(st) else ""
            )
            raise core.model.LedgerError(
                f"{sid} is {st.status}: only a planned stage opens{how}"
            )
        kept: object = st.extra.get("follows")  # given at plan time
        follows: str | None = (
            a.follows if a.follows is not None
            else kept if isinstance(kept, str) else None
        )
        title: str = core.model._title(core.stage._open_title(state, st.title, follows))
        ledger.inputs._check_names(state, "stage", title, a)
        old: str = core.model._stage_dir(st)
        new: str = f"pm/stages/{title}/"
        refs, k = _folder_move_refs(repo, state, f"stage-open {sid}", old, new)
        ev: dict[str, object] = core.model.make_event(
            who, "set", sid,
            {"status": "open", "title": title, "refs": refs.pop(sid, st.refs),
             **stage_ops.record._opening(state, a, f"stage-open {sid}", st.links)},
        )  # fmt: skip
        ev["rules"] = core.config.rule_stamps(repo)
        said[:] = [f"opened {sid}: {title}", f"folder {old} -> {new}"]
        said.append(f"refs: {k} rewritten")
        evs: list[dict[str, object]] = [ev] + [
            core.model.make_event(who, "set", i, {"refs": r}) for i, r in refs.items()
        ] + core.model._claim_event(who, state, sid, said)
        _rename_folder(repo, f"stage-open {sid}", old, new, moves)
        return evs

    git.files._append_renaming(repo, build, moves)
    ledger.inputs._say(said)
    return 0


def _cmd_stage_claim(a: argparse.Namespace) -> int:
    """The calling session claims open stage S-n (R3): one claim line; it takes
    the stage over from another session and ends its own claim elsewhere."""
    repo: Path = ledger.inputs._repo(a)
    who: str = core.model._name(a.who, "--who")
    if not core.model.session_id():
        raise core.model.LedgerError(
            f"stage-claim {a.id}: "
            + core.model._no_sid("; run it from the session that takes the stage")
        )
    said: list[str] = []

    def build(state: dict[str, core.model.Entry]) -> list[dict[str, object]]:
        sid: str = core.model.resolve(state, a.id, stage=True)
        st: core.model.Entry = state[sid]
        if st.status != "open":
            how: str = f": rk stage-open {sid}" if st.status == "planned" else ""
            raise core.model.LedgerError(
                f"{sid} is {st.status}: only an open stage is claimed{how}"
            )
        if st.claim == core.model.session_id():
            said.append(f"{sid} is claimed by this session already")
            return []
        return core.model._claim_event(who, state, sid, said)

    core.store.append(repo, build)
    ledger.inputs._say(said)
    return 0


def _cmd_stage_unclaim(a: argparse.Namespace) -> int:
    """Any session frees open stage S-n (D-214..D-216): the set of reason and
    note, then a claim line with an empty session; the stage is plain open. A
    running task of the stage gets a warning line, never a refusal."""
    repo: Path = ledger.inputs._repo(a)
    who: str = core.model._name(a.who, "--who")
    note: str = ledger.inputs._need_note(a)
    said: list[str] = []
    warn: list[str] = []

    def build(state: dict[str, core.model.Entry]) -> list[dict[str, object]]:
        sid: str = core.model.resolve(state, a.id, stage=True)
        st: core.model.Entry = state[sid]
        if st.status != "open":
            raise core.model.LedgerError(
                f"{sid} is {st.status}: only an open stage is unclaimed"
            )
        if not st.claim:
            said[:] = [f"{sid} is not claimed"]
            return []
        said[:] = [
            f"unclaimed {sid} from session {core.model.sid_token(st.claim)}: "
            f"{core.model._cut(note)}"
        ]
        warn[:] = [
            f"warning: {x.id} running (owner {x.owner}): rk staged, shelve or close "
            f"{x.id}"
            for x in sorted(state.values(), key=lambda x: x.lines[0])
            if x.stage == sid and x.status == "running"
        ]
        return [
            core.model.make_event(
                who,
                "set",
                sid,
                {"note": ledger.inputs._note_plus(st.note, note), "reason": note},
            ),
            core.model.make_event(who, "claim", sid, {"session": ""}),
        ]

    core.store.append(repo, build)
    ledger.inputs._say(said)
    for line in warn:
        print(line, file=sys.stderr)
    return 0


def _folder_move_refs(
    repo: Path, state: dict[str, core.model.Entry], what: str, old: str, new: str
) -> tuple[dict[str, list[str]], int]:
    """Before stage folder `old` becomes `new` (`what`: the command and id, for
    the refusals): refuse a missing `old` or a `new` that is there (folders are
    never merged); then `_refs_moved` of the two."""
    if not (repo / old).is_dir():
        raise core.model.LedgerError(
            f"cannot {what}: no folder {old}; restore it first"
        )
    same: bool = (  # a case-only rename where the file system ignores case
        old.lower() == new.lower()
        and not os.path.islink(repo / new)
        and os.path.lexists(repo / new)
        and os.path.samefile(repo / old, repo / new)
    )
    if os.path.lexists(repo / new) and not same:
        raise core.model.LedgerError(
            f"cannot {what}: {new} is there already; folders are not merged: move "
            "it away first"
        )
    return git.files._refs_moved(repo, state, old.rstrip("/"), new.rstrip("/"))


def _rename_folder(
    repo: Path, what: str, old: str, new: str, moves: list[tuple[Path, Path]]
) -> None:
    """The last step of a `build` under `_append_renaming`: rename `old` to `new`
    and list it in `moves`; nothing may fail in `build` after it."""
    try:
        os.rename(repo / old, repo / new)
    except OSError as err:
        raise core.model.LedgerError(
            f"cannot {what}: {old} -> {new}: {err.strerror}"
        ) from None
    moves.append((repo / old, repo / new))


def _renamed_title(e: core.model.Entry, topic: str) -> str:
    """Stage `e`'s title with its kind-topic part replaced by `topic`: the
    NN[letter]- prefix of an opened or done stage stays; a planned or shelved one
    (no NN; its P-<n> is in the folder name) is just `topic`."""
    if ledger.constants.STAGE_RE.match(e.title):
        return f"{e.title.split('-', 1)[0]}-{topic}"
    return topic


def _cmd_stage_rename(a: argparse.Namespace) -> int:
    """Rename a stage's kind-topic in one locked step: the NN or P-<n> stays,
    the folder is renamed, every ref under it rewritten (as stage-open); a done
    stage needs --note and gets its record written again."""
    repo: Path = ledger.inputs._repo(a)
    who: str = core.model._name(a.who, "--who")
    if not ledger.constants.PLAN_RE.match(a.topic):
        raise core.model.LedgerError(
            f"stage-rename {a.id} '{a.topic}': want {ledger.constants.PLAN_FORM} "
            "(letters, digits, "
            "_ . - in the topic); the NN or P-<n> stays"
        )
    if a.note is not None and not a.note.strip():
        raise core.model.LedgerError("--note needs text")
    moves: list[tuple[Path, Path]] = []
    said: list[str] = []
    done: list[str] = []

    def build(state: dict[str, core.model.Entry]) -> list[dict[str, object]]:
        sid: str = core.model.resolve(state, a.id, stage=True)
        st: core.model.Entry = state[sid]
        if core.model._imported(st):
            raise core.model.LedgerError(
                f"{sid} is imported: its folder is a legacy path and keeps its name"
            )
        if st.status in ("dropped", "superseded"):
            raise core.model.LedgerError(
                f"{sid} is {st.status}: a dropped or superseded stage is not renamed"
            )
        if st.status == "done" and a.note is None:
            raise core.model.LedgerError(
                f"{sid} is done: renaming a closed stage needs --note: why (text "
                "outside the ledger keeps the old path)"
            )
        title: str = core.model._title(_renamed_title(st, a.topic))
        if title == st.title:
            raise core.model.LedgerError(
                f"{sid} is named {title} already: nothing to rename"
            )
        others: dict[str, core.model.Entry] = {
            k: v for k, v in state.items() if k != sid
        }
        ledger.inputs._check_names(
            others, "stage", title, a
        )  # its own code stays its own
        old: str = core.model._stage_dir(st)
        new: str = core.model._stage_dir(replace(st, title=title))
        refs, k = _folder_move_refs(repo, state, f"stage-rename {sid}", old, new)
        f: dict[str, object] = {"title": title, "refs": refs.pop(sid, st.refs)}
        if a.note is not None:
            f["note"] = ledger.inputs._note_plus(st.note, a.note)
        evs: list[dict[str, object]] = [core.model.make_event(who, "set", sid, f)] + [
            core.model.make_event(who, "set", i, {"refs": r}) for i, r in refs.items()
        ]
        _rename_folder(repo, f"stage-rename {sid}", old, new, moves)
        said[:] = [f"renamed {sid}: {st.title} -> {title}", f"folder {old} -> {new}"]
        said.append(f"refs: {k} rewritten")
        done[:] = [sid] if st.status == "done" else []
        return evs

    state: dict[str, core.model.Entry] = git.files._append_renaming(
        repo, build, moves
    )
    print("\n".join(said))
    if done:  # its record is written again with the stage-close writer
        print(stage_ops.record._write_stage_record(repo, state[done[0]]))
    return 0

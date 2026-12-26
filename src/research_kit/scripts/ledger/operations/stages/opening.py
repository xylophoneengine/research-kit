"""rk stage-open, stage-claim, stage-unclaim, stage-rename: a stage is opened, claimed,
renamed.

A part of the ledger store: __init__.py lists all of them.

A stage that opens or gets another name moves: its title, its folder and every ref below
the folder change in one locked step. The rename of the folder is undone if anything
fails before the ledger line is written, and kept if something fails after it.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, persistence, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import entries, stages
from research_kit.scripts.ledger.persistence import sqlite

# ---- the folder of a stage gets another name ----------------------------------------


def refs_moved(
    repo: Path, state: core.entry.State, old: str, new: str
) -> tuple[dict[str, list[str]], int]:
    """The new refs of each entry with a ref under folder `old` (moved to `new`),
    by id, and how many ref strings change."""
    out: dict[str, list[str]] = {}
    k: int = 0
    for eid, refs, hits in entries.reref.ref_moves(repo, state, old, new):
        out[eid] = refs
        k += len(hits)
    return out, k


def append_renaming(
    repo: Path,
    build: Callable[[core.entry.State], list[dict[str, object]]],
    moves: list[tuple[Path, Path]],
) -> core.entry.State:
    """`append`; the folder renames `build` made (it lists them in `moves`, as
    its last step) are undone, under the lock, when anything fails before the
    ledger lines are written. A failure after that keeps them: the ledger and
    the folder are both new, and the error goes on."""

    def undo() -> None:
        """Gives every folder its old name, the last one first."""
        for src, dst in reversed(moves):
            os.rename(dst, src)

    return persistence.writing.append(repo, build, undo)


def _folder_move_refs(
    repo: Path, state: core.entry.State, what: str, old: str, new: str
) -> tuple[dict[str, list[str]], int, str]:
    """The refs that change when stage folder `old` becomes `new`, by entry, how
    many (`refs_moved`), and the line that says what happens to the folder. Refuses a
    `new` that is there (folders are never merged) and a missing `old` that a ref
    names a file below; else a missing one held nothing (git keeps no empty folder).
    `what`: the command and id, for the refusals."""
    found: bool = (repo / old).is_dir()
    same: bool = (  # a case-only rename where the file system ignores case
        found
        and old.lower() == new.lower()
        and not os.path.islink(repo / new)
        and os.path.lexists(repo / new)
        and os.path.samefile(repo / old, repo / new)
    )
    if os.path.lexists(repo / new) and not same:
        raise ledger.errors.LedgerError(
            f"cannot {what}: {new} is there already; folders are not merged: move "
            "it away first"
        )
    refs, k = refs_moved(repo, state, old.rstrip("/"), new.rstrip("/"))
    if found:
        return refs, k, f"folder {old} -> {new}"
    if os.path.lexists(repo / old) or any(
        r.startswith(new) and r != new for moved in refs.values() for r in moved
    ):
        raise ledger.errors.LedgerError(
            f"cannot {what}: no folder {old}; restore it first"
        )
    return refs, k, f"folder {new} made anew: {old} was missing"


def _ref_events(who: str, refs: dict[str, list[str]]) -> list[dict[str, object]]:
    """The events that give each entry of `refs` its new refs."""
    return [
        project.session.make_event(who, "set", i, {"refs": r}) for i, r in refs.items()
    ]


def _rename_folder(
    repo: Path, what: str, old: str, new: str, moves: list[tuple[Path, Path]]
) -> None:
    """The last step of a `build` under `append_renaming`: rename `old` (made first
    when it is missing) to `new` and list it in `moves`; nothing may fail in `build`
    after it."""
    try:
        if not (repo / old).is_dir():
            for sub in entries.add.STAGE_DIRS:
                (repo / old / sub).mkdir(parents=True, exist_ok=True)
        os.rename(repo / old, repo / new)
    except OSError as err:
        raise ledger.errors.LedgerError(
            f"cannot {what}: {old} -> {new}: {err.strerror}"
        ) from None
    moves.append((repo / old, repo / new))


class FolderMove:
    """A stage that gets another folder: what becomes of its refs and of those of
    other entries, and the rename itself."""

    def __init__(
        self,
        repo: Path,
        state: core.entry.State,
        what: str,
        st: core.entry.Entry,
        new: str,
    ) -> None:
        """Stage `st` moves to the folder `new`; refuses as `_folder_move_refs`."""
        self.repo: Path = repo
        self.what: str = what
        self.old: str = entry_types.stage.stage_dir(st)
        self.new: str = new
        refs, k, folder = _folder_move_refs(repo, state, what, self.old, new)
        self.own: list[str] = refs.pop(st.id, st.refs)  # those of the stage itself
        self.refs: dict[str, list[str]] = refs
        self.said: list[str] = [folder, f"refs: {k} rewritten"]

    def events(
        self, who: str, first: dict[str, object]
    ) -> list[dict[str, object]]:
        """`first`, the stage's own event, then the new refs of the others."""
        return [first, *_ref_events(who, self.refs)]

    def rename(self, moves: list[tuple[Path, Path]]) -> None:
        """`_rename_folder`: the last step before the ledger line is written."""
        _rename_folder(self.repo, self.what, self.old, self.new, moves)


# ---- rk stage-open ------------------------------------------------------------------


def _check_planned(st: core.entry.Entry) -> None:
    """Refuses to open a stage that is not planned."""
    if st.status == "planned":
        return
    how: str = ""
    if st.status == "shelved" and not core.entry.is_imported(st):
        how = f": rk set {st.id} --status planned first"
    raise ledger.errors.LedgerError(
        f"{st.id} is {st.status}: only a planned stage opens{how}"
    )


def _numbered_title(
    state: core.entry.State, st: core.entry.Entry, follows: str | None
) -> str:
    """The title of planned stage `st` with the next number, or with a letter when it
    follows a stage: the one named now, else the one named when it was planned."""
    kept: object = st.extra.get("follows")
    if follows is None and isinstance(kept, str):
        follows = kept
    return entry_types.naming.valid_title(
        entry_types.stage.open_title(state, st.title, follows)
    )


class StageOpen:
    """One call of rk stage-open."""

    def __init__(self, a: argparse.Namespace) -> None:
        """Checks what needs no look at the ledger."""
        self.a: argparse.Namespace = a
        self.repo: Path = arguments.checks.repo_of(a)
        self.who: str = entry_types.naming.valid_name(a.who, "--who")
        arguments.checks.check_stages_allowed(self.repo)
        self.moves: list[tuple[Path, Path]] = []
        self.said: list[str] = []

    def events(self, state: core.entry.State) -> list[dict[str, object]]:
        """The events that open the stage; renames its folder."""
        sid: str = entry_types.naming.resolve(state, self.a.id, stage=True)
        st: core.entry.Entry = state[sid]
        what: str = f"stage-open {sid}"
        _check_planned(st)
        title: str = _numbered_title(state, st, self.a.follows)
        arguments.checks.check_names(state, "stage", title, self.a)
        move: FolderMove = FolderMove(
            self.repo, state, what, st, f"pm/stages/{title}/"
        )
        event: dict[str, object] = project.session.make_event(self.who, "set", sid, {
            "status": "open",
            "title": title,
            "refs": move.own,
            **stages.record.opening_fields(state, self.a, what, st.links),
        })
        event["rules"] = project.config.rule_stamps(self.repo)
        self.said.extend([f"opened {sid}: {title}", *move.said])
        events: list[dict[str, object]] = [
            *move.events(self.who, event),
            *entries.steps.claim_event(self.who, state, sid, self.said),
        ]
        move.rename(self.moves)
        return events

    def receipt(self, state: core.entry.State) -> None:
        """Prints what was done."""
        arguments.checks.say(self.said)


def cmd_stage_open(a: argparse.Namespace) -> int:
    """rk stage-open: planned stage S-n gets its number and is claimed; its P- folder
    gets the name with the number."""
    call: StageOpen = StageOpen(a)
    call.receipt(append_renaming(call.repo, call.events, call.moves))
    return 0


# ---- rk stage-claim, stage-unclaim --------------------------------------------------


class StageClaim:
    """One call of rk stage-claim."""

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses without a session id."""
        self.a: argparse.Namespace = a
        self.repo: Path = arguments.checks.repo_of(a)
        self.who: str = entry_types.naming.valid_name(a.who, "--who")
        if not project.session.session_id():
            raise ledger.errors.LedgerError(
                f"stage-claim {a.id}: "
                + project.session.no_sid(
                    "; run it from the session that takes the stage"
                )
            )
        self.said: list[str] = []

    def events(self, state: core.entry.State) -> list[dict[str, object]]:
        """The claim, no event when this session has it already."""
        sid: str = entry_types.naming.resolve(state, self.a.id, stage=True)
        st: core.entry.Entry = state[sid]
        if st.status != "open":
            how: str = f": rk stage-open {sid}" if st.status == "planned" else ""
            raise ledger.errors.LedgerError(
                f"{sid} is {st.status}: only an open stage is claimed{how}"
            )
        if st.claim == project.session.session_id():
            self.said.append(f"{sid} is claimed by this session already")
            return []
        return entries.steps.claim_event(self.who, state, sid, self.said)

    def receipt(self, state: core.entry.State) -> None:
        """Prints what was done."""
        arguments.checks.say(self.said)


def cmd_stage_claim(a: argparse.Namespace) -> int:
    """rk stage-claim: the calling session claims open stage S-n (R3), also from
    another session; its own claim elsewhere ends. Refuses without a session id."""
    call: StageClaim = StageClaim(a)
    call.receipt(persistence.writing.append(call.repo, call.events))
    return 0


def _running_tasks(state: core.entry.State, sid: str) -> list[str]:
    """A warning for each running entry of stage `sid`."""
    # leaves out finished entries: a running one is shown
    shown: core.entry.State = sqlite.book.some(state, sqlite.book.SHOWN)
    return [
        f"warning: {x.id} running (owner {x.owner}): rk staged, shelve or close {x.id}"
        for x in sorted(shown.values(), key=lambda x: x.lines[0])
        if x.stage == sid and x.status == "running"
    ]


class StageUnclaim:
    """One call of rk stage-unclaim."""

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses without --note."""
        self.a: argparse.Namespace = a
        self.repo: Path = arguments.checks.repo_of(a)
        self.who: str = entry_types.naming.valid_name(a.who, "--who")
        self.note: str = arguments.checks.need_note(a)
        self.said: list[str] = []
        self.warnings: list[str] = []

    def events(self, state: core.entry.State) -> list[dict[str, object]]:
        """The reason, then a claim by no session; no event when nobody has it."""
        sid: str = entry_types.naming.resolve(state, self.a.id, stage=True)
        st: core.entry.Entry = state[sid]
        if st.status != "open":
            raise ledger.errors.LedgerError(
                f"{sid} is {st.status}: only an open stage is unclaimed"
            )
        if not st.claim:
            self.said.append(f"{sid} is not claimed")
            return []
        self.said.append(
            f"unclaimed {sid} from session {core.entry.sid_token(st.claim)}: "
            f"{core.entry.cut_note(self.note)}"
        )
        self.warnings.extend(_running_tasks(state, sid))
        why: dict[str, object] = {
            "note": arguments.checks.note_plus(st.note, self.note), "reason": self.note
        }
        return [
            project.session.make_event(self.who, "set", sid, why),
            project.session.make_event(self.who, "claim", sid, {"session": ""}),
        ]

    def receipt(self, state: core.entry.State) -> None:
        """Prints what was done, the running tasks on stderr."""
        arguments.checks.say(self.said)
        for line in self.warnings:
            print(line, file=sys.stderr)


def cmd_stage_unclaim(a: argparse.Namespace) -> int:
    """rk stage-unclaim: any session frees open stage S-n (D-214..D-216), which is then
    plain open. A running task of it gets a warning, never a refusal."""
    call: StageUnclaim = StageUnclaim(a)
    call.receipt(persistence.writing.append(call.repo, call.events))
    return 0


# ---- rk stage-rename ----------------------------------------------------------------


def _renamed_title(e: core.entry.Entry, topic: str) -> str:
    """Stage `e`'s title with its kind-topic part replaced by `topic`: the
    NN[letter]- prefix of an opened or done stage stays; a planned or shelved one
    (no NN; its P-<n> is in the folder name) is just `topic`."""
    if ledger.constants.STAGE_RE.match(e.title):
        return f"{e.title.split('-', 1)[0]}-{topic}"
    return topic


def _check_renamable(st: core.entry.Entry, note: str | None) -> None:
    """Refuses a stage that keeps its name, and a closed one without a note."""
    if core.entry.is_imported(st):
        raise ledger.errors.LedgerError(
            f"{st.id} is imported: its folder is a legacy path and keeps its name"
        )
    if st.status in ("dropped", "superseded"):
        raise ledger.errors.LedgerError(
            f"{st.id} is {st.status}: a dropped or superseded stage is not renamed"
        )
    if st.status == "done" and note is None:
        raise ledger.errors.LedgerError(
            f"{st.id} is done: renaming a closed stage needs --note: why (text "
            "outside the ledger keeps the old path)"
        )


def _new_title(
    state: core.entry.State, st: core.entry.Entry, a: argparse.Namespace
) -> str:
    """The title that rk stage-rename gives stage `st`; refuses the one it has and one
    that names another entry."""
    title: str = entry_types.naming.valid_title(_renamed_title(st, a.topic))
    if title == st.title:
        raise ledger.errors.LedgerError(
            f"{st.id} is named {title} already: nothing to rename"
        )
    # without the stage itself: its own code stays its own
    # leaves out entries that no name of the title calls: `check_names` asks no more
    others: core.entry.State = {
        x.id: x
        for name in (title, title.split("-", 1)[0])
        for x in entry_types.naming.matches(state, name)
        if x.id != st.id
    }
    arguments.checks.check_names(others, "stage", title, a)
    return title


def _finish_rename(repo: Path, a: argparse.Namespace) -> bool:
    """Writes the record of a closed stage that has the new name already but not yet in
    its record: a rename that broke off after its ledger line."""
    state: core.entry.State = persistence.reading.load(repo)
    st: core.entry.Entry = state[entry_types.naming.resolve(state, a.id, stage=True)]
    if _renamed_title(st, a.topic) != st.title or not (
        stages.record.is_lacking(repo, st)
    ):
        return False
    print(f"{st.id} is named {st.title} already; no ledger line written")
    print(stages.record.write_stage_record(repo, st))
    return True


class StageRename:
    """One call of rk stage-rename."""

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses a topic or a note of the wrong form."""
        self.a: argparse.Namespace = a
        self.repo: Path = arguments.checks.repo_of(a)
        self.who: str = entry_types.naming.valid_name(a.who, "--who")
        if not ledger.constants.PLAN_RE.match(a.topic):
            raise ledger.errors.LedgerError(
                f"stage-rename {a.id} '{a.topic}': want {ledger.constants.PLAN_FORM} "
                "(letters, digits, _ . - in the topic); the NN or P-<n> stays"
            )
        if a.note is not None and not a.note.strip():
            raise ledger.errors.LedgerError("--note needs text")
        self.moves: list[tuple[Path, Path]] = []
        self.said: list[str] = []
        self.sid: str = ""  # the renamed stage

    def events(self, state: core.entry.State) -> list[dict[str, object]]:
        """The events that rename the stage; renames its folder."""
        sid: str = entry_types.naming.resolve(state, self.a.id, stage=True)
        st: core.entry.Entry = state[sid]
        what: str = f"stage-rename {sid}"
        _check_renamable(st, self.a.note)
        title: str = _new_title(state, st, self.a)
        new: str = entry_types.stage.stage_dir(replace(st, title=title))
        move: FolderMove = FolderMove(self.repo, state, what, st, new)
        f: dict[str, object] = {"title": title, "refs": move.own}
        if self.a.note is not None:
            f["note"] = arguments.checks.note_plus(st.note, self.a.note)
        events: list[dict[str, object]] = move.events(
            self.who, project.session.make_event(self.who, "set", sid, f)
        )
        move.rename(self.moves)
        self.sid = sid
        self.said.extend([f"renamed {sid}: {st.title} -> {title}", *move.said])
        return events

    def receipt(self, state: core.entry.State) -> None:
        """Prints what was done; a closed stage gets its record written again."""
        print("\n".join(self.said))
        st: core.entry.Entry = state[self.sid]
        if st.status == "done":
            print(stages.record.write_stage_record(self.repo, st))


def cmd_stage_rename(a: argparse.Namespace) -> int:
    """rk stage-rename: another kind-topic for a stage, whose NN or P-<n> stays; a done
    stage needs --note and gets its record written again."""
    call: StageRename = StageRename(a)
    if _finish_rename(call.repo, a):
        return 0
    call.receipt(append_renaming(call.repo, call.events, call.moves))
    return 0


# ---- the options --------------------------------------------------------------------


def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk stage-open, stage-claim and stage-unclaim."""
    p: argparse.ArgumentParser = commands.add_parser("stage-open", parents=[common])
    p.add_argument("id")
    p.add_argument("--follows", default=None)
    arguments.options.opening(p)
    p.set_defaults(imported=False, legacy_id=None)  # for check_names
    commands.add_parser(
        "stage-claim",
        parents=[common],
        description=f"The calling session ({ledger.constants.SID_NAMES}) claims open "
        "stage ID, also one another session claims; its claim on another stage ends.",
    ).add_argument("id")
    p = commands.add_parser(
        "stage-unclaim",
        parents=[common],
        description="Any session frees open stage ID (a pause): plain open, no "
        "session; a running task of it is named, not refused.",
    )
    p.add_argument("id")
    p.add_argument(
        "--note", default=None,
        help="required: why; added to the note and stored as the stage's `reason`",
    )


def rename_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk stage-rename."""
    p: argparse.ArgumentParser = commands.add_parser("stage-rename", parents=[common])
    p.add_argument("id")
    p.add_argument("topic")
    p.add_argument("--note", default=None, help="why; a done stage needs it")
    p.set_defaults(imported=False, legacy_id=None)  # for check_names

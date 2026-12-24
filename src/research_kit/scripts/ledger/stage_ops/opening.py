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
from dataclasses import replace
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git, stage_ops

# ---- the folder of a stage gets another name ----------------------------------------


def _folder_move_refs(
    repo: Path, state: core.model.State, what: str, old: str, new: str
) -> tuple[dict[str, list[str]], int]:
    """The refs that change when stage folder `old` becomes `new`, by entry, and how
    many (`refs_moved`). Refuses a missing `old` or a `new` that is there (folders are
    never merged); `what`: the command and id, for the refusals."""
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
    return git.files.refs_moved(repo, state, old.rstrip("/"), new.rstrip("/"))


def _ref_events(who: str, refs: dict[str, list[str]]) -> list[dict[str, object]]:
    """The events that give each entry of `refs` its new refs."""
    return [core.model.make_event(who, "set", i, {"refs": r}) for i, r in refs.items()]


def _rename_folder(
    repo: Path, what: str, old: str, new: str, moves: list[tuple[Path, Path]]
) -> None:
    """The last step of a `build` under `append_renaming`: rename `old` to `new`
    and list it in `moves`; nothing may fail in `build` after it."""
    try:
        os.rename(repo / old, repo / new)
    except OSError as err:
        raise core.model.LedgerError(
            f"cannot {what}: {old} -> {new}: {err.strerror}"
        ) from None
    moves.append((repo / old, repo / new))


# ---- rk stage-open ------------------------------------------------------------------


def _check_planned(st: core.model.Entry) -> None:
    """Refuses to open a stage that is not planned."""
    if st.status == "planned":
        return
    how: str = ""
    if st.status == "shelved" and not core.model.is_imported(st):
        how = f": rk set {st.id} --status planned first"
    raise core.model.LedgerError(
        f"{st.id} is {st.status}: only a planned stage opens{how}"
    )


def _numbered_title(
    state: core.model.State, st: core.model.Entry, follows: str | None
) -> str:
    """The title of planned stage `st` with the next number, or with a letter when it
    follows a stage: the one named now, else the one named when it was planned."""
    kept: object = st.extra.get("follows")
    if follows is None and isinstance(kept, str):
        follows = kept
    return core.model.valid_title(core.stage.open_title(state, st.title, follows))


def cmd_stage_open(a: argparse.Namespace) -> int:
    """rk stage-open: planned stage S-n gets its number and is claimed; its P- folder
    gets the name with the number."""
    repo: Path = ledger.inputs.repo_of(a)
    who: str = core.model.valid_name(a.who, "--who")
    ledger.inputs.check_stages_allowed(repo)
    moves: list[tuple[Path, Path]] = []
    said: list[str] = []

    def build(state: core.model.State) -> list[dict[str, object]]:
        """The events that open the stage; renames its folder."""
        sid: str = core.model.resolve(state, a.id, stage=True)
        st: core.model.Entry = state[sid]
        what: str = f"stage-open {sid}"
        _check_planned(st)
        title: str = _numbered_title(state, st, a.follows)
        ledger.inputs.check_names(state, "stage", title, a)
        old: str = core.model.stage_dir(st)
        new: str = f"pm/stages/{title}/"
        refs, k = _folder_move_refs(repo, state, what, old, new)
        event: dict[str, object] = core.model.make_event(who, "set", sid, {
            "status": "open",
            "title": title,
            "refs": refs.pop(sid, st.refs),
            **stage_ops.record.opening_fields(state, a, what, st.links),
        })
        event["rules"] = core.config.rule_stamps(repo)
        said.extend([
            f"opened {sid}: {title}", f"folder {old} -> {new}", f"refs: {k} rewritten"
        ])
        events: list[dict[str, object]] = [
            event,
            *_ref_events(who, refs),
            *core.model.claim_event(who, state, sid, said),
        ]
        _rename_folder(repo, what, old, new, moves)
        return events

    git.files.append_renaming(repo, build, moves)
    ledger.inputs.say(said)
    return 0


# ---- rk stage-claim, stage-unclaim --------------------------------------------------


def cmd_stage_claim(a: argparse.Namespace) -> int:
    """rk stage-claim: the calling session claims open stage S-n (R3), also from
    another session; its own claim elsewhere ends. Refuses without a session id."""
    repo: Path = ledger.inputs.repo_of(a)
    who: str = core.model.valid_name(a.who, "--who")
    if not core.model.session_id():
        raise core.model.LedgerError(
            f"stage-claim {a.id}: "
            + core.model.no_sid("; run it from the session that takes the stage")
        )
    said: list[str] = []

    def build(state: core.model.State) -> list[dict[str, object]]:
        """The claim, no event when this session has it already."""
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
        return core.model.claim_event(who, state, sid, said)

    core.store.append(repo, build)
    ledger.inputs.say(said)
    return 0


def _running_tasks(state: core.model.State, sid: str) -> list[str]:
    """A warning for each running entry of stage `sid`."""
    return [
        f"warning: {x.id} running (owner {x.owner}): rk staged, shelve or close {x.id}"
        for x in sorted(state.values(), key=lambda x: x.lines[0])
        if x.stage == sid and x.status == "running"
    ]


def cmd_stage_unclaim(a: argparse.Namespace) -> int:
    """rk stage-unclaim: any session frees open stage S-n (D-214..D-216), which is then
    plain open. A running task of it gets a warning, never a refusal."""
    repo: Path = ledger.inputs.repo_of(a)
    who: str = core.model.valid_name(a.who, "--who")
    note: str = ledger.inputs.need_note(a)
    said: list[str] = []
    warnings: list[str] = []

    def build(state: core.model.State) -> list[dict[str, object]]:
        """The reason, then a claim by no session; no event when nobody has it."""
        sid: str = core.model.resolve(state, a.id, stage=True)
        st: core.model.Entry = state[sid]
        if st.status != "open":
            raise core.model.LedgerError(
                f"{sid} is {st.status}: only an open stage is unclaimed"
            )
        if not st.claim:
            said.append(f"{sid} is not claimed")
            return []
        said.append(
            f"unclaimed {sid} from session {core.model.sid_token(st.claim)}: "
            f"{core.model.cut_note(note)}"
        )
        warnings.extend(_running_tasks(state, sid))
        why: dict[str, object] = {
            "note": ledger.inputs.note_plus(st.note, note), "reason": note
        }
        return [
            core.model.make_event(who, "set", sid, why),
            core.model.make_event(who, "claim", sid, {"session": ""}),
        ]

    core.store.append(repo, build)
    ledger.inputs.say(said)
    for line in warnings:
        print(line, file=sys.stderr)
    return 0


# ---- rk stage-rename ----------------------------------------------------------------


def _renamed_title(e: core.model.Entry, topic: str) -> str:
    """Stage `e`'s title with its kind-topic part replaced by `topic`: the
    NN[letter]- prefix of an opened or done stage stays; a planned or shelved one
    (no NN; its P-<n> is in the folder name) is just `topic`."""
    if ledger.constants.STAGE_RE.match(e.title):
        return f"{e.title.split('-', 1)[0]}-{topic}"
    return topic


def _check_renamable(st: core.model.Entry, note: str | None) -> None:
    """Refuses a stage that keeps its name, and a closed one without a note."""
    if core.model.is_imported(st):
        raise core.model.LedgerError(
            f"{st.id} is imported: its folder is a legacy path and keeps its name"
        )
    if st.status in ("dropped", "superseded"):
        raise core.model.LedgerError(
            f"{st.id} is {st.status}: a dropped or superseded stage is not renamed"
        )
    if st.status == "done" and note is None:
        raise core.model.LedgerError(
            f"{st.id} is done: renaming a closed stage needs --note: why (text "
            "outside the ledger keeps the old path)"
        )


def _new_title(
    state: core.model.State, st: core.model.Entry, a: argparse.Namespace
) -> str:
    """The title that rk stage-rename gives stage `st`; refuses the one it has and one
    that names another entry."""
    title: str = core.model.valid_title(_renamed_title(st, a.topic))
    if title == st.title:
        raise core.model.LedgerError(
            f"{st.id} is named {title} already: nothing to rename"
        )
    # without the stage itself: its own code stays its own
    others: core.model.State = {k: v for k, v in state.items() if k != st.id}
    ledger.inputs.check_names(others, "stage", title, a)
    return title


def cmd_stage_rename(a: argparse.Namespace) -> int:
    """rk stage-rename: another kind-topic for a stage, whose NN or P-<n> stays; a done
    stage needs --note and gets its record written again."""
    repo: Path = ledger.inputs.repo_of(a)
    who: str = core.model.valid_name(a.who, "--who")
    if not ledger.constants.PLAN_RE.match(a.topic):
        raise core.model.LedgerError(
            f"stage-rename {a.id} '{a.topic}': want {ledger.constants.PLAN_FORM} "
            "(letters, digits, _ . - in the topic); the NN or P-<n> stays"
        )
    if a.note is not None and not a.note.strip():
        raise core.model.LedgerError("--note needs text")
    moves: list[tuple[Path, Path]] = []
    said: list[str] = []
    renamed: list[str] = []

    def build(state: core.model.State) -> list[dict[str, object]]:
        """The events that rename the stage; renames its folder."""
        sid: str = core.model.resolve(state, a.id, stage=True)
        st: core.model.Entry = state[sid]
        what: str = f"stage-rename {sid}"
        _check_renamable(st, a.note)
        title: str = _new_title(state, st, a)
        old: str = core.model.stage_dir(st)
        new: str = core.model.stage_dir(replace(st, title=title))
        refs, k = _folder_move_refs(repo, state, what, old, new)
        f: dict[str, object] = {"title": title, "refs": refs.pop(sid, st.refs)}
        if a.note is not None:
            f["note"] = ledger.inputs.note_plus(st.note, a.note)
        events: list[dict[str, object]] = [
            core.model.make_event(who, "set", sid, f), *_ref_events(who, refs)
        ]
        _rename_folder(repo, what, old, new, moves)
        renamed.append(sid)
        said.extend([
            f"renamed {sid}: {st.title} -> {title}", f"folder {old} -> {new}",
            f"refs: {k} rewritten",
        ])
        return events

    state: core.model.State = git.files.append_renaming(repo, build, moves)
    print("\n".join(said))
    st: core.model.Entry = state[renamed[0]]
    if st.status == "done":
        print(stage_ops.record.write_stage_record(repo, st))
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
    ledger.options.opening(p)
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
    p.add_argument("--note", default=None)
    p.set_defaults(imported=False, legacy_id=None)  # for check_names

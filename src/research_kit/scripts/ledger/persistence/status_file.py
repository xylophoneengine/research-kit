"""The overview in pm/STATUS.md: its text, and writing it."""

from __future__ import annotations

import sys
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import sqlite

RECENT_DECISIONS: int = 5

# the sections of STATUS.md for what is open, by type; one that the project declares
# itself comes after them
OPEN_SECTIONS: dict[str, str] = {
    "task": "Open tasks",
    "fetch": "Open fetches",
    "debt": "Open debt",
    "handoff": "Open handoffs",
    "deferred": "Deferred",
}


# ---- pm/STATUS.md -------------------------------------------------------------------
def render_status(state: core.entry.State, now: datetime) -> str:
    """The text of pm/STATUS.md at the time `now`; a section without a line is left
    out. `state` is the ledger as it is stored: with changes laid on top of the
    index LAST_DECISIONS would still name the five from before them."""

    def items(entries: Iterable[core.entry.Entry]) -> list[str]:
        """A line for each entry."""
        return [entry_types.status.item(e, now) for e in entries]

    # from the whole state: a decision that no longer counts is in no section
    again: list[str] = [
        entry_types.status.clip(
            f"- {i} {entry_types.basis.mark(state, state[i])}: {state[i].title}"
        )
        for i in entry_types.basis.check_again(state)
    ]
    # leaves out entries that are finished and no recent decision: no section has them
    state = sqlite.book.some(
        state, f"{sqlite.book.SHOWN} OR {sqlite.book.LAST_DECISIONS}"
    )
    open_: list[core.entry.Entry] = sorted(  # shown open: D-56
        (e for e in state.values() if entry_types.status.shown_open(state, e)),
        key=entry_types.status.sort_key,
    )
    rest: list[core.entry.Entry] = [e for e in open_ if e.type != "stage"]
    staged: list[core.entry.Entry] = [e for e in rest if e.status == "staged"]
    users: list[core.entry.Entry] = [
        e for e in rest if e.owner == "user" and e.status != "staged"
    ]
    others: list[core.entry.Entry] = [e for e in rest if e.owner != "user"]
    todo: list[core.entry.Entry] = [e for e in others if e.status == "open"]
    shelved: list[core.entry.Entry] = sorted(  # known, not planned now
        (
            e
            for e in state.values()
            if entry_types.status.shown_status(state, e) == "shelved"
        ),
        key=entry_types.status.sort_key,
    )
    declared: list[str] = sorted(
        {e.type for e in rest} - set(ledger.constants.BUILTIN_TYPES)
    )
    titles: dict[str, str] = {**OPEN_SECTIONS, **{t: f"Open {t}" for t in declared}}
    sections: list[tuple[str, list[str]]] = [
        (
            "Stages",
            [
                entry_types.status.stage_line(e, state, now)
                for e in open_
                if e.type == "stage"
            ],
        ),
        # D-49: work done, not on the base branch yet; the note says where
        (
            "Staged (done, not landed)",
            [entry_types.status.staged_item(e, now) for e in staged],
        ),
        ("Running", items(e for e in others if e.status == "running")),
        ("Needs you", [*again, *items(users)]),
        *((x, items(e for e in todo if e.type == typ)) for typ, x in titles.items()),
        ("Planned stages", _planned_items(state, now)),
        ("Shelved", items(shelved)),
        ("Recent decisions", _recent_decisions(state)),
    ]
    out: list[str] = [
        "# Status (generated)",
        "",
        f"Generated from {ledger.constants.LEDGER_REL} by rk.py at "
        f"{now.isoformat(timespec='seconds')}. "
        f"Do not edit: hand edits are blocked and overwritten. Open: {len(open_)}.",
    ]
    for title, lines in sections:
        if lines:
            out += ["", f"## {title}", *lines]
    return "\n".join(out) + "\n"


def _planned_items(state: core.entry.State, now: datetime) -> list[str]:
    """The planned stages in queue order, each with its entries shown planned (D-56)
    behind it."""
    fc: dict[str, str] = entry_types.stage.plan_forecast(state)
    out: list[str] = []
    for e in entry_types.stage.plan_queue(state):
        out.append(
            entry_types.status.clip(
                f"- {fc.get(e.id, '~?')} {e.id} {e.title} "
                f"(entries: {entry_types.status.open_entries(state, e)})"
            )
        )
        out += [
            entry_types.status.clip(f"  {entry_types.status.item(x, now)}")
            for x in sorted(state.values(), key=entry_types.status.sort_key)
            if x.stage == e.id
            and entry_types.status.shown_status(state, x) == "planned"
        ]
    return out


def _recent_decisions(state: core.entry.State) -> list[str]:
    """The last RECENT_DECISIONS decisions in force, the newest first: `state` is in
    the order they were added."""
    decs: list[core.entry.Entry] = [
        e for e in state.values() if e.type == "decision" and e.status == "done"
    ]
    return [
        entry_types.status.clip(f"- {e.id} ({e.owner}, {e.created[:10]}) {e.title}")
        for e in decs[::-1][:RECENT_DECISIONS]
    ]


def write_status(
    repo: Path, state: core.entry.State, after_write: bool = False
) -> None:
    """Regenerate STATUS.md, under the ledger's lock: else two rk at once take the
    half-written file from each other. `after_write`: lines were just written. Then a
    file error (a full disk; on Windows a STATUS.md that a sync client, an editor or
    a scanner keeps locked past replace_file's retries) is a warning on stderr, not an
    error: the ledger is right and `rk render` catches up (D-130)."""
    path: Path = repo / ledger.constants.STATUS_REL
    text: str = render_status(state, datetime.now().astimezone())
    try:
        project.place.write_replacing(path, text.encode("utf-8"))
    except OSError as err:
        if not after_write:
            raise
        why: str = f"could not be written ({err.strerror})"
        if ledger.constants.WINDOWS and isinstance(err, PermissionError):
            why = "is locked by another process"
        print(
            f"warning: ledger written, but {ledger.constants.STATUS_REL} {why} and was "
            "not refreshed; "
            "run rk render later",
            file=sys.stderr,
        )

"""rk pin and rk unpin: a pinned decision in force leads the brief.

A pin is a plain `set` event with the boolean field `pin`; `--correction` sets a second
one, which puts it on the list of the user's corrections
(core/entry_types/corrections.py).
`rk pin --suggest` only reads: it lists decisions worth a pin.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, persistence, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import entries


def pin_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk pin and rk unpin."""
    for name in ("pin", "unpin"):
        p: argparse.ArgumentParser = arguments.options.add_command(
            commands, common, name, "A pinned decision in force leads every session "
            "brief; written as a set event with the boolean field pin."
        )
        p.add_argument("ids", nargs="*", metavar="ID")
        p.add_argument("--note", default=None, metavar="WHY")
        if name == "pin":
            p.add_argument(
                "--suggest", action="store_true",
                help="list candidates (decisions others link or worded as a "
                "rule); writes nothing",
            )
            p.add_argument(
                "--correction",
                action="store_true",
                help="put a decision of the user on the list of corrections that every "
                "session starts with: title = the rule, desc = the plain way, because "
                f"= their words, {entry_types.corrections.ENTRY_MAX} characters "
                "together; rk "
                "unpin and rk supersede take it off",
            )


def _named_once(state: core.entry.State, refs: list[str]) -> list[str]:
    """The ids that `refs` name, each once; one unknown refuses them all, and the
    message names every unknown one."""
    ids: list[str] = []
    bad: list[str] = []
    for ref in refs:
        try:
            ids.append(entry_types.naming.resolve(state, ref))
        except ledger.errors.LedgerError as e:
            bad.append(str(e))
    if bad:
        raise ledger.errors.LedgerError("; ".join(bad) + "; nothing written")
    return list(dict.fromkeys(ids))


def _checked_who(a: argparse.Namespace) -> str:
    """Who pins or unpins; refuses a call without an ID, and a --note without text."""
    if not a.ids:
        raise ledger.errors.LedgerError(
            f"rk {a.cmd} needs an ID" + (
                "; rk pin --suggest lists candidates" if a.cmd == "pin" else "")
        )
    who: str = entry_types.naming.valid_name(a.who, "--who")
    if a.note is not None and not a.note.strip():
        raise ledger.errors.LedgerError(
            "--note needs text: why it is pinned or unpinned"
        )
    return who


def _check_in_force(state: core.entry.State, ids: list[str]) -> None:
    """Refuses the whole call when one of `ids` is a decision that no longer holds: only
    one in force leads the brief."""
    bad: list[str] = [
        why for i in ids if (why := entries.decisions.out_of_force(state, state[i]))
    ]
    if bad:
        raise ledger.errors.LedgerError("; ".join(bad) + "; nothing written")


def _check_corrections(state: core.entry.State, ids: list[str]) -> None:
    """Refuses the whole call when one of `ids` is no correction
    (core/entry_types/corrections.py
    says what one is), or when the list would get too long with them."""
    new: list[core.entry.Entry] = [
        state[i] for i in ids if not entry_types.corrections.listed(state[i])
    ]
    bad: list[str] = [why for e in new if (why := entry_types.corrections.unfit(e))]
    if bad:
        raise ledger.errors.LedgerError("; ".join(bad) + "; nothing written")
    full: str = entry_types.corrections.no_room(state, new)
    if full:
        raise ledger.errors.LedgerError(f"{full}. Nothing written")


def _check_unpin(
    state: core.entry.State, ids: list[str], note: str | None
) -> None:
    """Refuses to take a correction of the user off their list without a reason."""
    on: list[str] = [i for i in ids if entry_types.corrections.listed(state[i])]
    if on and note is None:
        raise ledger.errors.LedgerError(
            f"on the list of the user's corrections: {', '.join(on)}. Off it only with "
            'their yes: rk unpin D-<n> --note "<why>". Nothing written'
        )


def _unpinned(e: core.entry.Entry) -> list[str]:
    """The receipt for `e`, which was as given before its unpin."""
    said: list[str] = [f"unpinned {e.id}: {e.title}"]
    if entry_types.corrections.listed(e):
        said.append(entry_types.corrections.taken_off(e, f"rk pin {e.id} --correction"))
    return said


def _changes(e: core.entry.Entry, want: bool, mark: bool) -> dict[str, object]:
    """The fields that `e` needs to be pinned or not (`want`), and with `mark` to stand
    on the list of corrections; {} when it is so. A mark that outlived its pin (an older
    rk unpins without it) goes at the next plain pin."""
    fields: dict[str, bool] = {"pin": want}
    if mark or not entry_types.corrections.listed(e) or not want:
        fields[entry_types.corrections.FIELD] = mark
    return {k: v for k, v in fields.items() if bool(e.extra.get(k)) != v}


def cmd_pin(a: argparse.Namespace) -> int:
    """pin / unpin: one `set` event {"pin": true|false} per entry that changes, with
    --correction the mark of the list of corrections too; an unknown id refuses the
    whole call, an entry already in that state writes nothing."""
    repo: Path = arguments.checks.repo_of(a)
    who: str = _checked_who(a)
    want: bool = a.cmd == "pin"
    mark: bool = getattr(a, "correction", False)
    said: list[str] = []

    def events(state: core.entry.State) -> list[dict[str, object]]:
        """The events that pin or unpin what is not yet so; notes a line for each
        entry in `said`."""
        said.clear()
        made: list[dict[str, object]] = []
        ids: list[str] = _named_once(state, a.ids)
        if want:
            _check_in_force(state, ids)
        if mark:
            _check_corrections(state, ids)
        if not want:
            _check_unpin(state, ids, a.note)
        where: str = " as a correction" if mark else ""
        for eid in ids:
            e: core.entry.Entry = state[eid]
            f: dict[str, object] = _changes(e, want, mark)
            if not f:
                said.append(f"{eid} is {'already' if want else 'not'} pinned{where}")
                continue
            if a.note is not None:
                f["note"] = arguments.checks.note_plus(e.note, a.note.strip())
            made.append(project.session.make_event(who, "set", eid, f))
            said.extend(
                [f"pinned {eid}{where}: {e.title}"] if want else _unpinned(e)
            )
        return made

    persistence.writing.append(repo, events)
    for line in said:
        print(line)
    return 0

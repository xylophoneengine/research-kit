"""Which class does the work of which command, and its options."""

from __future__ import annotations

import argparse

from research_kit.scripts.ledger import arguments, core, persistence
from research_kit.scripts.ledger.operations import entries

# ---- the commands -------------------------------------------------------------------
CHANGES: dict[str, type[entries.steps.Change]] = {
    "start": entries.changes.Start,
    "close": entries.changes.Close,
    "drop": entries.changes.Drop,
    "shelve": entries.changes.Shelve,
    "reopen": entries.changes.Reopen,
    "staged": entries.changes.Staged,
    "land": entries.changes.Land,
    "set": entries.setting.Set,
    "supersede": entries.changes.Supersede,
}


def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of all these commands."""
    for name in CHANGES:
        p: argparse.ArgumentParser = commands.add_parser(name, parents=[common])
        if name == "supersede":
            _supersede_options(p)
            continue
        p.add_argument("ids", nargs="*" if name == "land" else "+", metavar="ID")
        if name == "start":
            _start_options(p)
        elif name in ("staged", "land"):
            _deliver_options(p, name)
        elif name == "set":
            entries.setting.set_options(p)
        else:
            _settle_options(p, name)


def _start_options(p: argparse.ArgumentParser) -> None:
    """The options of rk start."""
    p.add_argument("--owner", default=None)
    p.add_argument(
        "--branch", default=None,
        help="the task branch, when it is not t/<ID>; staged and land read it",
    )
    p.add_argument("--desc", default=None, help=arguments.options.DESC_REPLACES)


def _settle_options(p: argparse.ArgumentParser, name: str) -> None:
    """The options of rk close, drop, shelve and reopen."""
    p.add_argument("--note", default=None, help=arguments.options.NOTE_REASON)
    p.add_argument("--ref", action="append", default=[])
    if name == "reopen":  # nothing ends: a --desc replaces the old one
        p.add_argument("--desc", default=None, help=arguments.options.DESC_REPLACES)
        return
    arguments.options.link(p)
    p.add_argument("--desc", default=None, help=arguments.options.DESC_NEEDED)
    if name == "close":
        _work_options(p)


def _work_options(p: argparse.ArgumentParser) -> None:
    """Which commits hold the work, and how we know it worked."""
    p.add_argument(
        "--commit", action="append", default=[], help=arguments.options.COMMIT
    )
    p.add_argument(
        "--checked", default=None, metavar="TEXT", help=arguments.options.CHECKED
    )


def _deliver_options(p: argparse.ArgumentParser, name: str) -> None:
    """The options of rk staged and land."""
    p.add_argument(
        "--note", default=None,
        help="required: where the work sits (staged) or landed (land); "
        "added to the note and stored as `reason`",
    )
    p.add_argument(
        "--desc", default=None,
        help=arguments.options.DESC_NEEDED + "; stored only on an entry that has none",
    )
    p.add_argument(
        "--branch", default=None,
        help="read the files from this branch, not the recorded one or t/<ID>",
    )
    p.add_argument(
        "--base", default=None,
        help="diff against this branch (default: pm/config.json `base`, else main)",
    )
    _work_options(p)
    p.add_argument("--ref", action="append", default=[])
    if name == "land":
        p.add_argument("--stage", default=None, help="only this stage's")


def _supersede_options(p: argparse.ArgumentParser) -> None:
    """The options of rk supersede."""
    p.add_argument("id")
    p.add_argument("title")
    p.add_argument("--owner", default=None)
    p.add_argument("--note", default="")
    p.add_argument("--desc", default="", help=arguments.options.DESC_REQUIRED)
    arguments.options.link(p)
    p.add_argument("--ref", action="append", default=[])
    p.add_argument(
        "--pin",
        action="store_true",
        help=arguments.options.PIN + " (inherited from the old one)",
    )
    arguments.options.decision(p)


def run(a: argparse.Namespace) -> int:
    """The command `a.cmd`: changes all its entries in one write, or none; the debts
    that its tasks repair go with them."""
    change: entries.steps.Change = CHANGES[a.cmd](a)
    ended: list[str] = []

    def events(state: core.entry.State) -> list[core.entry.Fields]:
        """What the command writes into `state`, and the moves of the debts."""
        own: list[core.entry.Fields] = change.events(state)
        ended.extend(entries.repairs.ended(state, own))
        return change.debts.follow(state, own)

    state: core.entry.State = persistence.writing.append(change.repo, events)
    change.receipt(state)
    change.debts.warn()
    entries.repairs.ask_links(state, ended)
    return 0

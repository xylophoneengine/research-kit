"""The steps of every command that changes entries: `Change`.

The commands stand in changes.py, rk set in setting.py.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, entry_ops

Fields = dict[str, object]  # what an event sets, or the event itself

# ---- the steps of every command -----------------------------------------------------


class Change:
    """One call of a command that changes entries."""

    one_entry: tuple[str, ...] = ()  # options that set the own value of one entry

    def __init__(self, a: argparse.Namespace) -> None:
        """Checks the options, as far as that needs no look at the ledger."""
        self.a: argparse.Namespace = a  # as typed, never changed
        # what the entries get: the value a check gave back in place of the typed one,
        # and none for an option that was refused
        self.values: argparse.Namespace = argparse.Namespace(**vars(a))
        self.repo: Path = ledger.inputs.repo_of(a)
        self.who: str = core.model.valid_name(a.who, "--who")
        self.ids: list[str] = []  # the entries it changes
        self.said: list[str] = []  # lines for the receipt, found on the way
        # those that its tasks repair; the receipt names them behind each task
        self.debts: entry_ops.repairs.Debts = entry_ops.repairs.Debts(self.who)

    def events(self, state: core.model.State) -> list[Fields]:
        """The events of all entries, in the order they were named. One refusal refuses
        the call, with every other one listed beside it."""
        self.ids, bad = ledger.inputs.real_ids(state, self.a.ids)
        if len(self.ids) + len(bad) > 1:
            bad += self.check_several(state)
        changed: list[list[Fields]] = ledger.inputs.all_or_none(
            self.ids, lambda i: self.change(state, state[i]), bad
        )
        return [event for events in changed for event in events]

    def given(self, option: str) -> bool:
        """Whether the command has this option and it was used."""
        return getattr(self.a, option, None) not in (None, [])

    def own_values(self) -> list[str]:
        """The options used that go with one entry only, as they are typed."""
        return [f"--{o.replace('_', '-')}" for o in self.one_entry if self.given(o)]

    def check_several(self, state: core.model.State) -> list[str]:
        """The refusals of a call with several ids that are about no single entry. The
        entries are then checked without the options that were refused."""
        bad: list[str] = ledger.inputs.one_id(self.own_values())
        if bad:
            for o in self.one_entry:
                several: bool = isinstance(getattr(self.a, o), list)
                setattr(self.values, o, [] if several else None)
        if self.given("link"):  # a bad --link: one line, not one per id
            bad += ledger.inputs.refusal(
                lambda: ledger.inputs.real_links(state, self.a.link)
            )
        return bad

    def change(self, state: core.model.State, e: core.model.Entry) -> list[Fields]:
        """The events that change `e`; refuses an entry the command is not for."""
        raise NotImplementedError

    def event(self, e: core.model.Entry, f: Fields) -> Fields:
        """The event that sets `f` on `e`."""
        return core.model.make_event(self.who, "set", e.id, f)

    def receipt(self, state: core.model.State) -> None:
        """Prints what was done; `state` is the ledger after the write."""
        raise NotImplementedError


def check_desc(desc: str | None) -> None:
    """Refuses a --desc that was given without text."""
    if desc is not None and not desc.strip():
        raise core.model.LedgerError(
            "--desc needs text: full sentences for a human reader"
        )

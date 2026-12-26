"""What the rules ask of the entries without reading them all, in words.

A ledger that is read out of its index answers these questions itself. One that was
folded from the lines is a plain dict and answers none: then who asks takes all entries.
An answer may hold more entries than asked for, as one with unwritten changes gives
every changed entry, so who asks looks at each entry again.
"""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Iterable

from research_kit.scripts.ledger import core


class Answers(core.entry.State):
    """A ledger that can answer: each question gives the entries it is about."""

    @abstractmethod
    def stages(self, *statuses: str) -> core.entry.State:
        """The stages, only those of `statuses` when some are given."""

    @abstractmethod
    def pinned(self) -> core.entry.State:
        """The pinned entries."""

    @abstractmethod
    def named_like(self, ref: str) -> core.entry.State:
        """The entries with `ref` as a label, or as the title or code of a stage."""

    @abstractmethod
    def resting_on_given_up(self, finished: bool) -> core.entry.State:
        """What rests on something that was given up: the finished tasks, or else the
        decisions in force and the open tasks."""

    @abstractmethod
    def repairing(self, debts: Iterable[str] | None) -> core.entry.State:
        """The tasks that say they repair one of `debts`, or any debt for None."""

    @abstractmethod
    def top_number(self, prefix: str) -> int:
        """The highest number of an entry whose id has `prefix`, 0 without one."""

    @abstractmethod
    def id_of(self, uid: str) -> str:
        """The number that the entry with the lasting id `uid` has now; "" without
        one."""

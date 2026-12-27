"""Steps that bring an older ledger to the form of today.

  command            rk migrate, with the files and settings that go with it
  v0_3_9_to_v0_3_10  from one ledger file to one per week

A new form of the ledger is one folder more here and one line more in STEPS.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from research_kit.scripts import loader
from research_kit.scripts.ledger.persistence import importing, jsonl
from research_kit.scripts.migrations import v0_3_9_to_v0_3_10

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.migrations import command


__getattr__ = loader.parts(__name__)


class Step(NamedTuple):
    """What brings a ledger from one form to the next."""

    form: int  # that of the ledger before it; ledger.constants.WRITTEN_BY says whose
    run: Callable[[Path], list[str]]  # what it did, line by line


STEPS: tuple[Step, ...] = (
    # a lambda: every command loads this file, and only rk migrate the step
    Step(1, lambda repo: v0_3_9_to_v0_3_10.move.migrate(repo)),
)


def needed(repo: Path) -> list[Step]:
    """The steps that the ledger of `repo` still needs, in order. Refuses one with a
    higher form than this rk reads."""
    form: int | None = jsonl.weekly.form_of(repo)
    return [] if form is None else [x for x in STEPS if x.form >= form]


def migrate(repo: Path) -> list[str]:
    """`rk migrate`: the ledger in the form of today, whatever form it has and wherever
    a move was broken off; what was done, line by line."""
    v0_3_9_to_v0_3_10.move.refuse_link(repo)
    steps: list[Step] = needed(repo)
    said: list[str] = importing.copies.put_lost_marker(repo)
    for step in steps:
        said += step.run(repo)
    said = said or importing.copies.make_whole(repo)
    return said + v0_3_9_to_v0_3_10.side.clear_side(repo)

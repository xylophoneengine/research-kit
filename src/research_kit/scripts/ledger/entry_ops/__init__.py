"""The commands that write entries.
  add: rk add, a new entry; one class for each kind
  changes: start, close, drop, shelve, reopen, staged, land, supersede
  decisions: what follows from a decision
  importing: rk import, entries from files
  pins: rk pin, unpin
  repairs: which debts a task repairs, and how they move with it
  setting: rk set
  steps: the steps of a command that changes entries
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.entry_ops import (
        add,
        changes,
        decisions,
        importing,
        pins,
        repairs,
        setting,
        steps,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

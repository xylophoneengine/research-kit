"""The commands that write entries.
  add: rk add, a new entry; one class for each kind
  changes: start, close, drop, reopen, staged, land, set, supersede
  decisions: what follows from a decision
  importing: rk import, entries from files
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
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

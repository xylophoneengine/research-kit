"""What the ledger holds and how it is read and written.
  book: the entries of the ledger, fetched from the index one by one
  clashes: one number that two computers gave to two entries
  config: config, and the stamps of the rule files
  corrections: the list of the user's corrections that a session starts with
  merge: a second ledger file is joined, and what changed is told
  model: what an entry is, its events folded, how an id is found
  parts: the names and lines of a ledger kept as one file per week
  stage: what a stage is: when it opens, its reason and result
  status: the state of an entry as it is shown, the queue, pm/STATUS.md
  store: reading and writing the ledger file, its lock
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.core import (
        book,
        clashes,
        config,
        corrections,
        merge,
        model,
        parts,
        stage,
        status,
        store,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

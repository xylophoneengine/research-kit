"""Looking an entry up.
  commands: the lookup commands, their parser and `main`
  find: rk find, rk inforce
  focus: rk brief, rk focus, the anchor after a compaction
  hook_texts: what the hooks ask for: the session block, pointers, the stopped question
  index: the derived index in pm/.index
  lookup: what the commands and the hooks' texts share: a result line, claims
  partsindex: how the index is filled from a ledger kept as one file per week
  query: what is asked of the index: ranked search, a file, a session
  semantic: rk semantic: the setup of search by meaning
  upkeep: rk index
  vectors: search by meaning
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.search import (
        commands,
        find,
        focus,
        hook_texts,
        index,
        lookup,
        partsindex,
        query,
        semantic,
        upkeep,
        vectors,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

"""Looking an entry up.
  index: the derived index in pm/.index
  lookup: rk find, pin, pointers: the lookup
  semantic: rk semantic: the setup of search by meaning
  vectors: search by meaning
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.search import (
        index,
        lookup,
        semantic,
        vectors,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

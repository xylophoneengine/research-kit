"""The viewer in the browser.
  answers: what the viewer asks for, as data
  diff: what git shows of an entry
  entries: the list, one entry, the log: what the viewer reads of the index
  notes: the viewer's notes and the inbox
  running: the running viewers: who holds a port, their files, --status
  server: the server of the viewer, rk ui
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.viewer import (
        answers,
        diff,
        entries,
        notes,
        running,
        server,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

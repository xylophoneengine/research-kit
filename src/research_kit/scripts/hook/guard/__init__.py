"""The guard: what a tool call may do.
  calls: the guards of a tool call: shell line, patch, spawn, ledger files, briefs
  delete: the verdict on a shell line: deletes, lost work, ledger writes, a commit
  shell: a shell line read as the shell reads it: words, commands, wrappers, Python
      code; it judges nothing
  team: the rule for a teammate's shell line, and which commands only read
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.hook.guard import (
        calls,
        delete,
        shell,
        team,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

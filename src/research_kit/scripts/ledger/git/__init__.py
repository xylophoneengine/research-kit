"""Everything of the ledger that asks git or names files.
  commit_hook: git's commit-msg hook that adds the Task: line
  commits: which commits belong to which entry
  files: the files an entry names
  reading: everything that asks git
  teardown: the worktrees and branches of finished tasks
  trail: rk trail: what the trail lacks
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.git import (
        commit_hook,
        commits,
        files,
        reading,
        teardown,
        trail,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

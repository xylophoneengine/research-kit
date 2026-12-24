"""The kit's own files in a user's repo.
  files: reading and writing them: the appendix, its fields, the marked blocks
  setup: rk init, add-kind, upgrade
  sync: rk sync, global-rules
  tiers: the tiers of the team roles
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.kit import (
        files,
        setup,
        sync,
        tiers,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

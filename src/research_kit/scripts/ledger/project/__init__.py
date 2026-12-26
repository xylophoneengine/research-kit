"""The project around the ledger.

  place     where it lies, also from a worktree
  config    its settings, its own entry types
  session   which session is calling
  git_call  the one place that starts git
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.project import (
        config,
        git_call,
        place,
        session,
    )


__getattr__ = loader.parts(__name__)

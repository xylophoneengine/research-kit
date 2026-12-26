"""Which commit belongs to which entry.

  reading      asks git
  commits      commits and their entries
  old_numbers  numbers in old commits
  message      the text of a commit message
  commit_hook  git's hook for commits by hand
  trail        gaps between decision and commit
  teardown     removes finished worktrees
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.git import (
        commit_hook,
        commits,
        message,
        old_numbers,
        reading,
        teardown,
        trail,
    )


__getattr__ = loader.parts(__name__)

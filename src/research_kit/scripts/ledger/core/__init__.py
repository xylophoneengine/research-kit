"""What a change and an entry are, for any type (the meta-metamodel).

  change       one change: who, when, which entry, what
  entry        what all changes of an entry add up to
  numbers      the numbers a change names
  refs         how a file name in an entry is written
  entry_types  what a task, a decision, a debt, a stage are
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.core import (
        change,
        entry,
        entry_types,
        numbers,
        refs,
    )


__getattr__ = loader.parts(__name__)

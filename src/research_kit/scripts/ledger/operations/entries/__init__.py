"""The commands on entries.

  steps      the steps every change goes through
  add        rk add
  changes    rk start, close, staged, land ...
  commands   the options of those commands
  setting    rk set
  decisions  what follows from a decision
  repairs    which debts a task repairs
  pins       rk pin
  reref      rk reref
  importing  rk import
  notes      rk note, rk inbox
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.operations.entries import (
        add,
        changes,
        commands,
        decisions,
        importing,
        notes,
        pins,
        repairs,
        reref,
        setting,
        steps,
    )


__getattr__ = loader.parts(__name__)

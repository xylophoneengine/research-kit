"""The commands on entries.

  steps      the steps every change goes through
  add        rk add
  changes    rk start, close, staged, land ...
  commands   the options of those commands
  setting    rk set
  commit     rk commit
  decisions  what follows from a decision
  rests_on   --rests-on
  again      rk check-again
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
        again,
        changes,
        commands,
        commit,
        decisions,
        importing,
        notes,
        pins,
        repairs,
        reref,
        rests_on,
        setting,
        steps,
    )


__getattr__ = loader.parts(__name__)

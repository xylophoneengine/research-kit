"""From one ledger file to one file per week.

  move        rk migrate
  late        lines that arrive in the old form afterwards
  side        the folder it works in, clean-up
  old_ledger  reads the old file
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.migrations.v0_3_9_to_v0_3_10 import (
        late,
        move,
        old_ledger,
        side,
    )


__getattr__ = loader.parts(__name__)

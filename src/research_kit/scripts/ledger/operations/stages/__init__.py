"""The commands on stages.

  opening   rk stage-open, stage-claim
  record    why a stage opens, its record at the end
  closing   rk stage-close
  sessions  which chats belong to a stage
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.operations.stages import (
        closing,
        opening,
        record,
        sessions,
    )


__getattr__ = loader.parts(__name__)

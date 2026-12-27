"""The commands that change the ledger.

  entries  commands on entries
  stages   commands on stages
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.operations import (
        entries,
        stages,
    )


__getattr__ = loader.parts(__name__)

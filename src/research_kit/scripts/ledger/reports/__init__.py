"""Shows what is there.

  views   rk list, rk show
  doctor  rk doctor
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.reports import (
        doctor,
        views,
    )


__getattr__ = loader.parts(__name__)

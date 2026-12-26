"""Lines that another computer wrote.

  lines    takes over what is missing here
  copies   finds second copies of a file
  notices  what you have not been told yet
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.persistence.importing import (
        copies,
        lines,
        notices,
    )


__getattr__ = loader.parts(__name__)

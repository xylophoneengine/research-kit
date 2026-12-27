"""What was typed behind a command.

  request  what rk add was asked to write
  options  options that several commands share
  checks   is what was typed allowed?
  refs     may an entry name this file?
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.arguments import (
        checks,
        options,
        refs,
        request,
    )


__getattr__ = loader.parts(__name__)

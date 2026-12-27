"""Where something comes from, what came of it.

  shapes    the boxes the data comes in
  data      the project's story as data
  overview  the status page
  visits    when the user looked at it
  thread    from a decision to its proof
  way       rk trace
  text      printed for the terminal
  story     rk story
  page      as one page to save
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.trace import (
        data,
        overview,
        page,
        shapes,
        story,
        text,
        thread,
        visits,
        way,
    )


__getattr__ = loader.parts(__name__)

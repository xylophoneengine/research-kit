"""The ledger itself: one text file per week.

  line     how a change is written, its checksum
  weekly   the weekly file: name, first line, reading
  alike    do two lines say the same?
  lock     one writer at a time
  append   adds lines to a file
  written  what this computer wrote last
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.persistence.jsonl import (
        alike,
        append,
        line,
        lock,
        weekly,
        written,
    )


__getattr__ = loader.parts(__name__)

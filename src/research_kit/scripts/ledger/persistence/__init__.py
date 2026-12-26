"""Keeps the ledger, in two forms.

  jsonl        the ledger itself: one text file per week
  sqlite       the same as tables, made from the files
  importing    lines that another computer wrote
  reading      the door for everything that reads
  writing      the door for everything that writes
  repair       a number that was used twice
  begin        the first file of a new ledger
  status_file  STATUS.md
  notes        the notes and inbox stores
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.persistence import (
        begin,
        importing,
        jsonl,
        notes,
        reading,
        repair,
        sqlite,
        status_file,
        writing,
    )


__getattr__ = loader.parts(__name__)

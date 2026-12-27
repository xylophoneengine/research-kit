"""The same as tables, made from the files.

  database   the file and its tables
  transform  the rules: what an entry becomes in the tables
  update     applies them to what is new in the files
  vectors    the embeddings
  check      does it still fit the files?
  current    hands it out when it is up to date
  lines      reads single lines out of the files
  book       answers questions about entries
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.persistence.sqlite import (
        book,
        check,
        current,
        database,
        lines,
        transform,
        update,
        vectors,
    )


__getattr__ = loader.parts(__name__)

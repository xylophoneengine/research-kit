"""Finds entries by words and by meaning.

  query       asks the index
  lookup      what a hit looks like
  find        rk find, rk search, rk inforce
  suggest     which decisions are worth a pin
  focus       rk brief, rk focus
  hook_texts  what a session is told at its start
  semantic    search by meaning: on, off, status
  model       loads the model, turns text into vectors
  upkeep      rk index
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.search import (
        find,
        focus,
        hook_texts,
        lookup,
        model,
        query,
        semantic,
        suggest,
        upkeep,
    )


__getattr__ = loader.parts(__name__)

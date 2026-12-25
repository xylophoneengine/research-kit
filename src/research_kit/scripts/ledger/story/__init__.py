"""The project's story and the way of one entry.
  data: the story as data: stages, releases, where it is now
  overview: the status page: the user's visits, the strip, the chapters
  page: the story as a page to save
  shapes: which fields each box of their JSON has
  story: rk story
  text: the story and a thread as text
  thread: from the decisions of a stage to the proof
  trace: rk trace
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.story import (
        data,
        overview,
        page,
        shapes,
        story,
        text,
        thread,
        trace,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

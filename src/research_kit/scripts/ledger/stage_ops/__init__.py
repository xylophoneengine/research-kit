"""The commands of a stage.
  closing: the result of a stage, and its close
  opening: a stage is opened, claimed, renamed
  record: why a stage was opened, its result, the record of a closed one
  sessions: the chats of a stage
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.stage_ops import (
        closing,
        opening,
        record,
        sessions,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

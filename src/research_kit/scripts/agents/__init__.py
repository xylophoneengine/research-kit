"""What rk does for the agents at work: texts, a sandbox, a browser.
  brief: rk task-brief and the check of a brief
  browser: rk browser
  guide: rk guide
  sandbox: rk run
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.agents import (
        brief,
        browser,
        guide,
        sandbox,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

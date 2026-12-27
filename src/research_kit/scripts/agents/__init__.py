"""What rk does for the agents at work: texts, a sandbox, a browser.
brief: rk task-brief
brief_check: rk brief-check
browser: rk browser
guide: rk guide
sandbox: rk run
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.agents import (
        brief,
        brief_check,
        browser,
        guide,
        sandbox,
    )


__getattr__ = loader.parts(__name__)

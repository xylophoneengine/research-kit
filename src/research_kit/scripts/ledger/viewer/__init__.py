"""rk ui: the ledger in the browser.

  entries  the list, one entry, the log
  diff     what git shows of an entry
  answers  what the page asks for
  running  the viewers that run on this computer
  server   the local web server
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger.viewer import (
        answers,
        diff,
        entries,
        running,
        server,
    )


__getattr__ = loader.parts(__name__)

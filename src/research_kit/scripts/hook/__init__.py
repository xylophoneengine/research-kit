"""The hooks of research-kit: the one implementation of their rules, `rk hook EVENT`.

The code stands in the folder and parts below; `main` is the entry. Others import
the package and write guard.shell.HIDE.
  base: what every part uses: harness, input and answer, rk and git calls, repo and
      cache files, the files only rk writes; all state of a call
  compact: the start of a session, both ends of a compact, handoff and state files
  constants: the fixed values that another file uses
  guard: what a tool call may do: its guards
  kit_version: the notice of a newer kit
  main: the start, the events, the dispatch, and what follows a crash
  records: the record of a session
  session: a prompt, and recall for it
  start_text: the text a session starts with
  vibe: Mistral Vibe's input and output, its text typed into a process
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.hook import (
        base,
        compact,
        constants,
        guard,
        kit_version,
        main,
        records,
        session,
        start_text,
        vibe,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

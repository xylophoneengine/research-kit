"""The hooks of research-kit: the one implementation of their rules, `rk hook EVENT`.

The code stands in the parts below; each imports only parts named before it, and `main`,
the entry, comes last. Others import the package and write hook.shell.HIDE.
  constants: the fixed values that another file uses
  base: what every part uses: harness, input and answer, rk and git calls, repo and
      cache files, the files only rk writes; all state of a call
  shell: a shell line read as the shell reads it: words, commands, wrappers, Python
      code; it judges nothing
  team: the rule for a teammate's shell line, and which commands only read
  delete: the verdict on a shell line: deletes, lost work, ledger writes, a commit
  session: start block, compaction, session records, kit notice, prompt, recall
  files: the guards of a tool call: shell line, patch, spawn, ledger files, briefs
  vibe: Mistral Vibe's input and output, its text typed into a process
  main: the start, the events, the dispatch, and what follows a crash
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.hook import (
        base,
        constants,
        delete,
        files,
        main,
        session,
        shell,
        team,
        vibe,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

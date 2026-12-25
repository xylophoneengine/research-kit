"""The guard: what a tool call may do.
  calls: the guards of a tool call: shell line, patch, spawn, ledger files, briefs
  commit: what a git commit on a line would hold
  delete: the verdict on a shell line
  effects: what a command does to files: its folder, what it writes, deletes, loses
  harmless: a line that only shows or reads
  lexer: a shell line letter by letter: quotes, heredocs, $( )
  programs: what a program or a subcommand of git deletes, asks about or runs
  pycode: Python code in a shell line
  shell: a shell line as words, commands and wrappers
  team: the rule for a teammate's shell line, and which commands only read
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.hook.guard import (
        calls,
        commit,
        delete,
        effects,
        harmless,
        lexer,
        programs,
        pycode,
        shell,
        team,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

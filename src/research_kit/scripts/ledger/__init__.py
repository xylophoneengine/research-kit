"""The ledger store of research-kit: pm/ledger.jsonl, an append-only event log.

The code stands in the folders and parts below; `cli` is the entry. Others import
a folder and write core.model.fold(...).
  cli: the commands, their options and `main`; what a line of the ledger file holds
  constants: the fixed values that another file uses
  core: model, store, status, config, clashes, merge, stage
  entry_ops: rk add, rk import, the changes of an entry, its decisions
  git: what git says, the commits, the files, the teardown
  inputs: checks of what a command was given
  options: options and help texts that several commands share
  request: what rk add and rk import were asked to write
  search: rk find, its index, search by meaning
  show: list, show, search, recent, render; doctor
  stage_ops: a stage is opened, closed, recorded; its chats
  story: rk story and rk trace
  viewer: the viewer's server and notes
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger import (
        cli,
        constants,
        core,
        entry_ops,
        git,
        inputs,
        options,
        request,
        search,
        show,
        stage_ops,
        story,
        viewer,
    )


def __getattr__(part: str) -> ModuleType:
    """Loads a part when it is first used, so that a hook waits only for its own."""
    if part.startswith("_"):
        raise AttributeError(part)
    return import_module(f"{__name__}.{part}")

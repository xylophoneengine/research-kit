"""The ledger of a project: what was decided and done, why, and what came of it.

A folder uses only what stands above it in this list.

  constants    fixed values
  errors       rk's error messages, which version wrote a line
  core         what a change and an entry are, for any type
  project      the project around the ledger
  persistence  keeps the ledger, in two forms
  arguments    what was typed behind a command
  git          which commit belongs to which entry
  operations   the commands that change the ledger
  reports      shows what is there
  search       finds entries by words and by meaning
  trace        where something comes from, what came of it
  viewer       rk ui
  cli          all commands with their options
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.ledger import (
        arguments,
        cli,
        constants,
        core,
        errors,
        git,
        operations,
        persistence,
        project,
        reports,
        search,
        trace,
        viewer,
    )


__getattr__ = loader.parts(__name__)

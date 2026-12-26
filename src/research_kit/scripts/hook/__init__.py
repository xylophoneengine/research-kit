"""The hooks of research-kit: the one implementation of their rules, `rk hook EVENT`.

The code stands in the folder and parts below; `main` is the entry. Others import
the package and write guard.shell.HIDE.
  base: what every part uses: harness, input and answer, rk and git calls, repo and
      cache files, the files only rk writes; all state of a call
  compact: both ends of a compact
  constants: the fixed values that another file uses
  guard: what a tool call may do: its guards
  handoff_files: handoff and state files, rk handoff snapshot
  kit_version: the notice of a newer kit
  main: the start, the events, the dispatch, and what follows a crash
  records: the record of a session
  session: a prompt, and recall for it
  start: the start block: how to call rk, rk session-start
  start_text: the text a session starts with
  vibe: Mistral Vibe's input and output, its text typed into a process
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from research_kit.scripts import loader

if TYPE_CHECKING:  # for the type checker and the editor; Python itself skips it
    from research_kit.scripts.hook import (
        base,
        compact,
        constants,
        guard,
        handoff_files,
        kit_version,
        main,
        records,
        session,
        start,
        start_text,
        vibe,
    )


__getattr__ = loader.parts(__name__)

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

from typing import TYPE_CHECKING

from research_kit.scripts import loader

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


__getattr__ = loader.parts(__name__)

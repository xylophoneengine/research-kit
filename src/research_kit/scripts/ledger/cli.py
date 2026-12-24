"""Ledger store for research-kit: pm/ledger.jsonl, an append-only event log.

Each line is one event on one entry: {"ts", "who", "ev": "add"|"set", "id", "f"};
"ev": "claim" with f {"session": <id>} gives an open stage to a session (D-153),
with f {"session": ""} ends its claim (rk stage-unclaim, D-217); "ev": "renumber"
with f {"to": <id>, "lines": [<line_key>, ...]} gives an entry another number, when
two computers used one twice (D-642): `_renumbered` reads the lines that mean the
entry so, `repair_double` writes it. "on" says which entries a line means: for each
id in it the start of the `line_key` of that entry's add.
Current state of an entry = its events folded in the order of their times, equal
times in file order (`_by_time`, D-655). Nothing is ever rewritten.
Reached through rk.py (store subcommands). Every event also carries
"kit" (plugin version), "harness" (the tool it was written under, harness.detect; ""
for none; older events have no such key) and, when the session id is known, "sid";
a session is named by the pair (harness, sid) (D-535). A stage's add
and close carry "rules" (stamps of the repo's rule files). Readers ignore
unknown top-level keys. git: read-only commands in doctor (and in the checks
stage-close borrows from it), in close's warnings (uncommitted refs:
`status`; an unmerged task branch: `ls-files`, `rev-parse`) and in the file
tracing of staged, land and close --commit (`diff`, `show`, `rev-parse`)
only; every other command never runs git, except teardown (T-303, arch2-r1 I1):
its plan reads git and `worktree list --porcelain -z` (git < 2.36: without -z,
DB-203), and with --run it alone
runs `worktree remove <path>` and `branch -D <name>` (_git_teardown, after its
checks R1 to R5). Outside rk's commands, the viewer's
GET /api/diff (viewer/server.py) runs read-only `show`, `diff`, `rev-parse` and
`ls-files` through `_git` and `_git_skip`.

This file has the commands, their options and `main`; the package's __init__.py
lists the parts the code stands in.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path

from research_kit.scripts import agents, ledger
from research_kit.scripts.ledger import core, entry_ops, git, show, stage_ops


def _parser() -> argparse.ArgumentParser:
    """All commands with their options, in the order of rk --help."""
    common: argparse.ArgumentParser = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo", type=Path, default=None)
    common.add_argument("--who", default="lead")
    p: argparse.ArgumentParser = argparse.ArgumentParser(prog="rk")
    sub = p.add_subparsers(dest="cmd", required=True)
    entry_ops.add.options(sub, common)
    entry_ops.changes.options(sub, common)
    show.views.options(sub, common)
    stage_ops.sessions.token_options(sub, common)
    stage_ops.closing.options(sub, common)
    stage_ops.opening.options(sub, common)
    stage_ops.sessions.options(sub, common)
    stage_ops.opening.rename_options(sub, common)
    git.files.options(sub, common)
    show.doctor.options(sub, common)
    pbc: argparse.ArgumentParser = sub.add_parser("brief-check", parents=[common])
    pbc.add_argument(  # T-422: a path, so the check needs no `< file` redirect
        "file", nargs="?", default=None,
        help="the brief file (default: the brief on stdin)",
    )
    pbc.add_argument(
        "--follow-up", action="store_true",
        help="a message to a worker: a staged or running task is not moved",
    )
    entry_ops.importing.options(sub, common)
    git.teardown.options(sub, common)
    return p


HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "add": entry_ops.add.run,
    **dict.fromkeys(entry_ops.changes.CHANGES, entry_ops.changes.run),
    "list": show.views._cmd_list,
    "show": show.views._cmd_show,
    "search": show.views._cmd_search,
    "recent": show.views._cmd_recent,
    "render": show.views._cmd_render,
    "stage-close": stage_ops.closing._cmd_stage_close,
    "stage-result": stage_ops.closing._cmd_stage_result,
    "brief-check": agents.brief._cmd_brief_check,
    "import": entry_ops.importing.run,
    "doctor": show.doctor._cmd_doctor,
    "reref": git.files._cmd_reref,
    "stage-open": stage_ops.opening._cmd_stage_open,
    "stage-claim": stage_ops.opening._cmd_stage_claim,
    "stage-unclaim": stage_ops.opening._cmd_stage_unclaim,
    "stage-sessions": stage_ops.sessions._cmd_stage_sessions,
    "token": stage_ops.sessions._cmd_token,
    "stage-rename": stage_ops.opening._cmd_stage_rename,
    "teardown": git.teardown._cmd_teardown,
}


def main(argv: list[str]) -> int:
    """Runs one command; a refusal or a file error is printed, exit code 1."""
    a: argparse.Namespace = _parser().parse_args(argv)
    try:
        return HANDLERS[a.cmd](a)
    except core.model.LedgerError as e:
        # it may quote a text that was refused
        print(ledger.constants.HALF_RE.sub("?", f"error: {e}"))
        return 1
    except BrokenPipeError:  # who read the output is gone: no line reaches anyone
        raise
    except OSError as e:
        print(
            f"error: {core.store._file_error(e)}; before you run the command again, "
            "look with rk recent whether it logged something"
        )
        return 1

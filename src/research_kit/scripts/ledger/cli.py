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
    common: argparse.ArgumentParser = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo", type=Path, default=None)
    common.add_argument("--who", default="lead")
    p: argparse.ArgumentParser = argparse.ArgumentParser(prog="rk")
    sub = p.add_subparsers(dest="cmd", required=True)
    entry_ops.add.options(sub, common)
    ps: argparse.ArgumentParser = sub.add_parser("start", parents=[common])
    ps.add_argument("ids", nargs="+", metavar="ID")
    ps.add_argument("--owner", default=None)
    ps.add_argument(
        "--branch", default=None,
        help="the task branch, when it is not t/<ID>; staged and land read it",
    )
    ps.add_argument("--desc", default=None, help=ledger.options.DESC_REPLACES)  # T-422
    for name in ("close", "drop", "shelve", "reopen"):
        pc: argparse.ArgumentParser = sub.add_parser(name, parents=[common])
        pc.add_argument("ids", nargs="+", metavar="ID")
        pc.add_argument("--note", default=None, help=ledger.options.NOTE_REASON)
        pc.add_argument("--ref", action="append", default=[])
        if name != "reopen":
            ledger.options.link(pc)
        # T-422: reopen takes --desc too; there it replaces the desc
        pc.add_argument(
            "--desc",
            default=None,
            help=ledger.options.DESC_REPLACES
            if name == "reopen"
            else ledger.options.DESC_NEEDED,
        )
        if name == "close":
            pc.add_argument(
                "--commit", action="append", default=[], help=ledger.options.COMMIT
            )
            pc.add_argument(
                "--checked", default=None, metavar="TEXT", help=ledger.options.CHECKED
            )
    for name in ("staged", "land"):  # D-50, D-51
        pg: argparse.ArgumentParser = sub.add_parser(name, parents=[common])
        pg.add_argument("ids", nargs="+" if name == "staged" else "*", metavar="ID")
        pg.add_argument(
            "--note", default=None,
            help="required: where the work sits (staged) or landed (land); "
            "added to the note and stored as `reason`",
        )
        pg.add_argument(
            "--desc", default=None,
            help=ledger.options.DESC_NEEDED + "; stored only on an entry that has none",
        )
        pg.add_argument(
            "--branch", default=None,
            help="read the files from this branch, not the recorded one or t/<ID>",
        )
        pg.add_argument(
            "--base", default=None,
            help="diff against this branch (default: pm/config.json `base`, "
            "else main)",
        )
        pg.add_argument(
            "--commit", action="append", default=[], help=ledger.options.COMMIT
        )
        pg.add_argument(
            "--checked", default=None, metavar="TEXT", help=ledger.options.CHECKED
        )
        pg.add_argument("--ref", action="append", default=[])
        if name == "land":
            pg.add_argument("--stage", default=None, help="only this stage's")
        else:
            pg.set_defaults(stage=None)
    pt: argparse.ArgumentParser = sub.add_parser("set", parents=[common])
    pt.add_argument("ids", nargs="+", metavar="ID")
    pt.add_argument("--title", default=None)
    pt.add_argument("--owner", default=None)
    pt.add_argument("--label", default=None, help="unique; e.g. 03b/W4")
    pt.add_argument("--stage", default=None)
    pt.add_argument("--status", choices=ledger.constants.STATUSES, default=None)
    notes = pt.add_mutually_exclusive_group()
    notes.add_argument("--note", default=None, help="added as a new line of the note")
    notes.add_argument(
        "--note-replace", default=None, help="replaces the whole note ('' clears it)"
    )
    pt.add_argument("--desc", default=None, help=ledger.options.DESC_REPLACES)
    ledger.options.link(pt)
    pt.add_argument(  # T-422: records the files of work that landed without them
        "--commit", action="append", default=[],
        help="a commit that holds the entry's work (repeatable): its files are "
        "stored, on any status (a done task closed without them too)",
    )
    pt.add_argument(
        "--commit-drop", action="append", default=[], metavar="HASH",
        help="takes this commit and its files out of the entry (repeatable), e.g. the "
        "old one after a rebase, also when git no longer has it; the history keeps it",
    )
    pt.add_argument("--ref", action="append", default=[])
    pt.add_argument(
        "--ref-drop", action="append", default=[], metavar="PATH",
        help="removes this ref (exactly as shown by show); the history keeps it",
    )
    ledger.options.place(pt)
    pins = pt.add_mutually_exclusive_group()
    pins.add_argument(
        "--pin", dest="pin", action="store_const", const=True, default=None,
        help=ledger.options.PIN,
    )
    pins.add_argument(
        "--no-pin", dest="pin", action="store_const", const=False, help="unpin it"
    )
    pt.add_argument(
        "--milestone", default=None, metavar="NAME", help=ledger.options.MILESTONE
    )
    pt.add_argument(
        "--type", choices=("event", "decision"), default=None,
        help="make a decision an event or an event a decision (with --owner, --then "
        "and --because); the id stays",
    )
    pt.add_argument(
        "--correction", default=None, metavar="TEXT",
        help="on a stage: a line beside its why and result, which are never changed",
    )
    ledger.options.decision(pt)
    pu: argparse.ArgumentParser = sub.add_parser("supersede", parents=[common])
    pu.add_argument("id")
    pu.add_argument("title")
    pu.add_argument("--owner", default=None)
    pu.add_argument("--note", default="")
    pu.add_argument("--desc", default="", help=ledger.options.DESC_REQUIRED)
    ledger.options.link(pu)
    pu.add_argument("--ref", action="append", default=[])
    pu.add_argument(
        "--pin",
        action="store_true",
        help=ledger.options.PIN + " (inherited from the old one)",
    )
    ledger.options.decision(pu)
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
    "start": entry_ops.changes._cmd_start,
    "close": entry_ops.changes._close_drop_reopen,
    "drop": entry_ops.changes._close_drop_reopen,
    "shelve": entry_ops.changes._close_drop_reopen,
    "reopen": entry_ops.changes._close_drop_reopen,
    "staged": entry_ops.changes._cmd_staged_land,
    "land": entry_ops.changes._cmd_staged_land,
    "set": entry_ops.changes._cmd_set,
    "supersede": entry_ops.changes._cmd_supersede,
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

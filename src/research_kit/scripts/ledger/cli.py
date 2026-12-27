"""Ledger store for research-kit: an append-only event log in pm/ledger/, one file per
week.

Each line is one event on one entry: {"ts", "who", "ev": "add"|"set", "id", "f"};
"ev": "claim" with f {"session": <id>} gives an open stage to a session (D-153),
with f {"session": ""} ends its claim (rk stage-unclaim, D-217); "ev": "renumber"
with f {"to": <id>, "lines": [<line_key>, ...]} gives an entry another number, when
two computers used one twice (D-642): `renumbered` reads the lines that mean the
entry so, `repair_double` writes it. "on" says which entries a line means: for each
id in it the start of the `line_key` of that entry's add.
Current state of an entry = its events folded in the order of their times, equal
times in file order (`by_time`, D-655). Nothing is ever rewritten.
Reached through rk.py (store subcommands). Every event also carries
"kit" (plugin version), "harness" (the tool it was written under, harness.detect; ""
for none; older events have no such key) and, when the session id is known, "sid";
a session is named by the pair (harness, sid) (D-535). A stage's add
and close carry "rules" (stamps of the repo's rule files). Readers ignore
unknown top-level keys. git: read-only commands in doctor (and in the checks
stage-close borrows from it), in close's warnings (uncommitted refs:
`status`; an unmerged task branch: `ls-files`, `rev-parse`) and in the file
tracing of staged, land and close --commit (`diff`, `show`, `rev-parse`)
only; a command that misses lines of the ledger asks which of them another
branch or a stash holds (git_added_lines); every other command never runs git,
except teardown (T-303, arch2-r1 I1):
its plan reads git and `worktree list --porcelain -z` (git < 2.36: without -z,
DB-203), and with --run it alone
runs `worktree remove <path>` and `branch -D <name>` (git_teardown, after its
checks R1 to R5), and commit (git_commit). Outside rk's commands, the viewer's
GET /api/diff (viewer/diff.py) runs read-only `show`, `diff`, `rev-parse` and
`ls-files` through `run_git` and `skip_reason`.

This file has the commands, their options and `main`; the package's __init__.py
lists the parts the code stands in.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path

from research_kit.scripts import agents, ledger
from research_kit.scripts.ledger import arguments, git, persistence, reports, search
from research_kit.scripts.ledger.operations import entries, stages
from research_kit.scripts.ledger.persistence import jsonl, sqlite


def _parser() -> argparse.ArgumentParser:
    """All commands of the ledger and of the lookup with their options."""
    common: argparse.ArgumentParser = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo", type=Path, default=None)
    common.add_argument("--who", default="lead")
    p: argparse.ArgumentParser = argparse.ArgumentParser(prog="rk")
    sub = p.add_subparsers(dest="cmd", required=True)
    entries.add.options(sub, common)
    entries.commands.options(sub, common)
    entries.commit.options(sub, common)
    reports.views.options(sub, common)
    for options in (
        search.find.find_options, search.find.inforce_options,
        search.focus.brief_options, search.focus.focus_options,
        entries.pins.pin_options,
        search.upkeep.index_options,
    ):
        options(sub, common)
    stages.sessions.token_options(sub, common)
    stages.closing.options(sub, common)
    stages.opening.options(sub, common)
    stages.sessions.options(sub, common)
    stages.opening.rename_options(sub, common)
    entries.reref.options(sub, common)
    reports.doctor.options(sub, common)
    agents.brief_check.options(sub, common)
    entries.importing.options(sub, common)
    git.teardown.options(sub, common)
    return p


def _pin(a: argparse.Namespace) -> int:
    """rk pin; `pin --suggest` lists candidates instead."""
    if not getattr(a, "suggest", False):
        return entries.pins.cmd_pin(a)
    repo: Path = arguments.checks.repo_of(a)
    if a.ids:
        raise ledger.errors.LedgerError(
            "--suggest takes no ID: it lists candidates to pin"
        )
    return search.suggest.suggest(repo)


HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "find": search.find.cmd_find, "inforce": search.find.cmd_inforce,
    "brief": search.focus.cmd_brief, "focus": search.focus.cmd_focus,
    "pin": _pin, "unpin": entries.pins.cmd_pin, "index": search.upkeep.cmd_index,
    "add": entries.add.run,
    **dict.fromkeys(entries.commands.CHANGES, entries.commands.run),
    "commit": entries.commit.run,
    "check-again": entries.again.run,  # without an ID it changes nothing
    "list": reports.views.cmd_list,
    "show": lambda a: reports.views.cmd_show(a, entries.notes.show_lines),
    "search": search.find.cmd_search,
    "recent": reports.views.cmd_recent,
    "render": reports.views.cmd_render,
    "stage-close": stages.closing.cmd_stage_close,
    "stage-result": stages.closing.cmd_stage_result,
    "brief-check": agents.brief_check.cmd_brief_check,
    "import": entries.importing.run,
    "doctor": reports.doctor.cmd_doctor,
    "reref": entries.reref.cmd_reref,
    "stage-open": stages.opening.cmd_stage_open,
    "stage-claim": stages.opening.cmd_stage_claim,
    "stage-unclaim": stages.opening.cmd_stage_unclaim,
    "stage-sessions": stages.sessions.cmd_stage_sessions,
    "token": stages.sessions.cmd_token,
    "stage-rename": stages.opening.cmd_stage_rename,
    "teardown": git.teardown.cmd_teardown,
}
# they print when they have read everything, and write nothing: one that meets a damaged
# index is run again. rk inforce can print the name of a file before
READS: tuple[str, ...] = (
    "list", "show", "search", "recent", "doctor", "find", "brief", "focus"
)
# they log nothing, so a file error says nothing about what was logged
LOG_NOTHING: tuple[str, ...] = (*READS, "inforce", "index")


def main(argv: list[str]) -> int:
    """Runs one command; a refusal or a file error is printed, exit code 1."""
    words, files = entries.commit.split_files(argv)
    a: argparse.Namespace = _parser().parse_args(words)
    if files is not None:
        a.files = files
    try:
        return HANDLERS[a.cmd](a)
    except (search.lookup.RecallError, ledger.errors.LedgerError) as e:
        # it may quote a text that was refused
        print(ledger.constants.HALF_RE.sub("?", f"error: {e}"))
        return 1
    except BrokenPipeError:  # who read the output is gone: no line reaches anyone
        raise
    except OSError as e:
        logged: str = (
            f"; {persistence.writing.after_write(a.cmd)}"
            if persistence.repair.wrote()
            else "" if a.cmd in LOG_NOTHING
            else "; before you run the command again, look with rk recent whether "
            "it logged something"
        )
        print(f"error: {jsonl.weekly.file_error(e)}{logged}")
        return 1
    except Exception as e:
        said: str = sqlite.database.index_error(e)
        if not said or persistence.repair.wrote():  # rk.py's `_run` tells the user
            raise
        if not sqlite.database.doubt(e) or a.cmd not in READS:
            print(said)
            return 1
    # not above: there the error still holds the entries it came out of, and with them
    # the index open, which Windows then does not let the second run replace
    return main(argv)

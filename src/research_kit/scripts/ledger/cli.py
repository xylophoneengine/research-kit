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
"kit" (plugin version), "harness" (the tool it was written under, caps.detect; ""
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
GET /api/diff (ui.py) runs read-only `show`, `diff`, `rev-parse` and
`ls-files` through `_git` and `_git_skip`.

This file has the commands, their options and `main`; the package's __init__.py
lists the parts the code stands in.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path

from research_kit.scripts import ledger

COMMANDS: frozenset[str] = frozenset(
    {
        "add", "start", "close", "drop", "shelve", "reopen", "set", "supersede",
        "list", "show", "search", "recent", "render", "stage-close", "brief-check",
        "import", "doctor", "reref", "stage-open", "stage-rename", "staged", "land",
        "stage-claim", "stage-unclaim", "stage-sessions", "token", "teardown",
        "stage-result",
    }
)
SEARCH_LIMIT: int = 20
DESC_HELP: str = (
    "for a human reader, full sentences: what was done, why, which files in "
    "words (--note is the agent trace)"
)
DESC_NEEDED_HELP: str = "required unless the entry has a desc: " + DESC_HELP
NOTE_REASON: str = (
    "why it has this status now (added as a new line of the note and stored as "
    "the entry's `reason`)"
)
NOTE_REASON_HELP: str = "required: " + NOTE_REASON
DESC_REPLACE_HELP: str = "replaces the desc: " + DESC_HELP


def _link_arg(p: argparse.ArgumentParser) -> None:
    """--link ID (repeatable); T-422: --links is an alias (the often-typed
    plural) and a value may list several ids, A,B,C."""
    p.add_argument(
        "--link", "--links", dest="link", action="append", default=[],
        metavar="ID[,ID...]", help="link to these entries (repeatable)",
    )
DESC_REQUIRED_HELP: str = "required (imports exempt): " + DESC_HELP
COMMIT_HELP: str = (
    "a commit that holds the work (repeatable): its files are stored; for a "
    "fix made without a task branch"
)


PIN_HELP: str = (
    "pin it: it matters beyond its moment (a standing rule, a change of direction)"
)
MILESTONE_HELP: str = "a release or submission this entry marks, e.g. 0.3.0"


CHECKED_HELP: str = (
    "how we know it worked: a test, a run, or the user looked at it; without it the "
    f"finished entry shows as `{ledger.status.NOT_CHECKED}` (land and close keep what "
    "staged stored)"
)


def _decision_args(p: argparse.ArgumentParser) -> None:
    """The options of a decision (D-636), shared by add, set and supersede."""
    p.add_argument(
        "--then",
        action="append",
        default=[],
        metavar="WHAT",
        help="a decision needs it, what follows (repeatable): "
        f"{ledger.decisions.THEN_FORMS}",
    )
    p.add_argument(
        "--then-task", action="append", default=[], metavar="TITLE",
        help="log this task with the decision and name it as what follows "
        "(repeatable)",
    )
    p.add_argument(
        "--because", default=None, metavar="TEXT",
        help="a decision needs it: what triggered it, in the user's words where "
        "there are any",
    )
    p.add_argument(
        "--rejected", default=None, metavar="TEXT",
        help="the options a decision turned down, one line",
    )


def _opening_args(p: argparse.ArgumentParser) -> None:
    """Why a stage opens (T-508), shared by stage-open and add stage --open."""
    p.add_argument(
        "--why", default=None, metavar="TEXT",
        help="a stage that opens needs it: why, in one or two sentences, in the "
        "user's words when they gave a reason; it is never changed later",
    )
    p.add_argument(
        "--why-by", choices=("user", "agent"), default=None,
        help="a stage that opens needs it: whose words --why holds",
    )
    _from_arg(p)


def _from_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--from", dest="from_", action="append", default=[], metavar="D-n[,D-n]",
        help="the decisions the stage comes from (repeatable)",
    )


def _parser() -> argparse.ArgumentParser:
    common: argparse.ArgumentParser = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo", type=Path, default=None)
    common.add_argument("--who", default="lead")
    p: argparse.ArgumentParser = argparse.ArgumentParser(prog="rk")
    sub = p.add_subparsers(dest="cmd", required=True)
    pa: argparse.ArgumentParser = sub.add_parser("add", parents=[common])
    pa.add_argument("type")
    pa.add_argument("title")
    pa.add_argument("--owner", default=None)
    pa.add_argument("--stage", default=None)
    pa.add_argument("--note", default="")
    pa.add_argument("--desc", default="", help=DESC_REQUIRED_HELP)
    _link_arg(pa)
    pa.add_argument("--ref", action="append", default=[])
    pa.add_argument("--status", choices=ledger.model.STATUSES, default=None)
    pa.add_argument(
        "--checked", default=None, metavar="TEXT",
        help="with --status done: how we know it worked (a test, a run, or the user "
        f"looked at it); without it the entry shows as `{ledger.status.NOT_CHECKED}`",
    )
    pa.add_argument("--imported", action="store_true")
    pa.add_argument("--source", default=None)
    lab = pa.add_mutually_exclusive_group()
    lab.add_argument("--legacy-id", default=None)
    lab.add_argument("--label", default=None, help="unique; e.g. 03b/W4")
    pa.add_argument("--date", default=None)
    pa.add_argument("--open", action="store_true")
    pa.add_argument("--follows", default=None)
    place = pa.add_mutually_exclusive_group()
    place.add_argument("--before", default=None, metavar="S")
    place.add_argument("--after", default=None, metavar="S")
    pa.add_argument("--pin", action="store_true", help=PIN_HELP)
    pa.add_argument("--milestone", default=None, metavar="NAME", help=MILESTONE_HELP)
    pa.add_argument(
        "--commit", action="append", default=[],
        help="on an event: a commit it stands for (repeatable); its files are stored",
    )
    pa.add_argument(
        "--next", default=None, metavar="TEXT",
        help="on an event that says what we were on: the next step",
    )
    _decision_args(pa)
    _opening_args(pa)
    ps: argparse.ArgumentParser = sub.add_parser("start", parents=[common])
    ps.add_argument("ids", nargs="+", metavar="ID")
    ps.add_argument("--owner", default=None)
    ps.add_argument(
        "--branch", default=None,
        help="the task branch, when it is not t/<ID>; staged and land read it",
    )
    ps.add_argument("--desc", default=None, help=DESC_REPLACE_HELP)  # T-422
    for name in ("close", "drop", "shelve", "reopen"):
        pc: argparse.ArgumentParser = sub.add_parser(name, parents=[common])
        pc.add_argument("ids", nargs="+", metavar="ID")
        pc.add_argument("--note", default=None, help=NOTE_REASON_HELP)
        pc.add_argument("--ref", action="append", default=[])
        if name != "reopen":
            _link_arg(pc)
        # T-422: reopen takes --desc too; there it replaces the desc
        pc.add_argument(
            "--desc", default=None,
            help=DESC_REPLACE_HELP if name == "reopen" else DESC_NEEDED_HELP,
        )
        if name == "close":
            pc.add_argument("--commit", action="append", default=[], help=COMMIT_HELP)
            pc.add_argument(
                "--checked", default=None, metavar="TEXT", help=CHECKED_HELP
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
            help=DESC_NEEDED_HELP + "; stored only on an entry that has none",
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
        pg.add_argument("--commit", action="append", default=[], help=COMMIT_HELP)
        pg.add_argument("--checked", default=None, metavar="TEXT", help=CHECKED_HELP)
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
    pt.add_argument("--status", choices=ledger.model.STATUSES, default=None)
    notes = pt.add_mutually_exclusive_group()
    notes.add_argument("--note", default=None, help="added as a new line of the note")
    notes.add_argument(
        "--note-replace", default=None, help="replaces the whole note ('' clears it)"
    )
    pt.add_argument("--desc", default=None, help=DESC_REPLACE_HELP)
    _link_arg(pt)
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
    moveto = pt.add_mutually_exclusive_group()
    moveto.add_argument("--before", default=None, metavar="S")
    moveto.add_argument("--after", default=None, metavar="S")
    pins = pt.add_mutually_exclusive_group()
    pins.add_argument(
        "--pin", dest="pin", action="store_const", const=True, default=None,
        help=PIN_HELP,
    )
    pins.add_argument(
        "--no-pin", dest="pin", action="store_const", const=False, help="unpin it"
    )
    pt.add_argument("--milestone", default=None, metavar="NAME", help=MILESTONE_HELP)
    pt.add_argument(
        "--type", choices=("event", "decision"), default=None,
        help="make a decision an event or an event a decision (with --owner, --then "
        "and --because); the id stays",
    )
    pt.add_argument(
        "--correction", default=None, metavar="TEXT",
        help="on a stage: a line beside its why and result, which are never changed",
    )
    _decision_args(pt)
    pu: argparse.ArgumentParser = sub.add_parser("supersede", parents=[common])
    pu.add_argument("id")
    pu.add_argument("title")
    pu.add_argument("--owner", default=None)
    pu.add_argument("--note", default="")
    pu.add_argument("--desc", default="", help=DESC_REQUIRED_HELP)
    _link_arg(pu)
    pu.add_argument("--ref", action="append", default=[])
    pu.add_argument(
        "--pin", action="store_true", help=PIN_HELP + " (inherited from the old one)"
    )
    _decision_args(pu)
    pl: argparse.ArgumentParser = sub.add_parser("list", parents=[common])
    pl.add_argument("--type", default=None)
    pl.add_argument("--owner", default=None)
    pl.add_argument("--stage", default=None)
    pl.add_argument("--status", choices=ledger.model.STATUSES, default=None)
    pl.add_argument("--limit", type=int, default=None)  # text: LIST_LIMIT; --json: all
    pl.add_argument("--all", action="store_true")
    pl.add_argument("--json", action="store_true", help="entries as one JSON line")
    ph: argparse.ArgumentParser = sub.add_parser("show", parents=[common])
    ph.add_argument("id", nargs="+")
    shows = ph.add_mutually_exclusive_group()
    shows.add_argument("--json", action="store_true", help="entries as one JSON line")
    shows.add_argument(  # T-422: no `| sed` to pick one line out of the show text
        "--field", default=None, metavar="NAME",
        help="only this field of each entry, plain text (title, status, note, "
        "desc, owner, stage, links, refs, files, commits, branch, label, ...)",
    )
    pq: argparse.ArgumentParser = sub.add_parser("search", parents=[common])
    pq.add_argument("text", nargs="?", default=None)
    pq.add_argument("--source", default=None, help="exact source of an imported entry")
    pq.add_argument(
        "--label", "--legacy-id", dest="legacy_id", default=None, metavar="LABEL",
        help="exact label (= legacy id)",
    )
    pq.add_argument(
        "--file", default=None, metavar="PATH",
        help="entries whose traced files (or old names) or refs name this path",
    )
    pq.add_argument("--type", default=None)
    pq.add_argument("--limit", type=int, default=SEARCH_LIMIT)
    pr: argparse.ArgumentParser = sub.add_parser("recent", parents=[common])
    pr.add_argument("-n", type=int, default=10)
    sub.add_parser("render", parents=[common])
    sub.add_parser(
        "token",
        parents=[common],
        description="Read-only: the file token of the calling session (the code of "
        f"the stage it claims, else the first 8 characters of {ledger.model.SID_NAMES} "
        "(an opencode id, ses_..., gives its last 8); nothing "
        "without one), for handoff-<date>-<token>.md, auto-<stamp>-<token>.md and "
        "pm/logs/team/<run>-<token>/.",
    ).add_argument(
        "--stages",
        action="store_true",
        help="one line per open stage: S-n, its code, the claiming sid8 or -",
    )
    pz: argparse.ArgumentParser = sub.add_parser("stage-close", parents=[common])
    pz.add_argument("id")
    pz.add_argument("--sign-off", default=None)
    pz.add_argument("--ref", action="append", default=[])
    pz.add_argument(
        "--unchecked", default=None, metavar="WHY",
        help="close without a checked result: why; the stage shows as not checked",
    )
    prs: argparse.ArgumentParser = sub.add_parser(
        "stage-result",
        parents=[common],
        description="The result of stage ID. --file stores the draft and prints what "
        "the ledger says of the records each sentence names; an agent that did not do "
        "the work reads this and writes the verdicts; stage-close needs every one "
        "`supported`. A closed stage takes what it lacks with --afterwards; an open "
        "one takes only a missing why and origin that way.",
    )
    prs.add_argument("id")
    drafts = prs.add_mutually_exclusive_group()
    drafts.add_argument(
        "--file",
        default=None,
        metavar="DRAFT",
        help=f"a text file: at most {ledger.stage_close.RESULT_MAX} lines, one "
        "sentence each, its records at the end, as in `... released (T-5, D-3)`; "
        "clears the verdicts",
    )
    drafts.add_argument(
        "--verdicts", default=None, metavar="FILE",
        help="a text file, one line per sentence: supported, too strong: WHY, or "
        "wrong: WHY; --who names who checked, not the author of the draft",
    )
    prs.add_argument(
        "--turns", action="append", default=[], metavar="ID[,ID...]",
        help=f"the turning points of the stage, at most {ledger.stage_close.TURNS_MAX} "
        "(repeatable)",
    )
    prs.add_argument(
        "--afterwards", action="store_true",
        help="stores what the stage lacks, in any order; a checked result, a why, an "
        "origin and turns that are there stay; an open stage takes only --why and "
        "--from this way; on a closed one --from also takes events",
    )
    prs.add_argument(
        "--why", default=None, metavar="TEXT",
        help="with --afterwards: why the stage was opened, when nothing says so",
    )
    _from_arg(prs)
    po: argparse.ArgumentParser = sub.add_parser("stage-open", parents=[common])
    po.add_argument("id")
    po.add_argument("--follows", default=None)
    _opening_args(po)
    po.set_defaults(imported=False, legacy_id=None)  # for _check_names
    sub.add_parser(
        "stage-claim",
        parents=[common],
        description=f"The calling session ({ledger.model.SID_NAMES}) claims open stage "
        "ID, also one another session claims; its claim on another stage ends.",
    ).add_argument("id")
    pf: argparse.ArgumentParser = sub.add_parser(
        "stage-unclaim",
        parents=[common],
        description="Any session frees open stage ID (a pause): plain open, no "
        "session; a running task of it is named, not refused.",
    )
    pf.add_argument("id")
    pf.add_argument(
        "--note", default=None,
        help="required: why; added to the note and stored as the stage's `reason`",
    )
    sub.add_parser(
        "stage-sessions",
        parents=[common],
        description="Read-only: every session of stage ID (its claims, the writers "
        "of its and its entries' events), each with its teammates and the "
        "transcript each recorded "
        f"at its start ({ledger.sessions.SESSIONS_REL}): path, exists, size, a flag "
        "over 100 MB; "
        "opencode's export command; 'no record' for a session that recorded nothing; "
        "Claude Code chats without a record are searched for.",
    ).add_argument("id")
    pr: argparse.ArgumentParser = sub.add_parser("stage-rename", parents=[common])
    pr.add_argument("id")
    pr.add_argument("topic")
    pr.add_argument("--note", default=None)
    pr.set_defaults(imported=False, legacy_id=None)  # for _check_names
    pv: argparse.ArgumentParser = sub.add_parser(
        "reref",
        parents=[common],
        description="Replace the leading OLD of every ref that starts with OLD by "
        "NEW, on all entries (imported, done and those of a done stage too), "
        "after the files were moved. All or nothing: refused, nothing written, "
        "when a new path does not exist. One set event (refs) per changed entry.",
    )
    pv.add_argument("old", metavar="OLD", help="path prefix, e.g. pm/waste/team/03b/")
    pv.add_argument("new", metavar="NEW", help="replacement prefix")
    pv.add_argument("--dry-run", action="store_true")
    pd: argparse.ArgumentParser = sub.add_parser(
        "doctor",
        parents=[common],
        description="Read-only check of the ledger against folders and git; "
        "writes nothing (a number used twice is repaired first, as by every rk "
        "command). Exit 1 on a HARD finding, else 0.",
    )
    pd.add_argument(
        "--stage", default=None, help="only this stage: S-n, its code or title"
    )
    pd.add_argument(
        "--limit", type=int, default=ledger.checks.GROUP_CAP,
        help=f"lines per group (default {ledger.checks.GROUP_CAP}; 0 = all)",
    )
    pd.add_argument(
        "--start", action="store_true",
        help="session start: kit version and rule files behind the kit; exit 0",
    )
    pbc: argparse.ArgumentParser = sub.add_parser("brief-check", parents=[common])
    pbc.add_argument(  # T-422: a path, so the check needs no `< file` redirect
        "file", nargs="?", default=None,
        help="the brief file (default: the brief on stdin)",
    )
    pbc.add_argument(
        "--follow-up", action="store_true",
        help="a message to a worker: a staged or running task is not moved",
    )
    pi: argparse.ArgumentParser = sub.add_parser(
        "import",
        parents=[common],
        description=ledger.entries.IMPORT_DESCRIPTION,
        epilog=ledger.entries.IMPORT_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    pi.add_argument("files", nargs="+", metavar="FILE", help="JSON Lines file")
    pi.add_argument("--dry-run", action="store_true")
    pw: argparse.ArgumentParser = sub.add_parser(
        "teardown",
        parents=[common],
        description="Remove the worktrees and branches of finished tasks (done, "
        "dropped, superseded) whose tip is on the base and whose worktree is clean. "
        "Without --run: the plan, one REMOVE or KEEP row each (KEEP says why), "
        "the ignored files a removal takes, and the line to run; changes nothing. "
        "No ID, --stage or --branch: every finished task with a branch. Never "
        "--force, never the main checkout, the worktree of your cwd, the base "
        "branch or a remote ref; writes no ledger event.",
    )
    pw.add_argument("ids", nargs="*", metavar="ID", help="task ids (before --branch)")
    pw.add_argument("--stage", default=None, help="the finished tasks of this stage")
    pw.add_argument(
        "--branch", nargs="+", default=[], metavar="NAME",
        help="branches without a task (lane, stage branches), named explicitly",
    )
    pw.add_argument(
        "--base", default=None,
        help="the branch a tip must be on (default: pm/config.json `base`, "
        "else main)",
    )
    pw.add_argument(
        "--run", action="store_true",
        help="judge every row again and remove the REMOVE rows; exit 1 when a "
        "step fails",
    )
    return p


HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "add": ledger.entries._cmd_add,
    "start": ledger.changes._cmd_start,
    "close": ledger.changes._close_drop_reopen,
    "drop": ledger.changes._close_drop_reopen,
    "shelve": ledger.changes._close_drop_reopen,
    "reopen": ledger.changes._close_drop_reopen,
    "staged": ledger.changes._cmd_staged_land,
    "land": ledger.changes._cmd_staged_land,
    "set": ledger.changes._cmd_set,
    "supersede": ledger.changes._cmd_supersede,
    "list": ledger.views._cmd_list,
    "show": ledger.views._cmd_show,
    "search": ledger.views._cmd_search,
    "recent": ledger.views._cmd_recent,
    "render": ledger.views._cmd_render,
    "stage-close": ledger.stage_close._cmd_stage_close,
    "stage-result": ledger.stage_close._cmd_stage_result,
    "brief-check": ledger.checks._cmd_brief_check,
    "import": ledger.entries._cmd_import,
    "doctor": ledger.checks._cmd_doctor,
    "reref": ledger.refs._cmd_reref,
    "stage-open": ledger.stages._cmd_stage_open,
    "stage-claim": ledger.stages._cmd_stage_claim,
    "stage-unclaim": ledger.stages._cmd_stage_unclaim,
    "stage-sessions": ledger.sessions._cmd_stage_sessions,
    "token": ledger.sessions._cmd_token,
    "stage-rename": ledger.stages._cmd_stage_rename,
    "teardown": ledger.teardown._cmd_teardown,
}


def main(argv: list[str]) -> int:
    a: argparse.Namespace = _parser().parse_args(argv)
    try:
        return HANDLERS[a.cmd](a)
    except ledger.model.LedgerError as e:
        # it may quote a text that was refused
        print(ledger.model.HALF_RE.sub("?", f"error: {e}"))
        return 1
    except BrokenPipeError:  # who read the output is gone: no line reaches anyone
        raise
    except OSError as e:
        print(
            f"error: {ledger.store._file_error(e)}; before you run the command again, "
            "look with rk recent whether it logged something"
        )
        return 1

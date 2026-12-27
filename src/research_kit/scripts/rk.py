#!/usr/bin/env python3
"""The `rk` command: which file runs which command, what every command meets
(--who, the repo, a change of numbers, a broken index or pipe), and the commands that
write the kit's files (init, add-kind, upgrade, sync, global-rules).

The options of a command stand where it is built: `rk <command> --help`.
"""

from __future__ import annotations

import argparse
import io
import os
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

# started as a file, not as the installed command: Python then does not know the
# package this file is in. It is made known here, sys.path stays as it was
if not __package__:
    _kit: ModuleType = ModuleType("research_kit")
    _kit.__path__ = [str(Path(__file__).resolve().parents[1])]
    sys.modules.setdefault("research_kit", _kit)

from research_kit.scripts import agents, harness, hook, kit, ledger, migrations
from research_kit.scripts.ledger import git, persistence, project, search, trace, viewer
from research_kit.scripts.ledger.operations import entries, stages
from research_kit.scripts.ledger.persistence import importing, jsonl, sqlite

# ---- the commands of the other files ------------------------------------------------

NOTES_COMMANDS: tuple[str, ...] = ("note", "inbox")  # dispatched to notes.py
# the commands of the lookup (ledger/cli.py, but not in the store's COMMANDS) and of
# story.py, as literals so no other command loads either file
RECALL_COMMANDS: tuple[str, ...] = (
    "find", "inforce", "brief", "focus", "index", "pin", "unpin"
)
STORY_COMMANDS: tuple[str, ...] = ("story", "trace")
SESSION_COMMANDS: tuple[str, ...] = ("session-start", "pointers")  # hook/start_text.py
# DB-269: `rk handoff [snapshot] --help` prints this and exits 0 (snapshot_main in
# hook/handoff_files.py exits 2 for every other call it does not know)
HANDOFF_HELP_CALLS: tuple[list[str], ...] = (
    ["-h"], ["--help"], ["snapshot", "-h"], ["snapshot", "--help"]
)
HANDOFF_HELP: str = (
    "usage: rk handoff snapshot [--token TOK]\n\n"
    "Write pm/handoffs/compact/auto-<stamp>[-TOK].md (rk list, rk recent -n 30,\n"
    "git status --short), what the PreCompact hook writes, from any shell, and\n"
    "print its path. TOK defaults to this session's token (rk token); none\n"
    "without a session id. Exit 1 without a ledger or when the file cannot be\n"
    "written, 2 for a bad call."
)
# whose stderr the user does not read: what the hooks call (they show it on stdout,
# hook/start_text.py), and another program's output or a refusal text
UNTOLD_BY: tuple[str, ...] = ("run", "brief-check", "--version")
# the commands of RUN that also work on a ledger of an older form: they need none, or
# say themselves what they cannot do
UNMOVED_TOO: tuple[str, ...] = (
    "migrate", "caps", "guide", "handoff", "ui", "browser", *SESSION_COMMANDS
)


# ---- what is said beside a command's output -----------------------------------------


def _ledger_repo(argv: list[str]) -> Path | None:
    """The repo whose ledger a command with the words `argv` uses; None without one, and
    for a --repo without a folder, which the command itself refuses."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        add_help=False, allow_abbrev=False
    )
    p.add_argument("--repo", nargs="?", type=Path, default=argparse.SUPPRESS)
    given: argparse.Namespace = p.parse_known_args(argv)[0]
    try:
        if "repo" in given and given.repo is None:
            return None
        return project.place.repo_for(getattr(given, "repo", None))
    except ledger.errors.LedgerError:
        return None


def _inbox_notice(argv: list[str]) -> None:
    """R7: one stderr line while inbox items are pending (or the store is
    broken); never on stdout, never a changed exit code; nothing without a
    ledger."""
    repo: Path | None = _ledger_repo(argv)
    if repo is None:
        return
    line: str = persistence.notes.notice(repo)
    if line:
        sys.stdout.flush()  # a merged pipe shows it after the command's output
        print(line, file=sys.stderr)


def _by_hook(argv: list[str]) -> bool:
    """A hook runs this command: nobody reads what it says, and it joins no copies of
    weekly files. A number that two entries have it repairs as any command does."""
    name: str = argv[0] if argv else ""
    return bool(os.environ.get("RK_HOOK_CALL")) or name in SESSION_COMMANDS


def _tell(repo: Path | None, argv: list[str]) -> None:
    """On stderr what changed the numbers of entries, on whichever computer: once on
    each (persistence.importing.notices.untold). Not by an rk that a hook started
    (RK_HOOK_CALL)."""
    if repo is None or _by_hook(argv):
        persistence.repair.REPAIRS.take()
        return
    said: dict[str, str] = importing.notices.untold(repo)
    if said:
        sys.stdout.flush()
        print("\n".join(said), file=sys.stderr)
        importing.notices.told(repo, said.values())


# ---- one function for each file that has commands -----------------------------------
# `argv` starts with the command's name. A folder loads a file when it is first used (a
# hook loads no ledger).


def _migrate(argv: list[str]) -> int:
    """rk migrate."""
    return migrations.command.main(argv[1:])


def _story(argv: list[str]) -> int:
    """rk story and rk trace."""
    rc: int = trace.story.main(argv)
    _inbox_notice(argv[1:])
    return rc


def _ledger_or_notes(argv: list[str]) -> int:
    """A command of the ledger, a note or the inbox."""
    rc: int = (
        entries.notes.main(argv) if argv[0] in NOTES_COMMANDS else ledger.cli.main(argv)
    )
    if argv[0] != "brief-check":  # its output is the hook's refusal text
        _inbox_notice(argv[1:])
    return rc


def _trail(argv: list[str]) -> int:
    """rk trail."""
    rc: int = git.trail.main(argv[1:])
    _inbox_notice(argv[1:])
    return rc


def _caps(argv: list[str]) -> int:
    """rk caps: the capability files (W6)."""
    return harness.main(argv[1:], project.config.sandbox_off(Path.cwd()))


def _handoff(argv: list[str]) -> int:
    """rk handoff snapshot: what the PreCompact hook writes (W3)."""
    if argv[1:] in HANDOFF_HELP_CALLS:  # DB-269: help exits 0, as elsewhere
        print(HANDOFF_HELP)
        return 0
    return hook.handoff_files.snapshot_main(argv[1:], _inproc)


def _task_brief(argv: list[str]) -> int:
    """rk task-brief: a teammate's brief (W8, D-417)."""
    return agents.brief.main(argv[1:], kit.tiers.repo_tier)


def _guide(argv: list[str]) -> int:
    """rk guide: the guide topics (W5)."""
    return agents.guide.main(argv[1:])


def _ui(argv: list[str]) -> int:
    """rk ui: the local viewer."""
    return viewer.server.main(argv[1:])


def _sandbox(argv: list[str]) -> int:
    """rk run: one sandboxed command (DB-254)."""
    return agents.sandbox.main(argv[1:], project.config.sandbox_off)


def _browser(argv: list[str]) -> int:
    """rk browser: pages in Orca's browser (D-711)."""
    return agents.browser.main(argv[1:])


def _semantic(argv: list[str]) -> int:
    """rk semantic: the meaning-based search; no hook loads it (D-303)."""
    return search.semantic.main(argv[1:])


def _hook(argv: list[str]) -> int:
    """rk hook: the hooks' rules."""
    return hook.main.main(argv[1:])


def _session(argv: list[str]) -> int:
    """rk session-start and rk pointers: the texts the hooks print (I4, I5)."""
    return hook.start_text.main(argv, _inproc)


def _inproc(argv: list[str], merge: bool) -> tuple[int, str]:
    """`rk <argv>` in this process: (exit code, its stdout, with its stderr in
    write order when `merge`) for session-start (doctor, list, recent) and
    handoff snapshot (token, list, recent)."""
    import contextlib

    out: io.StringIO = io.StringIO()
    err: io.StringIO = out if merge else io.StringIO()
    saved: list[str] = sys.argv
    sys.argv = [saved[0], *argv]
    rc: int
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = main()
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else int(e.code is not None)
            except Exception:  # noqa: BLE001 - as a child that died: its output only
                rc = 1
    finally:
        sys.argv = saved
    return rc, out.getvalue()


def _ledger_names() -> list[str]:
    """ledger's and notes' commands; none for a hook, which has no ledger loaded
    (above) and needs only the "hook" entry of RUN."""
    if sys.argv[1:2] == ["hook"]:
        return []
    return sorted({*ledger.constants.COMMANDS, *NOTES_COMMANDS})


# `rk <name>` starts RUN[name]
RUN: dict[str, Callable[[list[str]], int]] = {
    "migrate": _migrate,
    **dict.fromkeys(_ledger_names(), _ledger_or_notes),
    **dict.fromkeys(RECALL_COMMANDS, _ledger_or_notes),
    **dict.fromkeys(STORY_COMMANDS, _story),
    "trail": _trail,
    "caps": _caps,
    "handoff": _handoff,
    "task-brief": _task_brief,
    "guide": _guide,
    "ui": _ui,
    "run": _sandbox,
    "browser": _browser,
    "semantic": _semantic,
    "hook": _hook,  # `main` starts it, before anything else
    **dict.fromkeys(SESSION_COMMANDS, _session),
}


# ---- the command line ---------------------------------------------------------------


def _fit_stdio() -> None:
    """A character that the output cannot show never ends a command, which may have
    written its entry by then: its code (\\U0001f600) stands for it. Windows and a hook,
    which reads UTF-8, get UTF-8 both ways and \\n."""
    # a Windows pipe (a hook, a status line) gets the code page by default, which cannot
    # print most ledger titles, and stdin (the brief check's JSON) is decoded with it;
    # Git's bash keeps the \r of a \r\n in $(rk ...), a path would end in it
    utf8: bool = ledger.constants.WINDOWS or bool(os.environ.get("RK_HOOK_CALL"))
    for s in (sys.stdin, sys.stdout, sys.stderr):
        if not isinstance(s, io.TextIOWrapper):
            continue
        if not utf8:
            if s is not sys.stdin and s.errors == "strict":
                s.reconfigure(errors="backslashreplace")
        else:
            given: bool = s is sys.stdin
            s.reconfigure(  # a byte on stdin that is not UTF-8: brief-check refuses it
                encoding="utf-8", errors="surrogateescape" if given else "replace",
                newline=None if given else "\n",
            )


def _vibe_session_env() -> None:
    """In a Vibe shell (VIBE_SESSION set) without an RK_SESSION_ID: take the Vibe
    session's id from the parent-process lookup into RK_SESSION_ID, so every reader
    (ledger, the hooks' snapshot verb) works unchanged. Found nothing: drop the ids
    another tool left in the environment, so none of them is taken for this session
    (0.3.5 W3; the plan's T1 replaces the second copy of the lookup in the hooks)."""
    if not os.environ.get("VIBE_SESSION"):
        return
    if os.environ.get("RK_SESSION_ID", "").strip():
        return
    sid: str = project.session.vibe_session()
    if sid:
        os.environ["RK_SESSION_ID"] = sid
        return
    for var in ("OPENCODE_SESSION_ID", "CODEX_THREAD_ID", "CLAUDE_CODE_SESSION_ID"):
        os.environ.pop(var, None)


def _drop_who(argv: list[str]) -> list[str]:
    """`argv` without `--who NAME` for a command that does not read it (DB-287:
    teammates add it to every rk command). The ledger and recall commands, trail,
    task-brief, browser and the note and inbox writes parse it themselves. Kept, so an
    error as before: a --who before the command, one without a name, and all after `--`
    (`rk run`'s command)."""
    if not argv or argv[0].startswith("-"):
        return argv
    if argv[0] != "hook" and argv[0] in (  # for a hook the ledger is not loaded
        *ledger.constants.COMMANDS, *RECALL_COMMANDS, "task-brief", "trail", "browser"
    ):
        return argv
    end: int = argv.index("--") if "--" in argv else len(argv)
    out: list[str] = []
    i: int = 0
    while i < end:
        if argv[i] == "--who" and i + 1 < end and argv[i + 1][:1] != "-":
            i += 2
            continue
        if not argv[i].startswith("--who="):
            out.append(argv[i])
        i += 1
    if argv[0] in NOTES_COMMANDS and {"add", "take", "dismiss"} & set(out):
        return argv  # a write; a read with such a word fails on --who, never misnames
    return out + argv[end:]


def _init(a: argparse.Namespace) -> int:
    """rk init: the kit's files in a new repo."""
    kinds: list[str] = [k.strip() for k in a.kinds.split(",") if k.strip()]
    return kit.setup.cmd_init(a.repo_dir, kinds, a.mode, a.git, a.pm)


# what `rk --help` shows, one line per command; test_rk compares it with the commands
# of `_parser`, so a new one cannot be left out
OVERVIEW: dict[str, dict[str, str]] = {
    "entries": {
        "add": "log a task, decision, debt, event, stage, ...",
        "start": "take up work",
        "staged": "work done, not landed yet",
        "commit": "commit what is staged, or named files, for these entries",
        "land": "staged work has landed",
        "close": "work is done",
        "drop": "it will not be done",
        "shelve": "known, not planned now",
        "reopen": "open it again",
        "set": "correct or add to an entry",
        "supersede": "replace a decision",
        "check-again": "what rested on a decision that fell",
        "pin": "put an entry at the head of every brief",
        "unpin": "take that back",
    },
    "stages": {
        "stage-open": "open a planned stage",
        "stage-claim": "take over an open stage",
        "stage-unclaim": "pause a stage",
        "stage-rename": "give a stage another name",
        "stage-result": "store the result and its check",
        "stage-close": "close a stage",
        "stage-sessions": "the sessions that worked on a stage",
        "token": "this session's mark for file names",
    },
    "search": {
        "find": "ranked search over all entries",
        "inforce": "the decisions that count",
        "search": "search by text, label, source or file",
        "list": "the open entries",
        "show": "entries in full",
        "recent": "what was written last",
        "trace": "why an entry, file or commit exists",
        "story": "the project, stage by stage",
        "trail": "what lacks a task, a decision or a commit",
        "brief": "the decisions a session starts with",
        "focus": "where this session stands",
        "index": "the search index",
        "semantic": "search by meaning, on or off",
    },
    "viewer": {
        "ui": "the ledger in the browser",
        "note": "notes beside the ledger",
        "inbox": "the user's suggestions",
        "render": "write STATUS.md anew",
    },
    "agents": {
        "task-brief": "write a teammate's brief",
        "brief-check": "check such a brief",
        "run": "one command in a sandbox",
        "browser": "web pages in Orca's browser",
        "guide": "the long texts, by topic",
        "caps": "what the agent tool in use can do",
        "handoff": "write a snapshot before a compaction",
        "teardown": "remove finished worktrees and branches",
        "session-start": "for hooks: the text a session starts with",
        "pointers": "for hooks: decisions about a prompt or file",
        "hook": "for hooks: their rules",
    },
    "setup": {
        "init": "set up a repo",
        "add-kind": "add a kind of project",
        "upgrade": "from light to full mode",
        "sync": "bring the rule files up to date",
        "global-rules": "rk's note in the user's CLAUDE.md",
        "migrate": "move the ledger to its newer form",
        "import": "take in older history",
        "doctor": "check the ledger",
        "reref": "follow moved files",
    },
}
EPILOG: str = (
    "--who NAME after a command says who writes; rk --version prints the version.\n"
    "More: rk <command> --help, rk guide <topic>"
)


def _overview() -> str:
    """The lines of OVERVIEW, the group's name before its first one."""
    return "\n".join(
        f"{'' if k else group:<8}{name:<16}{words}"
        for group, names in OVERVIEW.items()
        for k, (name, words) in enumerate(names.items())
    )


def _parser() -> argparse.ArgumentParser:
    """The options of the commands that write the kit's files, each with its `start`,
    and the names of all others, which `_main` has started already."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk", usage="rk <command> [options]", description=_overview(),
        epilog=EPILOG, add_help=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("-h", "--help", action="help", help=argparse.SUPPRESS)
    # OVERVIEW is the list; `prog` keeps the usage above out of each command's own
    sub = p.add_subparsers(
        dest="cmd", required=True, prog="rk", help=argparse.SUPPRESS
    )
    c: argparse.ArgumentParser = sub.add_parser("init")
    c.add_argument("repo_dir", nargs="?", type=Path, default=Path.cwd())
    c.add_argument(
        "--kinds", required=True, help="comma list: " + ",".join(kit.files.KINDS)
    )
    c.add_argument("--mode", required=True, choices=kit.setup.MODES)
    c.add_argument("--git", default="user", choices=tuple(kit.files.GIT_POLICIES))
    c.add_argument("--pm", choices=kit.setup.PM_MODES)
    c.set_defaults(start=_init)
    c = sub.add_parser("add-kind")
    c.add_argument("repo_dir", type=Path)
    c.add_argument("kind")
    c.set_defaults(start=lambda a: kit.setup.cmd_add_kind(a.repo_dir, a.kind))
    c = sub.add_parser("upgrade")
    c.add_argument("repo_dir", nargs="?", type=Path, default=Path.cwd())
    c.set_defaults(start=lambda a: kit.setup.cmd_upgrade(a.repo_dir))
    c = sub.add_parser("sync")
    c.add_argument("repo_dir", nargs="?", type=Path, default=Path.cwd())
    c.add_argument("--write", action="store_true")
    c.add_argument("--accept-drop", action="store_true")
    c.add_argument("--pm", choices=kit.setup.PM_MODES)
    c.add_argument("--git", default=None, choices=tuple(kit.files.GIT_POLICIES))
    c.set_defaults(start=lambda a: kit.sync.cmd_sync(
        a.repo_dir, a.write, a.accept_drop, a.pm, a.git
    ))
    c = sub.add_parser("global-rules")
    c.add_argument("--claude-md", type=Path, default=Path("~/.claude/CLAUDE.md"))
    c.add_argument("--write", action="store_true")
    c.set_defaults(start=lambda a: kit.sync.cmd_global_rules(
        a.claude_md.expanduser(), a.write
    ))
    for name in RUN:  # listed here for the help
        sub.add_parser(name, add_help=False)
    return p


def main() -> int:
    """One rk command. A second ledger file that a cloud service left is joined first
    (D-646, persistence.importing.copies.join_copies), and a stage's LEDGER.md that git
    joined from two
    computers' is made anew (operations.stages.record.remake_joined). A number that two
    computers used for different entries is repaired on the way (D-642,
    persistence.repair.end_doubles). A hook does none of this: it has its
    own session id in its
    input and goes to hook/main.py at once."""
    argv: list[str] = sys.argv[1:]
    if argv[:1] == ["hook"]:
        return RUN["hook"](_drop_who(argv))
    outer: bool = (
        persistence.repair.REPAIRS.start()
    )  # not a command that runs within another
    repo: Path | None = None
    try:
        if outer and argv and argv[0] not in UNTOLD_BY:
            repo = _ledger_repo(argv)
        return _main(repo)
    finally:
        if outer:
            persistence.repair.REPAIRS.stop()
            _tell(repo, argv)


def _main(joins: Path | None) -> int:
    """The command in sys.argv; first a ledger of an older form in the repo `joins` is
    refused, its second ledger files are joined, and the records that git joined are
    made anew."""
    _fit_stdio()
    sys.argv = [*sys.argv[:1], *_drop_who(sys.argv[1:])]
    if sys.argv[1:] == ["--version"]:  # I1, R7: the hook compares it with plugin.json
        print(f"rk {ledger.errors.kit_version()}")
        return 0
    _vibe_session_env()
    if joins is not None:
        name, *words = sys.argv[1:]
        if name in RUN and name not in UNMOVED_TOO and not {"-h", "--help"} & {*words}:
            try:
                jsonl.weekly.refuse_unmoved(joins)
            except jsonl.weekly.Unmoved as e:  # before anything is read or written
                print(f"error: {e}")
                return 1
        by_hook: bool = _by_hook(sys.argv[1:])
        persistence.repair.REPAIRS.keep(importing.copies.join_copies(joins, by_hook))
        persistence.repair.REPAIRS.keep(stages.record.remake_joined(joins))
    return _run(sys.argv[1:])


def _run(argv: list[str]) -> int:
    """The command `argv`. Says what every command may meet and none has to know: an
    index that cannot be read, and any error after its change is in the ledger."""
    name: str = argv[0] if argv else ""
    try:
        try:
            if name in RUN:
                return RUN[name](argv)
            a: argparse.Namespace = _parser().parse_args()
            return a.start(a)
        finally:  # here, as Python's own flush at the end is past every `except`
            print(end="", flush=True)
    except BrokenPipeError as e:  # who read the output is gone, as with `| head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        if persistence.repair.wrote():
            return persistence.writing.broke_off(e, name)
        return 1
    except Exception as e:
        if persistence.repair.wrote():
            return persistence.writing.broke_off(e, name)
        if not (said := sqlite.database.index_error(e)):
            raise
        sqlite.database.doubt(e)
        print(said)
        return 1


if __name__ == "__main__":
    sys.exit(main())

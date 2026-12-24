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
"""

from __future__ import annotations

import argparse
import difflib
import errno
import functools
import hashlib
import importlib
import itertools
import json
import math
import os
import posixpath
import re
import shutil
import string
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta
from fractions import Fraction
from pathlib import Path, PurePath
from types import ModuleType
from typing import Any, BinaryIO, TypeVar

_T = TypeVar("_T")
LEDGER_REL: str = "pm/ledger.jsonl"
# one record per session and teammate, appended by the hooks (hook.py SESSIONS_REL);
# never in git: its folder holds its own .gitignore (`*`), its paths name the home
# folder (D-539)
SESSIONS_REL: str = "pm/sessions/records.jsonl"
BIG_TRANSCRIPT: int = 100_000_000  # bytes: the close guide's size check (push limit)
STATUS_REL: str = "pm/STATUS.md"
STAGE_RECORD: str = "LEDGER.md"  # in the stage folder, written by stage-close
WINDOWS: bool = sys.platform == "win32"  # tests set it to run the Windows paths
# Windows locks byte ranges, and such a lock is mandatory: another handle cannot
# read the locked bytes. So the ledger lock is one byte far past any real ledger
# size (load() and the viewer read without the lock), below 2**31 in case the C
# runtime takes a 32-bit offset.
WIN_LOCK_OFFSET: int = 2**31 - 2
WIN_POLL_S: float = 0.05  # wait between tries: for the lock, a replace on Windows
WIN_REPLACE_TRIES: int = 40  # about 2 s for an editor or scanner to let go
LOCK_SAY_S: float = 2.0  # rk then says that it waits for another rk's lock
LOCK_MAX_S: float = 60.0  # and then gives up: the other rk may be stopped
OPEN_TRIES: int = 5  # how often rk opens a ledger that is replaced meanwhile
GIT_MAX_S: float = 5.0  # how long a write waits for git, whose lock may be a dead one
GIT_QUIET_S: float = 0.5  # git is done when its folder has not changed for so long
REPLACED: str = (
    f"{LEDGER_REL} was replaced meanwhile (by git or a sync service): nothing was "
    "written; run the command again"
)
# line 2 of the record of a reopened stage: which close the record is of
RECORD_MARK: str = "<!-- rk:stage-record {sid} close {end} -->"
RECORD_MARK_RE: re.Pattern[str] = re.compile(
    r"^<!-- rk:stage-record \S+ close [0-9]+ -->$", re.M
)
STATUSES: tuple[str, ...] = (
    "open", "running", "staged", "done", "dropped", "superseded", "planned",
    "shelved",
)
OPEN_STATUSES: tuple[str, ...] = ("open", "running", "staged")  # not done
# the `ev` values fold knows
EVENTS: tuple[str, ...] = ("add", "set", "claim", "renumber")
ON_HEX: int = 8  # of the 16 digits of a line key, what `on` holds of it
# the fields, beside `links`, whose ids move with an entry that gets another number, as
# do the records at the end of each sentence of `result` (`_records`)
ID_FIELDS: tuple[str, ...] = ("stage", "supersedes", "superseded_by", "follows")
ID_LISTS: tuple[str, ...] = (  # several ids as text, "T-5, DB-3" (`_ids_of`)
    "then", "why_from", "turns", "signed_off"
)
BUILTIN_TYPES: dict[str, str] = {
    "task": "T",
    "decision": "D",
    "deferred": "DF",
    "fetch": "F",
    "debt": "DB",
    "handoff": "H",
    "stage": "S",
    "event": "E",  # D-641; `known_types`: a project's own declaration wins
}
ID_RE: re.Pattern[str] = re.compile(r"^([A-Z]{1,3})-([1-9][0-9]*)$")
TYPE_DECL_RE: re.Pattern[str] = re.compile(
    r"^<!-- rk:type ([a-z][a-z0-9-]*) ([A-Z]{1,3}) -->$"
)
NAME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_.-]+$")
LABEL_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_./-]{1,40}$")
TOKEN_SEP_RE: re.Pattern[str] = re.compile(r"[\s,]+")
RULE_WORD_RE: re.Pattern[str] = re.compile(r"\b(always|never|only)\b", re.I)
STAGE_RE: re.Pattern[str] = re.compile(
    r"^[0-9]{2,}[a-z]?-[a-z][a-z0-9]*-[A-Za-z0-9_.-]+$"
)
STAGE_FORM: str = "NN[letter]-<kind>-<topic>, e.g. 03b-paper-scan"
PLAN_RE: re.Pattern[str] = re.compile(r"^[a-z][a-z0-9]*-[A-Za-z0-9_.-]+$")
PLAN_FORM: str = "<kind>-<topic>, e.g. paper-scan"
# the subfolders of template/AGENTS.md 3.2 (pinned by test_stage_dirs_match_agents)
STAGE_DIRS: tuple[str, ...] = ("deliverables", "notes", "code", "chat")
NOTE_KEYS: str = (  # T-422: the task note form, ready to paste once filled in
    '--note "DELIVERABLE: <artifact at exact path> NOT IN SCOPE: <what to leave '
    'alone> CHECK: <command or none>"'
)
TASK_NOTE: str = (
    "add task needs --note: the deliverable and its scope, one to three lines "
    "(what comes out and where, what is not in it); the title alone does not "
    f"explain the task later; add it as:\n  {NOTE_KEYS}"
)
NO_DESC: str = (  # DB-106, D-162: add and supersede, imports exempt
    "an entry needs --desc: full sentences for a human reader (what, why, which "
    "files in words); --note stays the agent trace"
)
THEN_FORMS: str = (  # D-636: what follows from a decision, one of three
    'the entries that carry it out (T-5,DB-3), "later:<where it goes on>" or '
    '"nothing:<why>"; --then-task "<title>" makes a task'
)
THEN_TYPES: tuple[str, ...] = ("task", "debt", "deferred", "stage")
NOT_RECORDED: str = "not recorded then"  # a field an older kit or an import lacks
NOT_CHECKED: str = "done, not checked"  # D-639: finished without --checked
COMMANDS: frozenset[str] = frozenset(
    {
        "add", "start", "close", "drop", "shelve", "reopen", "set", "supersede",
        "list", "show", "search", "recent", "render", "stage-close", "brief-check",
        "import", "doctor", "reref", "stage-open", "stage-rename", "staged", "land",
        "stage-claim", "stage-unclaim", "stage-sessions", "token", "teardown",
        "stage-result",
    }
)
WHY_FORMS: str = (  # T-508: what a stage needs when it opens
    "--why TEXT (one or two sentences, in the user's words when they gave a reason), "
    "--why-by user|agent (whose words they are) and --from D-n[,D-n] (the decisions "
    "it comes from)"
)
STAGE_FIELDS: tuple[str, ...] = (  # why a stage was opened, what came of it
    "why", "why_by", "why_from", "result", "result_by", "result_check", "check_by",
    "turns", "unchecked", "signed_off", "corrections",
)
DRAFT_KEYS: tuple[str, ...] = ("result_key", "check_key")  # `_checks_another`
CHECK_FIELDS: tuple[str, ...] = ("result_check", "check_by", "check_key", "unchecked")
RESULT_MAX: int = 5  # sentences of a result
TURNS_MAX: int = 7
SENTENCE_RE: re.Pattern[str] = re.compile(r"(.*?)\s*\(([^()]*)\)(\.?)")
VERDICT_RE: re.Pattern[str] = re.compile(r"supported|(?:too strong|wrong):\s*\S.*")
BRIEF_RE: re.Pattern[str] = re.compile(r"^[ \t]*DELIVERABLE:", re.M)
TASK_LINE_RE: re.Pattern[str] = re.compile(r"^[ \t]*TASK:(.*)$", re.M)
ANY_ID_RE: re.Pattern[str] = re.compile(r"\b[A-Z]{1,3}-[1-9][0-9]*\b")
PLACEHOLDER_RE: re.Pattern[str] = re.compile(r"<[^<>]*>")  # a whole --desc "<...>"
HINT: str = (
    "fix the line by hand outside Claude (agents' edits of the ledger are blocked)"
)
HINT_AGENT: str = (  # off Claude Code (DB-251, D-489): `_hint`
    "fix the line by hand, outside the agent (agents' edits of the ledger are blocked)"
)
NEWER: str = "a newer research-kit may have written it: update the plugin"  # D-217
STR_FIELDS: tuple[str, ...] = (
    "type", "title", "status", "owner", "stage", "note", "desc", "branch"
)
LIST_FIELDS: tuple[str, ...] = ("links", "refs", "commits")
FILE_STATUSES: tuple[str, ...] = ("A", "M", "D", "R")
FILE_KEYS: tuple[str, ...] = ("path", "old", "status", "add", "del", "commit")
# names the git reads of rk take (branch, base): no option, no space (DB-89)
GITNAME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*$")
HASH_RE: re.Pattern[str] = re.compile(r"^[0-9a-fA-F]{4,40}$")
LIST_LIMIT: int = 30
SEARCH_LIMIT: int = 20
LINE_MAX: int = 80
TITLE_MAX: int = 160
LIST_MAX_BYTES: int = 2600  # proposed bound (spec 9), pinned by test_list_size_bound
RECENT_DECISIONS: int = 5
SCRIPT: Path = Path(__file__).resolve()
KIT_VERSION: Path = SCRIPT.parents[1] / "VERSION"
TEMPLATE_DIR: Path = SCRIPT.parents[1] / "template"
SID_ENV: str = "CLAUDE_CODE_SESSION_ID"
RK_SID_ENV: str = "RK_SESSION_ID"  # set by the hooks; read first (arch1-r6 I6)
# the session id lookup order; hook.py keeps its own copy (D-288), a test compares
SID_CHAIN: tuple[str, ...] = (
    RK_SID_ENV, "OPENCODE_SESSION_ID", "CODEX_THREAD_ID", SID_ENV
)
VIBE_WALK_MAX: int = 20  # parent pids `vibe_session` looks at
SID_NAMES: str = (  # messages
    "RK_SESSION_ID, OPENCODE_SESSION_ID, CODEX_THREAD_ID or CLAUDE_CODE_SESSION_ID"
)
# stamp on line 1 of AGENTS.md and kind files (rk.py sync reads the same)
STAMP_RE: re.Pattern[str] = re.compile(
    r"<!-- (?:research-kit|research-kit-kind \S+|paper-playbook): (\S+) -->"
)
GIT_READ: frozenset[str] = frozenset(  # the only git subcommands the tool runs
    {"status", "diff", "ls-files", "check-ignore", "show", "rev-parse", "log",
     "patch-id"}
)
WASTE_DIRS: tuple[str, ...] = ("pm/waste/", "WASTE/")
# refs the kit prescribes into a folder its .gitignore block ignores on purpose
# (stage chat archive, research-kit skill mode close, checklist step 6:
# transcripts stay local): no finding.
# pm/reviews/ (older repos; team reviews now go to pm/logs/team/) stays a finding.
KIT_IGNORED_RE: re.Pattern[str] = re.compile(r"^pm/stages/[^/]+/chat(/|$)")
# rule files the local-only exclude block hides on purpose (rk.py _EXCL_LINES)
RULE_FILES: frozenset[str] = frozenset({"AGENTS.md", "CLAUDE.md"})
# git environment that would point git at another repo or index (crit6 m1);
# the list of `git rev-parse --local-env-vars`
GIT_LOCAL_ENV: tuple[str, ...] = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT", "GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE",
    "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE", "GIT_INDEX_FILE",
    "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE", "GIT_PREFIX",
    "GIT_SHALLOW_FILE", "GIT_COMMON_DIR",
)
NON_PATH_RE: re.Pattern[str] = re.compile(r"^(doi|arxiv):", re.I)
GROUP_CAP: int = 20
RUNNING_MAX_H: int = 24


class LedgerError(Exception):
    """User-facing error; str(e) is the whole message."""


class DuplicateId(LedgerError):
    """Two entries with one number: two computers logged it before a sync (D-642)."""


# rk.py's main sets it: then what reads or writes the ledger first repairs double
# numbers (`mended`, `append`) and leaves the receipts in MENDED for `untold`
REPAIR: bool = False
MENDED: list[str] = []


@dataclass
class Entry:
    id: str
    type: str
    title: str
    status: str
    owner: str
    stage: str
    note: str
    links: list[str]
    refs: list[str]
    created: str
    updated: str
    extra: dict[str, str | bool]
    lines: list[int]
    started: str = ""  # ts of the newest event that set status running
    desc: str = ""  # for humans: full sentences (DB-89); `note` is the agent trace
    # files a task changed (DB-89): {path, old, status A/M/D/R, add, del, commit}
    files: list[dict[str, object]] = field(default_factory=list)
    branch: str = ""  # the task branch the files were read from
    commits: list[str] = field(default_factory=list)  # short hashes
    claim: str = ""  # an open stage: the session id that claims it (D-153)
    unclaimed: str = ""  # an open stage rk stage-unclaim freed: the old holder


# ---- reading and folding ----------------------------------------------------


def _hint() -> str:
    """The hand-fix hint of a bad ledger line: HINT (it names Claude) under Claude
    Code only, else HINT_AGENT (DB-251; D-489: none too)."""
    return HINT if _detected() == "claude-code" else HINT_AGENT


def _bad(n: int, what: str, hint: str | None = None) -> LedgerError:
    return LedgerError(f"{LEDGER_REL}:{n}: {what}; {hint or _hint()}")


def _worktree_main(gitdir: PurePath) -> PurePath | None:
    """<main> when `gitdir` is <main>/.git/worktrees/<name>; else None, also for a
    path below <name> (a submodule in a worktree)."""
    trees: PurePath = gitdir.parent
    if trees.name != "worktrees" or trees.parent.name != ".git":
        return None
    return trees.parent.parent


def _main_checkout(d: Path) -> Path:
    """The main checkout when `d` is a git worktree whose main checkout holds the
    ledger (`.git` file -> <main>/.git/worktrees/<name>, nothing below it); else
    `d`, e.g. for a submodule, also one inside a worktree. Never runs git."""
    git: Path | None = _git_file(d)
    main: PurePath | None = _worktree_main(git) if git else None
    return Path(main) if main and (Path(main) / LEDGER_REL).is_file() else d


def _git_file(d: Path) -> Path | None:
    """The git folder that the `.git` file in `d` names; None without such a file."""
    git: Path = d / ".git"
    if not git.is_file():
        return None
    try:
        text: str = git.read_text(encoding="utf-8")
        m: re.Match[str] | None = re.match(r"gitdir:[ \t]*(\S.*)", text)
        return (d / m.group(1).strip()).resolve() if m else None
    except (OSError, ValueError):  # not UTF-8, or no path, e.g. a NUL byte in it
        return None


def _git_folder(repo: Path) -> Path | None:
    """The git folder of the checkout that `repo` is in, also as a folder below its
    top; None outside git. Never runs git."""
    for d in (repo, *repo.parents):
        if (d / ".git").is_dir():
            return d / ".git"
        if os.path.lexists(d / ".git"):  # a linked worktree or a submodule
            return _git_file(d)
    return None


def find_repo(start: Path, explicit: bool = False) -> Path:
    """Dir holding pm/ledger.jsonl: `start` itself, or (not explicit) a parent.

    Not explicit: in a git worktree, the main checkout's ledger is the one used,
    also when the worktree has no pm/ (local-only: pm/ is not in git).
    """
    start = start.resolve()
    for d in [start] if explicit else [start, *start.parents]:
        if (d / LEDGER_REL).is_file():
            return d if explicit else _main_checkout(d)
    for d in [] if explicit else [start, *start.parents]:
        if os.path.lexists(d / ".git"):  # the nearest git root: a worktree?
            main: Path = _main_checkout(d)
            if main != d:
                return main
            break
    where: str = "" if explicit else " or above"
    raise LedgerError(
        f"no {LEDGER_REL} in {start}{where}; run rk init or pass --repo"
    )


def _declared(repo: Path) -> list[tuple[str, str]]:
    """(FILE:LINE, line) of each `<!-- rk:type ...` line in pm/kinds/."""
    kinds: Path = repo / "pm" / "kinds"
    return [
        (f"{path.relative_to(repo).as_posix()}:{n}", line)
        for path in (sorted(kinds.glob("*.md")) if kinds.is_dir() else [])
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if line.startswith("<!-- rk:type")
    ]


def own_event(repo: Path) -> str:
    """Where the project declares a type `event` itself ("FILE:LINE declares ..."),
    "" when it does not. That is an ordinary type of its own, and rk's event (D-641)
    does not exist there. A file in pm/kinds/ that cannot be read: nothing counts as
    declared (whoever needs the types gets the error from `known_types`)."""
    try:
        lines: list[tuple[str, str]] = _declared(repo)
    except (OSError, ValueError):  # ValueError: not UTF-8
        return ""
    return next(
        (f"{where} declares {x.rstrip()}" for where, x in lines
         if x.startswith("<!-- rk:type event ")), "",
    )


def known_types(repo: Path) -> dict[str, str]:
    """Builtin types plus `<!-- rk:type <name> <PREFIX> -->` lines in pm/kinds/. A
    project may use the name `event` and the prefix E for itself, as before rk had
    them: rk's event then gives way, or takes the prefix EV."""
    types: dict[str, str] = {k: v for k, v in BUILTIN_TYPES.items() if k != "event"}
    for where, line in _declared(repo):
        m: re.Match[str] | None = TYPE_DECL_RE.match(line.rstrip())
        if m is None:
            raise LedgerError(
                f"{where}: malformed type declaration {line.strip()!r}; "
                "want <!-- rk:type <name> <PREFIX> -->"
            )
        name, prefix = m.group(1), m.group(2)
        if name in types or prefix in types.values():
            raise LedgerError(
                f"{where}: type '{name}' or prefix '{prefix}' already in use"
            )
        types[name] = prefix
    if "event" not in types:
        free: list[str] = [BUILTIN_TYPES["event"], "EV"]
        free += [f"EV{c}" for c in string.ascii_uppercase]
        types["event"] = next(p for p in free if p not in types.values())
    return types


def check_type(name: str, types: dict[str, str]) -> str:
    if name in types:
        return name
    close: list[str] = difflib.get_close_matches(name, list(types), n=1)
    hint: str = f"; did you mean '{close[0]}'?" if close else ""
    raise LedgerError(f"unknown type '{name}'; known: {', '.join(types)}{hint}")


def _a(typ: str) -> str:
    """A type with its article, for messages."""
    return f"{'an' if typ[0] in 'aeiou' else 'a'} {typ}"


def _rows(raw: bytes) -> list[tuple[int, dict[str, object]]]:
    """(line number, line) of each line, as they stand in the file. The same line a
    second time does not count: git can write one twice (a merge pull, then a rebase
    pull with lines not committed, D-654). Accepted loss: a change that an older kit
    wrote twice within one second, with another one between, counts once (`_date`
    sees to it that this kit writes no such line)."""
    out: list[tuple[int, dict[str, object]]] = []
    seen: set[bytes] = set()
    raw = raw.removeprefix(b"\xef\xbb\xbf")  # an editor's BOM (bughunt L4)
    for n, bline in enumerate(raw.split(b"\n"), 1):
        bline = bline.strip()
        if not bline or bline in seen:
            continue
        seen.add(bline)
        try:
            obj: object = json.loads(bline.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise _bad(n, "not a JSON line") from None
        if not isinstance(obj, dict):
            raise _bad(n, "not a JSON object")
        out.append((n, obj))
    return out


# A half character: what json reads from a cut emoji, and Python from a byte on the
# command line that is not UTF-8. No file and no terminal takes it.
HALF_RE: re.Pattern[str] = re.compile("[\ud800-\udfff]")
HALF_LINE_RE: re.Pattern[bytes] = re.compile(rb"\\u[dD][89a-fA-F]")  # or an emoji


def _has_half(val: object) -> bool:
    return HALF_RE.search(json.dumps(val, ensure_ascii=False)) is not None


def _refuse_half(ev: dict[str, object]) -> None:
    """Refuses a new line `ev` with a half character in one of its texts."""
    f: object = ev["f"]
    assert isinstance(f, dict)
    for key, val in f.items():
        if _has_half(val):
            raise LedgerError(
                f"the {key} of {ev['id']} holds a character that is not valid UTF-8 "
                "(a cut emoji, or a byte of another encoding): nothing was written; "
                "type that text again and repeat the command"
            )


def _readable(
    raw: bytes, events: list[tuple[int, dict[str, object]]]
) -> list[tuple[int, dict[str, object]]]:
    """`events` of the ledger `raw` with a ? for each half character, which an older
    kit took. Only after `_renumbered`: a line_key is made of the text as written."""
    if not HALF_LINE_RE.search(raw):
        return events
    lines: list[bytes] = raw.split(b"\n")
    out: list[tuple[int, dict[str, object]]] = []
    for n, ev in events:
        if HALF_LINE_RE.search(lines[n - 1]) and _has_half(ev):
            ev = json.loads(HALF_RE.sub("?", json.dumps(ev, ensure_ascii=False)))
        out.append((n, ev))
    return out


def _parse(raw: bytes) -> list[tuple[int, dict[str, object]]]:
    """The lines of a ledger, each entry under the number it has now, in the order of
    their times (`_by_time`): the number of a line is its place in the file, and says
    nothing about earlier or later once git has put two computers' lines together."""
    return _by_time(_readable(raw, _renumbered(_rows(raw))))


def read_events(repo: Path) -> list[tuple[int, dict[str, object]]]:
    events: list[tuple[int, dict[str, object]]]
    try:
        events = _parse((repo / LEDGER_REL).read_bytes())
    except LedgerError:
        if not _git_at_work(repo):  # a line broken by hand: said at once
            raise
        _let_git_finish(repo, time.monotonic() + GIT_MAX_S)  # git wrote half a file
        events = _parse((repo / LEDGER_REL).read_bytes())
    if mended(repo, events):
        events = _parse((repo / LEDGER_REL).read_bytes())
    return events


# ---- one number for two entries (T-501, D-642) ------------------------------
# Two computers log T-12 before a sync, and git keeps the lines of both. The later
# entry gets the next free number through a renumber line; no line is changed. An
# entry is known by the line_key of its add, whatever its number: every line says
# with `on` which entries it means, so it follows them wherever it stands.


def line_key(ev: dict[str, object]) -> str:
    """A ledger line's name, from its content: the same on every computer. Without
    `on`: the adds of one write may name each other."""
    plain: dict[str, object] = {k: v for k, v in ev.items() if k != "on"}
    text: str = json.dumps(plain, sort_keys=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:16]


def _time(ev: dict[str, object]) -> float | None:
    """The time of a line in seconds; None when it cannot be read or has no zone."""
    try:
        at: datetime = datetime.fromisoformat(str(ev.get("ts")))
    except ValueError:
        return None
    return at.timestamp() if at.tzinfo else None


def _when(ev: dict[str, object]) -> tuple[float, str]:
    """Sort key: the earlier line first, in the same order on every computer."""
    return _time(ev) or 0.0, line_key(ev)


def _ids_of(then: object) -> list[str]:
    """The ids of a decision's `then`; [] for "later: ...", "nothing: ..." or none."""
    ids: list[str] = str(then).split(", ")
    return ids if all(ID_RE.match(i) for i in ids) else []


def _records(sentence: str) -> re.Match[str] | None:
    """SENTENCE_RE on one line of a stage's `result` that ends with its records, "...
    released (T-5, D-3)": group 2 holds their ids; None without such a list."""
    m: re.Match[str] | None = SENTENCE_RE.fullmatch(sentence)
    if m and m[1] and all(ID_RE.match(x.strip()) for x in m[2].split(",")):
        return m
    return None


def _named(ev: dict[str, object]) -> list[str]:
    """The ids a line names as entries: its own, `links`, ID_FIELDS, ID_LISTS and the
    records of a `result` (a note or another text that holds an id does not count)."""
    f: object = ev.get("f")
    if not isinstance(f, dict):
        return []
    links: object = f.get("links")
    found: list[object] = [
        ev.get("id"), *(links if isinstance(links, list) else []),
        *(i for k in ID_LISTS for i in _ids_of(f.get(k))),
        *(f.get(k) for k in ID_FIELDS),
        *(i for x in str(f.get("result", "")).splitlines()
          if (m := _records(x)) for i in ANY_ID_RE.findall(m[2])),
    ]
    return list(dict.fromkeys(
        x for x in found if isinstance(x, str) and ID_RE.match(x)
    ))


def _on(ev: dict[str, object]) -> dict[str, str]:
    """`on` of a line; {} for one of an older kit."""
    on: object = ev.get("on")
    return {k: str(v) for k, v in on.items()} if isinstance(on, dict) else {}


def _reread(ev: dict[str, object], now: dict[str, str]) -> dict[str, object]:
    """`ev` with other numbers (old -> new) wherever it names entries (`_named`)."""

    def new(x: object) -> object:
        return now.get(x, x) if isinstance(x, str) else x

    f: object = ev["f"]
    assert isinstance(f, dict)
    out: dict[str, object] = {k: new(v) if k in ID_FIELDS else v for k, v in f.items()}
    if isinstance(f.get("links"), list):
        out["links"] = [new(x) for x in f["links"]]
    for k in ID_LISTS:
        if _ids_of(f.get(k)):
            out[k] = ", ".join(now.get(i, i) for i in _ids_of(f[k]))
    if f.get("result"):
        said: list[str] = str(f["result"]).splitlines()
        for n, x in enumerate(said):
            if m := _records(x):  # the words before them are text and stay
                ids: str = ANY_ID_RE.sub(lambda i: now.get(i[0], i[0]), m[2])
                said[n] = x[:m.start(2)] + ids + x[m.end(2):]
        out["result"] = "\n".join(said)
    return {**ev, "id": new(ev["id"]), "f": out}


def _move(n: int, ev: dict[str, object]) -> tuple[str, str, list[str]]:
    """(old number, new number, line keys) of a renumber line. The first key is that
    of the moved entry's add, the others those of lines without `on` that mean it."""
    old: object = ev.get("id")
    f: object = ev.get("f")
    to, lines = (f.get("to"), f.get("lines")) if isinstance(f, dict) else (None, None)
    if not (
        isinstance(old, str) and ID_RE.match(old)
        and isinstance(to, str) and ID_RE.match(to) and _num(to) > _num(old)
        and isinstance(lines, list) and lines and all(isinstance(x, str) for x in lines)
    ):
        raise _bad(
            n, 'a renumber line needs an id, a higher id in "to" and line keys in '
            '"lines"', _hint_for(ev.get("kit"))
        )
    return old, to, lines


# (line number, line, an id in it, the entry rk takes it for, the others it may mean)
Guess = tuple[int, dict[str, object], str, str, list[str]]


def _renumbered(
    rows: list[tuple[int, dict[str, object]]], guessed: list[Guess] | None = None
) -> list[tuple[int, dict[str, object]]]:
    """`rows` as the renumber lines among them say, wherever they stand: each line
    under the number its entries have now; a renumber line itself becomes a change of
    the moved entry, f {"was": "T-12 until <time>"} (`numbers_before` reads it). Of two
    renumber lines that move one entry from the same number (both computers repaired),
    the earlier one counts. `guessed` gets the lines that do not say (`on`) which entry
    they mean, when their session is not that of the entry they count for alone."""
    moves: list[tuple[int, dict[str, object]]] = sorted(
        (x for x in rows if x[1].get("ev") == "renumber"), key=lambda x: _when(x[1])
    )
    if not moves:
        return rows
    step: dict[tuple[str, str], str] = {}  # (entry, a number it had) -> the next one
    means: dict[tuple[str, str], str] = {}  # (line without `on`, id in it) -> entry
    had: dict[str, set[str]] = {}  # entry -> every number it had on some computer
    for n, ev in moves:
        old, to, lines = _move(n, ev)
        entry: str = lines[0][:ON_HEX]
        step.setdefault((entry, old), to)
        for key in lines:
            means.setdefault((key, old), entry)
        had.setdefault(entry, set()).update((old, to))
    now: dict[str, str] = {}  # entry -> its number
    for entry, numbers in had.items():
        to = min(numbers, key=_num)  # the one of its add: a number only goes up
        while (entry, to) in step:
            to = step[entry, to]
        now[entry] = to
    left: set[str] = {old for _, old in step}  # numbers an entry moved away from
    stay: dict[str, tuple[str, object]] = {  # entries added under one, moved or not
        line_key(ev)[:ON_HEX]: (str(ev["id"]), ev.get("sid")) for _, ev in rows
        if ev.get("ev") == "add" and str(ev.get("id")) in left
    }
    out: list[tuple[int, dict[str, object]]] = []
    for n, ev in rows:
        if ev.get("ev") == "renumber":
            entry = _move(n, ev)[2][0][:ON_HEX]
            was: str = ", ".join(sorted(had[entry] - {now[entry]}, key=_num))
            out.append((n, {
                **ev, "id": now[entry], "on": {now[entry]: entry},
                "f": {"was": f"{was} until {ev.get('ts')}"},
            }))  # fmt: skip
            continue
        on: dict[str, str] = _on(ev)
        new: dict[str, str] = {}
        for x in _named(ev):
            entry = on.get(x, "")
            if x in left and entry not in now and entry not in stay:
                entry = means.get((line_key(ev), x), "")
                if guessed is not None and (ev["ev"], ev["id"]) != ("add", x):
                    here: str = now.get(entry, x)
                    may: dict[str, object] = {  # entry (number of now) -> its session
                        now.get(k, x): sid for k, (i, sid) in stay.items() if i == x
                    }
                    others: list[str] = [i for i in may if i != here]
                    sid: object = ev.get("sid") or None
                    sure: bool = bool(sid) and may.get(here) == sid
                    if others and not (sure and sid not in map(may.get, others)):
                        guessed.append((n, ev, x, here, others))
            if entry in now:
                new[x] = now[entry]
        out.append((n, _reread(ev, new) if new else ev))
    return out


def numbers_before(e: Entry, at: float = 0.0) -> list[str]:
    """The numbers that entry `e` had at the time `at` (in seconds) and has no more: []
    for one that never moved or had moved by then (`_renumbered`)."""
    numbers, _, until = str(e.extra.get("was", "")).partition(" until ")
    return numbers.split(", ") if at < (_time({"ts": until}) or 0.0) else []


def holders_of(state: dict[str, Entry], number: str) -> list[str]:
    """The entries that have or had `number`, as their numbers of now, the one that has
    it first."""
    return [
        *([number] if number in state else []),
        *(e.id for e in state.values()
          if "was" in e.extra and number in numbers_before(e)),
    ]  # fmt: skip


def numbers_in(
    raw: bytes, numbers: Iterable[str]
) -> tuple[dict[str, str], set[tuple[str, str]]]:
    """What the ledger `raw` says of the entries that were added under one of
    `numbers`: ({entry: its number}, {(entry, a number it moved away from)}), an entry
    by the start of its line_key. Reads no other line: every commit holds a ledger."""
    some: re.Pattern[bytes] = re.compile(
        b'"(?:renumber|' + "|".join(numbers).encode("ascii") + b')"'
    )
    rows: list[tuple[int, dict[str, object]]] = [
        x for x in _rows(b"\n".join(x for x in raw.split(b"\n") if some.search(x)))
        if x[1].get("ev") in ("add", "renumber")
    ]
    at: dict[str, str] = {
        line_key(old)[:ON_HEX]: str(new["id"])
        for (_, old), (_, new) in zip(rows, _renumbered(rows)) if old["ev"] == "add"
    }
    moves: list[tuple[str, str, list[str]]] = [
        _move(n, ev) for n, ev in rows if ev["ev"] == "renumber"
    ]
    return at, {(lines[0][:ON_HEX], old) for old, _, lines in moves}


def _repair_lines(
    rows: list[tuple[int, dict[str, object]]], who: str
) -> tuple[list[dict[str, object]], list[str]]:
    """The renumber lines that leave each entry of the ledger `rows` a number of its
    own, with a receipt for each. The earlier entry keeps the number. A line without
    `on`, or with one that is the key of no add, goes with the one entry its session
    logged, else with the last one before it (`_guess_lines` tells those)."""
    now: list[tuple[int, dict[str, object]]] = _renumbered(rows)
    adds: dict[str, list[int]] = {}  # number -> the places of its adds in `rows`
    used: set[str] = set()
    for i, ((_, raw), (_, ev)) in enumerate(zip(rows, now)):
        used.add(str(raw.get("id")))
        if raw.get("ev") == "renumber":
            used.add(_move(rows[i][0], raw)[1])
        elif raw.get("ev") == "add":
            adds.setdefault(str(ev.get("id")), []).append(i)
    out: list[dict[str, object]] = []
    said: list[str] = []
    for old, at in adds.items():
        if len(at) < 2:
            continue
        lines: dict[int, list[str]] = {i: [line_key(rows[i][1])] for i in at}
        here: list[int] = [i for i in at if rows[i][1].get("id") == old]
        entries: set[str] = {keys[0][:ON_HEX] for keys in lines.values()}
        for j, (_, raw) in enumerate(rows):
            if (
                not here or j in at or raw.get("ev") == "renumber"
                or old not in _named(raw) or old not in _named(now[j][1])
                or _on(raw).get(old) in entries  # it says so itself
            ):
                continue
            mine: list[int] = [
                i for i in here if raw.get("sid") and
                rows[i][1].get("sid") == raw["sid"]
            ]
            i = mine[0] if len(mine) == 1 else max(
                (i for i in here if i < j), default=here[0]
            )
            lines[i].append(line_key(raw))
        first, *later = sorted(at, key=lambda i: _when(rows[i][1]))
        seen: set[str] = {lines[first][0]}
        for i in later:
            if lines[i][0] in seen:
                continue
            seen.add(lines[i][0])
            to: str = next_id(used, old.split("-")[0])
            used.add(to)
            f: object = rows[i][1].get("f")
            title: object = f.get("title") if isinstance(f, dict) else ""
            out.append(make_event(who, "renumber", old, {"to": to, "lines": lines[i]}))
            said.append(_moved_line([old], title, to))
    return out, said


def _mend(fh: BinaryIO, raw: bytes, who: str) -> tuple[bytes, list[str]]:
    """Under the ledger's lock: appends the renumber lines the ledger `raw` needs;
    (the ledger now, their receipts)."""
    new, said = _repair_lines(_rows(raw), who)
    data: bytes = _line_bytes(raw, new)
    if new:
        _write_whole(fh, data)
        os.fsync(fh.fileno())
    return raw + data, said


def _write_whole(fh: BinaryIO, data: bytes) -> None:
    """Under the ledger's lock: appends `data` or, when the disk is full, nothing. Half
    a line would stop every later command."""
    fd: int = fh.fileno()  # not fh.write: closing it would try the rest once more
    size: int = os.fstat(fd).st_size
    done: int = 0
    try:
        while done < len(data):
            done += os.write(fd, data[done:])
    except OSError:
        os.ftruncate(fd, size)
        raise


def repair_double(repo: Path, who: str) -> list[str]:
    """Give each entry a number of its own where two computers used one twice; a
    receipt for each entry that moved. DuplicateId when a number stays double (two
    add lines with one `line_key`, by hand)."""
    with _open_ledger(repo) as fh:
        try:
            fh.seek(0)
            raw, said = _mend(fh, fh.read(), who)
            state: dict[str, Entry] = fold(_parse(raw))
            if said:
                write_status(repo, state, after_write=True)
        finally:
            _unlock(fh)
    return said


def mended(repo: Path, events: list[tuple[int, dict[str, object]]]) -> bool:
    """Under rk (REPAIR), when `events`, just read, hold a number twice: repairs that
    (MENDED gets the receipts). True: read the ledger again. A ledger that cannot be
    written stays as it is, and the double number is the error it was."""
    ids: list[str] = [str(ev.get("id")) for _, ev in events if ev.get("ev") == "add"]
    if not REPAIR or len(ids) == len(set(ids)):
        return False
    try:
        MENDED.extend(repair_double(repo, "rk"))
    except OSError:
        return False
    return True


TOLD_DAYS: int = 14  # a number that changed longer ago is no news (quiet new clones)
LATER: str = "! "  # before a line in the told file that the user has yet to read


def _moved_line(numbers: list[str], title: object, now: str) -> str:
    """What the user reads of an entry that had `numbers` and has the number `now`."""
    more: str = f" (for a time {', '.join(numbers[1:])})" if numbers[1:] else ""
    name: str = " ".join(str(title).split())
    return f'two entries were {numbers[0]}: "{name}" (added later) is now {now}{more}'


def _guess_lines(state: dict[str, Entry], guessed: list[Guess]) -> dict[str, list[str]]:
    """What the user reads of `guessed` lines (`_renumbered`) -> the keys of the lines:
    which entry they count for, which they may mean, and what puts it right."""

    def name(eid: str) -> str:
        title: str = " ".join(state[eid].title.split()) if eid in state else "?"
        return f'{eid} "{title[:60]}"'

    out: dict[tuple[str, str, str], tuple[list[str], list[str]]] = {}
    for n, ev, number, here, others in guessed:
        f: object = ev.get("f")
        status: str = str(f.get("status")) if isinstance(f, dict) else ""
        verb: str = {"done": "close", "dropped": "drop", "shelved": "shelve"}.get(
            status, ""
        )
        do: str = "rk set {to} says it there (rk show {here}: what the {line} changed)"
        if ev.get("id") != number:
            do = f"rk set {ev.get('id')} --link {{to}}"
        elif verb:
            do = f"rk reopen {{here}} --note TEXT and rk {verb} {{to}} --note TEXT"
        meant: str = f"for {name(here)}: if {' or '.join(map(name, others))} was meant"
        do = do.replace("{to}", "|".join(others)).replace("{here}", here)
        at, keys = out.setdefault((number, meant, do), ([], []))
        at.append(str(n))
        keys.append(f"{line_key(ev)} {number}")
    said: dict[str, list[str]] = {}
    for (number, meant, do), (at, keys) in out.items():
        more: str = f" and {len(at) - 9} more" if len(at) > 9 else ""
        many: bool = len(at) > 1
        said[
            f"line{'s' * many} {', '.join(at[:9])}{more} name{'s' * (not many)} "
            f"{number}, count{'s' * (not many)} {meant}, "
            f"{do.replace('{line}', 'lines' if many else 'line')}"
        ] = keys
    return said


def _told_file(repo: Path) -> Path | None:
    """The file that keeps what this computer told of the ledger of `repo`; None
    without a home."""
    folder: Path | None = cache_folder()
    name: bytes = os.fsencode((repo / LEDGER_REL).resolve())
    key: str = hashlib.sha256(name).hexdigest()[:16]
    return folder / "told" / f"{key}.json" if folder else None


def _told_keys(path: Path) -> list[str]:
    try:
        keys: object = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return []
    return [str(x) for x in keys] if isinstance(keys, list) else []


def untold(repo: Path) -> dict[str, str]:
    """What the user of this computer does not know yet of numbers that changed, line
    -> the key `told` keeps: the receipts of the repairs of this run (MENDED, taken
    out; key "") and each entry that got another number in the last TOLD_DAYS days, on
    whichever computer; then the lines of those days that may mean another entry than
    they count for (`_guess_lines`). Only the receipts when `told` could not keep it.
    Before these: what `join_copies` did or left alone, and lines that are gone
    (`_untold_gone`)."""
    out: dict[str, str] = dict.fromkeys(MENDED, "")
    MENDED.clear()
    path: Path | None = _told_file(repo)
    kept: set[str] = set(_told_keys(path)) if path else set()
    out.update((k[len(LATER):], k) for k in sorted(kept) if k.startswith(LATER))
    try:
        raw: bytes = (repo / LEDGER_REL).read_bytes()
        out.update(_untold_gone(repo, raw, kept))
        if path is None or b'"renumber"' not in raw:
            return out
        lines: list[bytes] = raw.split(b"\n")
        moves: list[tuple[int, dict[str, object]]] = [
            x for x in _rows(b"\n".join(x for x in lines if b'"renumber"' in x))
            if x[1].get("ev") == "renumber"
        ]
        if not moves:
            return out
        since: float = time.time() - TOLD_DAYS * 86400
        new: dict[str, str] = {}  # key -> the number the entry has now
        for _, ev in _renumbered(moves):
            now: str = str(ev["id"])
            key: str = f"{_on(ev)[now]} {now}"
            if (_time(ev) or 0.0) > since and key not in kept:
                new[key] = now
        left: set[bytes] = {_move(n, ev)[0].encode("ascii") for n, ev in moves}
        # no \b before it: a pattern that starts with text is found six times faster
        some: re.Pattern[bytes] = re.compile(rb"(?:%s)(?![0-9])" % b"|".join(left))
        guessed: list[Guess] = []
        naming: bytes = b"\n".join(x if some.search(x) else b"" for x in lines)
        _renumbered(_rows(naming), guessed)
        last: float = max(_time(ev) or 0.0 for _, ev in moves)
        guessed = [
            x for x in guessed if max(last, _time(x[1]) or 0.0) > since
            and f"{line_key(x[1])} {x[2]}" not in kept
        ]
        if not new and not guessed:
            return out
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not os.access(path.parent, os.W_OK):
            return out
        state: dict[str, Entry] = fold(_parse(raw))
    except (OSError, LedgerError):
        return out
    for key, now in new.items():
        if now in state:
            e: Entry = state[now]
            out[_moved_line(numbers_before(e), e.title, now)] = key
    for text, keys in _guess_lines(state, guessed).items():
        out[f"{LEDGER_REL}, by an older kit: {text}"] = "\n".join(keys)
    return out


def told(repo: Path, keys: Iterable[str]) -> None:
    """Keeps that this computer's user was told `keys` (`untold`)."""
    new: set[str] = {k for x in keys for k in x.split("\n") if k}
    waited: set[str] = {k for k in new if k.startswith(LATER)}
    _keep(repo, new - waited, waited)


def _keep(repo: Path, more: set[str], less: set[str]) -> None:
    """Puts `more` into the told file and takes `less` out."""
    path: Path | None = _told_file(repo)
    if path is not None and (more or less):
        keys: list[str] = sorted({*_told_keys(path), *more} - less)
        _write_cache(path, json.dumps(keys).encode("ascii"))


def _write_cache(path: Path, data: bytes) -> None:
    """Replaces a file in rk's cache folder. One that cannot be written stays as it
    is: at worst something is told once more, or not at all."""
    tmp: Path = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError:
        return
    try:
        tmp.write_bytes(data)
        replace_file(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)


# ---- a second ledger file in a cloud folder (T-541, D-646) -------------------
# Two computers write before a sync, and the service keeps both versions: one as the
# ledger, one beside it. Lines only the second one holds are appended; `on`, "a line
# counts once" and "the later change counts" do the rest. Nothing is deleted.

COPIES_REL: str = "pm/waste/ledger-copies"  # where a joined file goes
SETTLE_S: float = 3.0  # a file that changed later than this may still be written
WROTE_MAX: int = 500  # lines this computer wrote that it can say are gone


def _second_files(repo: Path) -> list[Path]:
    """The files in pm/ whose names say they may be a second version of the ledger:
    Dropbox, iCloud, OneDrive, Google Drive, Syncthing and others all keep the start
    and the end of the name. What is in them decides (`_own_lines`)."""
    ledger: Path = repo / LEDGER_REL
    try:
        with os.scandir(ledger.parent) as found:
            return sorted(
                ledger.parent / x.name for x in found
                if x.name.startswith(ledger.stem) and x.name.endswith(ledger.suffix)
                and x.name != ledger.name and x.is_file(follow_symlinks=False)
            )
    except OSError:
        return []


def _first(raw: bytes) -> bytes:
    """The first line of a ledger: the same in every version of it."""
    end: int = raw.find(b"\n")
    return (raw if end < 0 else raw[:end]).strip()


def _repaired(raw: bytes) -> tuple[bytes, dict[str, Entry]]:
    """The ledger `raw` with the renumber lines it needs behind it, and its entries."""
    raw += _line_bytes(raw, _repair_lines(_rows(raw), "rk")[0])
    return raw, fold(_parse(raw))


def _both(raw: bytes, own: list[bytes]) -> bytes:
    """The ledger `raw` with the lines `own` behind it."""
    return raw + b"\n" * (not raw.endswith(b"\n")) + b"\n".join(own) + b"\n"


def _own_lines(raw: bytes, copy: bytes) -> tuple[list[bytes], str]:
    """(the lines of the second file `copy` that the ledger `raw` does not hold, why
    they cannot be joined: "" when they can)."""
    have: set[bytes] = {x.strip() for x in raw.split(b"\n")}
    own: list[bytes] = [
        x for x in dict.fromkeys(y.strip() for y in copy.split(b"\n"))
        if x and x not in have
    ]
    if not own:
        return own, ""
    if not raw.strip():  # the service may be writing it
        return own, "the ledger itself is empty"
    if _first(copy) != _first(raw):
        return own, "it does not start like the ledger, so it may be another project's"
    try:
        _repaired(copy)
    except LedgerError as err:
        why: str = str(err).removeprefix(LEDGER_REL).removesuffix(f"; {_hint()}")
        why = re.sub(r"^:(\d+): ", r"line \1: ", why).lstrip(": ")
        last: int = copy.count(b"\n") + 1
        if why == f"line {last}: not a JSON line":  # no line end behind it either
            why = "its last line is not finished"
        return own, why
    try:
        _repaired(_both(raw, own))
    except LedgerError:
        try:
            _repaired(raw)
        except LedgerError:  # the ledger itself: every command says so
            return own, ""
        return own, (  # not the error: it may name a number that neither file has
            "the two do not fit together, probably because a line was edited by hand: "
            "find the line with the same id and time but other words in the two files, "
            "and copy the ledger's words into this file"
        )
    return own, ""


def _quoted(path: Path) -> str:
    """The file's name for a message, on one line whatever is in it."""
    return json.dumps(path.name, ensure_ascii=False)


def _put_aside(repo: Path, copy: Path) -> str:
    """Moves a joined file to COPIES_REL, never over another one; where it is now."""
    folder: Path = repo / COPIES_REL
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for n in itertools.count(1):
            to: Path = folder / (copy.name if n == 1 else f"{copy.name}.{n}")
            try:
                to.open("xb").close()  # the name is taken, by us
            except FileExistsError:
                continue
            try:
                replace_file(copy, to)
            except OSError:
                to.unlink()  # our empty file, not a joined one
                raise
            break
    except OSError as err:
        return f"which could not be moved and stays in pm/ ({err.strerror})"
    return f"now in {COPIES_REL}/"


def _join(repo: Path, copy: Path) -> tuple[str, str]:
    """Joins one second file: (its receipt, ""), or ("", why it is left alone). ("", "")
    when it has no line of its own, when the ledger itself cannot be read, and when the
    service changed one of the two files meanwhile: the next command tries again. The
    move comes last, when the lines are on disk in the file that is pm/ledger.jsonl
    now."""
    path: Path = repo / LEDGER_REL
    with _open_ledger(repo) as fh:
        try:
            fh.seek(0)
            raw: bytes = fh.read()
            was: os.stat_result = copy.stat()
            own, why = _own_lines(raw, copy.read_bytes())
            if why or not own:
                return "", why
            try:
                new, state = _repaired(_both(raw, own))
            except LedgerError:
                return "", ""
            _write_whole(fh, new[len(raw):])
            os.fsync(fh.fileno())
            now: os.stat_result = copy.stat()
            if not _is_file(fh, path) or (
                (was.st_size, was.st_mtime_ns) != (now.st_size, now.st_mtime_ns)
            ):
                return "", ""
            where: str = _put_aside(repo, copy)
            write_status(repo, state, after_write=True)
        finally:
            _unlock(fh)
    adds: int = sum(json.loads(x).get("ev") == "add" for x in own)
    sets: int = len(own) - adds
    what: list[str] = [f"{adds} {'entry' if adds == 1 else 'entries'}"] * bool(adds)
    what += [f"{sets} change{'s' * (sets != 1)}"] * bool(sets)
    return (
        f"a second ledger file was joined: {' and '.join(what)} ({_ids_in(own)}) from "
        f"{_quoted(copy)}, {where}"
    ), ""


def join_copies(repo: Path) -> list[str]:
    """Joins every second ledger file in pm/ that has lines of its own; a receipt for
    each. rk's main calls it before a command, never under the ledger's lock. What the
    user should read, a file that is left alone too, waits in the told file (LATER)
    until a command or a hook has shown it."""
    said: list[str] = []
    more: set[str] = set()
    for copy in _second_files(repo):
        try:
            st: os.stat_result = copy.stat()
            age_s: list[float] = [time.time() - t for t in (st.st_mtime, st.st_ctime)]
            if any(0 <= x < SETTLE_S for x in age_s):
                continue
            receipt, why = _join(repo, copy)
        except OSError:  # it is gone, or the ledger cannot be written
            continue
        except LedgerError:  # the ledger is busy: the next command tries again
            break
        if receipt:
            said.append(receipt)
            more.add(LATER + receipt)
        elif why:  # tried again by every command, told once
            path: Path | None = _told_file(repo)
            left: str = f"left {copy.name} {st.st_size} {st.st_mtime_ns}: {why}"
            if path is not None and left not in _told_keys(path):
                text: str = f"{_quoted(copy)} in pm/ was not joined to the ledger: "
                more |= {left, LATER + text + why}
    _keep(repo, more, set())
    return said


def _left_files(repo: Path, raw: bytes) -> list[str]:
    """For rk doctor: each second file that is still there, and why."""
    out: list[str] = []
    for copy in _second_files(repo):
        try:
            own, why = _own_lines(raw, copy.read_bytes())
        except OSError as err:
            own, why = [], f"it cannot be read ({err.strerror})"
        if own and not why:
            why = (
                f"{len(own)} line{'s' * (len(own) != 1)} of its own, joined by the "
                "next rk command"
            )
        out.append(f"{_quoted(copy)}: {why or 'no line of its own: a backup'}")
    return out


def _wrote_file(repo: Path, raw: bytes) -> Path | None:
    """The file with the lines this computer wrote into the ledger `raw`; None without
    a home. A new project at the place of an old one has another first line, and so a
    file of its own."""
    folder: Path | None = cache_folder()
    name: bytes = os.fsencode((repo / LEDGER_REL).resolve()) + b"\n" + _first(raw)
    key: str = hashlib.sha256(name).hexdigest()[:16]
    return folder / "wrote" / f"{key}.jsonl" if folder else None


def _wrote(repo: Path, raw: bytes, data: bytes) -> None:
    """Keeps the lines `data`, just written behind the ledger `raw`, and those before
    them, WROTE_MAX in all, for `_gone_lines`. Under the ledger's lock."""
    path: Path | None = _wrote_file(repo, raw or data)
    if path is None:
        return
    try:
        old: bytes = path.read_bytes()
    except OSError:
        old = b""
    lines: list[bytes] = (old + data.lstrip(b"\n")).splitlines(keepends=True)
    _write_cache(path, b"".join(lines[-WROTE_MAX:]))


def _gone_lines(repo: Path, raw: bytes) -> list[bytes]:
    """The lines this computer wrote (`_wrote`) that neither the ledger `raw` nor a
    second file holds: the service kept another version. None where git tracks the
    ledger: a branch switch takes lines away on purpose."""
    path: Path | None = _wrote_file(repo, raw)
    try:
        gone: list[bytes] = path.read_bytes().splitlines() if path else []
    except OSError:
        return []
    for file in (None, *_second_files(repo)):
        if not gone:
            return []
        try:
            text: bytes = raw if file is None else file.read_bytes()
        except OSError:
            continue
        have: set[bytes] = {x.strip() for x in text.split(b"\n")}
        gone = [x for x in gone if x not in have]
    return [] if gone and git_tracked(repo, LEDGER_REL) else gone


def _ids_in(lines: list[bytes]) -> str:
    """The entries that ledger lines are about, nine at most."""
    some: re.Pattern[bytes] = re.compile(rb'"id": "([A-Z]+-[0-9]+)"')
    ids: list[str] = list(dict.fromkeys(
        m[1].decode("ascii") for x in lines if (m := some.search(x))
    ))
    more: str = f" and {len(ids) - 9} more" if len(ids) > 9 else ""
    return ", ".join(ids[:9]) + more


def _untold_gone(repo: Path, raw: bytes, kept: set[str]) -> dict[str, str]:
    """What the user does not know yet of `_gone_lines`, as in `untold`. Looks only
    when the ledger changed since the last look found nothing new: then the kept file
    has the ledger's time."""
    path: Path | None = _wrote_file(repo, raw)
    try:
        st: os.stat_result = (repo / LEDGER_REL).stat()
        if path is None or st.st_size != len(raw) or (
            path.stat().st_mtime_ns == st.st_mtime_ns
        ):
            return {}
        new: dict[str, bytes] = {
            f"gone {hashlib.sha256(x).hexdigest()[:16]}": x
            for x in _gone_lines(repo, raw)
        }
        new = {k: x for k, x in new.items() if k not in kept}
        if not new:
            os.utime(path, ns=(st.st_mtime_ns, st.st_mtime_ns))
            return {}
    except OSError:  # this computer wrote nothing yet
        return {}
    s, are, them, their = ("", "is", "it", "its") if len(new) == 1 else (
        "s", "are", "them", "their"
    )
    return {
        f"{len(new)} ledger line{s} that this computer wrote {are} gone from "
        f"{LEDGER_REL} ({_ids_in([*new.values()])}): the cloud service may have kept "
        f"another version of the file. rk does not put {them} back; {their} text: "
        f"{path}": "\n".join(new)
    }


def _check_files(val: object, n: int) -> list[dict[str, object]]:
    """The `files` field of an event: a list of {path, old, status, add, del,
    commit} (add and del ints, -1 for a binary file); a bad shape is refused."""
    if not isinstance(val, list):
        raise _bad(n, "field files must be a list of file objects")
    for x in val:
        if not (
            isinstance(x, dict)
            and set(x) == set(FILE_KEYS)
            and all(isinstance(x[k], str) for k in ("path", "old", "commit"))
            and x["status"] in FILE_STATUSES
            and all(isinstance(x[k], int) and not isinstance(x[k], bool)
                    for k in ("add", "del"))
        ):
            raise _bad(
                n, f"field files: each file needs {', '.join(FILE_KEYS)} "
                "(status A, M, D or R; add and del integers)"
            )
    return [dict(x) for x in val]


def _apply(e: Entry, f: dict[str, object], n: int) -> None:
    for key, val in f.items():
        if key in STR_FIELDS:
            if not isinstance(val, str):
                raise _bad(n, f"field {key} must be a string")
            setattr(e, key, val)
        elif key in LIST_FIELDS:
            if not isinstance(val, list) or not all(isinstance(v, str) for v in val):
                raise _bad(n, f"field {key} must be a list of strings")
            setattr(e, key, [str(v) for v in val])
        elif key == "files":
            e.files = _check_files(val, n)
        elif isinstance(val, (str, bool)):
            e.extra[key] = val
            if key == "date" and isinstance(val, str):
                e.created = val
        else:
            raise _bad(n, f"field {key} must be a string or boolean")


def _checks_another(e: Entry, f: dict[str, object]) -> bool:
    """Whether `f` holds verdicts for another draft than the one stage `e` has now: the
    other computer had stored its own meanwhile. Verdicts name their draft by its key
    (`_cmd_stage_result`); those of a line that names none count for no draft."""
    return bool(f.get("result_check")) and (
        f.get("check_key") != e.extra.get("result_key", "")
    )


VERSION_RE: re.Pattern[str] = re.compile(
    r"(\d+(?:\.\d+)*)(?:([+-])([0-9A-Za-z.-]+))?"
)


def _version(v: str) -> tuple[Any, ...]:
    """A kit version as a key that sorts the way versions do (T-213): the dotted
    numbers first, then `-<suffix>` (a pre-release: below the release), no suffix,
    `+<suffix>` (a build after the release: above it, below the next number); two
    suffixes compare by the number they end in (none = 0), then by text. Returns
    () for a string that is neither form (never compared as newer)."""
    m: re.Match[str] | None = VERSION_RE.fullmatch(v)
    if m is None:
        return ()
    nums: tuple[int, ...] = tuple(map(int, m[1].split(".")))
    rank: int = {"-": 0, None: 1, "+": 2}[m[2]]
    tail: re.Match[str] | None = re.search(r"\d+$", m[3] or "")
    return nums, rank, int(tail[0]) if tail else 0, m[3] or ""


def _hint_for(kit: object) -> str:
    """The upgrade hint when `kit` (a line's `kit` stamp) is newer than this rk,
    else the plain hand-fix hint (DB-124 m3)."""
    mine: tuple[Any, ...] = _version(kit_version())
    newer: bool = isinstance(kit, str) and bool(mine) and _version(kit) > mine
    return NEWER if newer else _hint()


def _newer_kit(events: list[tuple[int, dict[str, object]]], err: LedgerError) -> None:
    """Raise the clear error when the line `err` names was written by a kit newer
    than this one (its fields may be unknown here); else return."""
    m: re.Match[str] | None = re.match(rf"{re.escape(LEDGER_REL)}:(\d+): ", str(err))
    mine: tuple[Any, ...] = _version(kit_version())
    for n, ev in events:
        kit: object = ev.get("kit")
        if m and n == int(m[1]) and isinstance(kit, str) and mine:
            if _version(kit) > mine:
                raise LedgerError(
                    f"{LEDGER_REL} line {n} was written by kit {kit}, newer than "
                    f"this rk ({kit_version()}): update research-kit, then run "
                    "rk-sync and rk-doctor"
                ) from None


def _by_time(
    events: list[tuple[int, dict[str, object]]],
) -> list[tuple[int, dict[str, object]]]:
    """The lines in the order of their times, so that of two changes the later one
    counts wherever a git pull put it (D-655). As they stand in the file: lines of
    the same time; one whose time cannot be read, after all above it. A line that is
    older than the add of its entry (a clock that is behind) comes after the add."""
    last: float = 0.0
    added: dict[str, float] = {}  # id -> when it was added
    timed: list[tuple[float, tuple[int, dict[str, object]]]] = []
    for n, ev in events:
        own: float | None = _time(ev)
        at: float = last if own is None else own
        last = max(last, at)
        timed.append((at, (n, ev)))
        if ev.get("ev") == "add":
            added.setdefault(str(ev.get("id")), at)
    timed.sort(key=lambda x: max(x[0], added.get(str(x[1][1].get("id")), 0.0)))
    return [x for _, x in timed]


def fold(
    events: list[tuple[int, dict[str, object]]],
    state: dict[str, Entry] | None = None,
) -> dict[str, Entry]:
    """Fold events into a new state, or into `state` in place when given: in the
    order of their times (`_by_time`). A line that fails and was written by a newer
    kit says so (`_newer_kit`)."""
    try:
        return _fold(_by_time(events), state)
    except LedgerError as err:
        _newer_kit(events, err)
        raise


def _fold(
    events: list[tuple[int, dict[str, object]]],
    state: dict[str, Entry] | None,
) -> dict[str, Entry]:
    state = {} if state is None else state
    for n, ev in events:
        ts, who, kind, eid, f = (ev.get(k) for k in ("ts", "who", "ev", "id", "f"))
        if not (
            isinstance(ts, str)
            and isinstance(who, str)
            and isinstance(eid, str)
            and isinstance(f, dict)
        ):
            raise _bad(n, "needs string ts, who, id and an object f")
        if kind not in EVENTS:
            raise _bad(n, f"unknown ev {kind!r}", NEWER)
        if not ID_RE.match(eid):
            raise _bad(n, f"bad id {eid!r}")
        status: object = f.get("status")
        if status is not None and status not in STATUSES:
            raise _bad(n, f"unknown status {status!r}")
        queue: object = f.get("queue")
        if queue is not None:  # a Fraction string, read by _queue
            try:
                Fraction(queue if isinstance(queue, str) else "")
            except (ValueError, ZeroDivisionError):
                raise _bad(
                    n, f"bad queue {queue!r}: want a number like 2 or 3/2"
                ) from None
        if kind == "claim":
            claimed: Entry | None = _claim(state, eid, f, n, ev.get("kit"))
            if claimed is None:  # ignored: the entry's age and lines stay (DB-113)
                continue
            entry = claimed
        elif kind == "add":
            if eid in state:
                raise DuplicateId(
                    f"{LEDGER_REL}: duplicate id {eid}: lines "
                    f"{state[eid].lines[0]} and {n}; {_hint()}"
                )
            if not (
                isinstance(f.get("type"), str)
                and isinstance(f.get("title"), str)
                and status is not None
            ):
                raise _bad(n, "an add needs type, title and status")
            entry: Entry = Entry(
                eid, "", "", "", "", "", "", [], [], ts, ts, {}, []
            )
            state[eid] = entry
        else:
            found: Entry | None = state.get(eid)
            if found is None and kind == "renumber":  # its add stands further down
                continue
            if found is None:
                raise _bad(n, f"set on unknown id {eid}")
            entry = found
        if _checks_another(entry, f):
            f = {k: v for k, v in f.items() if k not in CHECK_FIELDS}
        if kind != "claim":
            _apply(entry, f, n)
        if status == "running":
            entry.started = ts
        if entry.status != "open":  # stage-close, drop or shelve end a claim
            entry.claim = entry.unclaimed = ""
        if ts > entry.updated or ts[19:] != entry.updated[19:]:  # [19:]: the zone
            entry.updated = ts  # else a line older than the add (`_by_time`)
        entry.lines.append(n)
    return state


def _claim(
    state: dict[str, Entry], eid: str, f: dict[str, object], n: int, kit: object = None
) -> Entry | None:
    """A claim line (D-153, D-165): session f["session"] takes open stage `eid`;
    its claim on any other stage ends (one stage per session). A claim on a
    stage that is not open has no effect (None: fold skips the line, `updated`
    and `lines` stay; doctor names it, `_ignored_claims`): a union merge of two
    branches can put it after the stage's close (crit1 W3 F2). An empty session
    (rk stage-unclaim, D-217) ends the stage's claim; `unclaimed` keeps the
    holder until the next claim or status change."""
    sess: object = f.get("session")
    if set(f) != {"session"} or not isinstance(sess, str):
        raise _bad(
            n, 'a claim needs f {"session": <session id>} only', _hint_for(kit)
        )
    e: Entry | None = state.get(eid)
    if e is None or e.type != "stage":
        raise _bad(n, f"claim on {eid}: not a stage")
    if e.status != "open":
        return None
    if not sess:  # a stage that holds no claim keeps `unclaimed` (crit3 m1)
        e.unclaimed, e.claim = e.claim or e.unclaimed, ""
        return e
    for x in state.values():
        if x.claim == sess:
            x.claim = ""
    e.claim, e.unclaimed = sess, ""
    return e


def load(repo: Path) -> dict[str, Entry]:
    return fold(read_events(repo))


# ---- writing ----------------------------------------------------------------


def next_id(state: Iterable[str], prefix: str) -> str:
    nums: list[int] = [
        int(m.group(2))
        for eid in state
        if (m := ID_RE.match(eid)) is not None and m.group(1) == prefix
    ]
    return f"{prefix}-{max(nums, default=0) + 1}"


@functools.cache
def kit_version() -> str:
    """The kit version from the core's VERSION file; 'unknown' if unreadable."""
    try:
        v: str = KIT_VERSION.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return "unknown"
    return v or "unknown"


def _line1_stamp(path: Path) -> str | None:
    try:
        with path.open(encoding="utf-8") as fh:
            first: str = fh.readline()
    except (OSError, UnicodeDecodeError):
        return None
    m: re.Match[str] | None = STAMP_RE.search(first)
    return m.group(1) if m else None


def rule_stamps(repo: Path) -> dict[str, str]:
    """Stamp on line 1 of AGENTS.md and of each pm/kinds/*.md, by repo path."""
    kinds: Path = repo / "pm" / "kinds"
    files: list[Path] = [
        repo / "AGENTS.md", *(sorted(kinds.glob("*.md")) if kinds.is_dir() else [])
    ]
    return {
        p.relative_to(repo).as_posix(): s
        for p in files if (s := _line1_stamp(p)) is not None
    }


def stamps_behind(repo: Path) -> list[tuple[str, str, str]]:
    """(repo file, its stamp, kit template stamp) for each file behind the kit."""
    out: list[tuple[str, str, str]] = []
    for rel, have in rule_stamps(repo).items():
        tpl: Path = TEMPLATE_DIR / (
            "AGENTS.md" if rel == "AGENTS.md" else f"kinds/{Path(rel).name}"
        )
        want: str | None = _line1_stamp(tpl)
        if want is not None and have < want:  # stamps: YYYY-MM-DD + letter
            out.append((rel, have, want))
    return out


def rules_behind(repo: Path) -> list[str]:
    """One line per rule file `rk sync` would mend: behind the kit's stamp, or an
    AGENTS.md whose line 2 names another setup than the repo's (`core_values`)."""
    behind: list[tuple[str, str, str]] = stamps_behind(repo)
    out: list[str] = [f"{rel} {have}, kit {want}" for rel, have, want in behind]
    if any(rel == "AGENTS.md" for rel, _, _ in behind):
        return out
    try:
        with (repo / "AGENTS.md").open(encoding="utf-8") as fh:
            fh.readline()
            line2: str = fh.readline().rstrip("\n")
    except (OSError, UnicodeDecodeError):
        return out
    m: re.Match[str] | None = WRITTEN_RE.fullmatch(line2)
    if m is None:  # written by an older kit (its stamp says so), or by hand
        return out
    have_of: dict[str, str] = dict(zip(CORE_AXES, m.groups()))
    now: dict[str, str] = core_values(repo)
    off: list[str] = [  # a broken pm/config.json (pm "") is a finding of its own
        f"{axis}={now[axis] or '?'} (written for {have_of[axis]})"
        for axis in CORE_AXES
        if (now[axis] or "all") != have_of[axis] and (now[axis] or axis != "pm")
    ]
    return ([f"AGENTS.md does not fit {', '.join(off)}"] if off else []) + out


# the axes of the parts of the core AGENTS.md and their part names (rk.py render_core)
CORE_AXES: dict[str, tuple[str, ...]] = {
    "git": ("user", "orchestrator", "integrator"),
    "mode": ("full", "light"),
    "pm": ("tracked", "local"),
}
# line 2 of a written AGENTS.md: the values it was written for, `all` for one the kit
# did not know
WRITTEN_RE: re.Pattern[str] = re.compile(
    "<!-- rk:written-for " + " ".join(rf"{axis}=(\S+)" for axis in CORE_AXES) + " -->"
)


def written_for(values: dict[str, str]) -> str:
    """Line 2 of an AGENTS.md written for `values` (`core_values`)."""
    pairs: str = " ".join(f"{axis}={values[axis] or 'all'}" for axis in CORE_AXES)
    return f"<!-- rk:written-for {pairs} -->"


# the appendix lines that choose the parts of the core AGENTS.md (the first of each
# key counts, as in rk.py get_field; words after the value are the user's remark)
_POLICY_RE: re.Pattern[str] = re.compile(
    r"^Git policy:[ \t]*(user|orchestrator|integrator) commits\b"
)
_MODE_RE: re.Pattern[str] = re.compile(r"^Mode:[ \t]*(full|light)\b")


def appendix_values(text: str) -> dict[str, str]:
    """The `git` and `mode` part names an AGENTS.md text names below its appendix
    heading; "" for a missing line or a value the kit does not know."""
    out: dict[str, str] = {"git": "", "mode": ""}
    app: str = re.split(r"^## Project appendix", text, maxsplit=1, flags=re.M)[-1]
    if app == text:  # no heading: nothing is the repo's own
        return out
    for axis, key, pat in (
        ("git", "Git policy:", _POLICY_RE), ("mode", "Mode:", _MODE_RE)
    ):
        line: str = next((x for x in app.splitlines() if x.startswith(key)), "")
        m: re.Match[str] | None = pat.match(line)
        out[axis] = m.group(1) if m else ""
    return out


def core_values(repo: Path) -> dict[str, str]:
    """The repo's values on the three axes of the core AGENTS.md: `git` (user,
    orchestrator, integrator), `mode` (full, light), `pm` (local, tracked); "" for
    one that is missing, unknown or unreadable. A linked worktree without its own
    AGENTS.md (pm/ local only) reads the main checkout's, as `read_config` does."""
    path: Path = repo / "AGENTS.md"
    if not path.is_file():
        path = _main_checkout(repo) / "AGENTS.md"
    try:
        text: str = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    try:
        pm: str = str(read_config(repo)["pm"])
    except LedgerError:
        pm = ""
    return {**appendix_values(text), "pm": pm}


def make_event(
    who: str, ev: str, eid: str, fields: dict[str, object]
) -> dict[str, object]:
    ts: str = datetime.now().astimezone().isoformat(timespec="seconds")
    out: dict[str, object] = {
        "ts": ts, "who": who, "ev": ev, "id": eid, "f": fields, "kit": kit_version()
    }
    sid: str = session_id()
    if sid:
        out["sid"] = sid
    out["harness"] = event_harness()
    return out


def event_harness() -> str:
    """The harness a new event is written under (D-535): caps.detect through rk.py's
    loader; '' when it detects none or no loader is set."""
    if not LOAD:
        return ""
    caps: ModuleType = LOAD[0]("rk_caps", "caps.py")
    harness: str = caps.detect()
    return "" if harness == caps.FALLBACK else harness


def session_id() -> str:
    """The calling session's id: the first non-blank variable of SID_CHAIN, else ''
    (the one lookup of the core, I6)."""
    for var in SID_CHAIN:
        sid: str = os.environ.get(var, "").strip()
        if sid:
            return sid
    return ""


def cache_folder() -> Path | None:
    """rk's folder in the user's cache: under $XDG_CACHE_HOME when that is absolute,
    else ~/.cache; None without a home."""
    xdg: str = os.environ.get("XDG_CACHE_HOME", "")
    try:
        base: Path = Path(xdg) if os.path.isabs(xdg) else Path.home() / ".cache"
    except RuntimeError:
        return None
    return base / "research-kit"


def vibe_session() -> str:
    """The id of the Vibe session this process runs under (0.3.5 W3, K1): one
    `ps -A -o pid=,ppid=` call (2 s limit), then from this process's parent upward, at
    most VIBE_WALK_MAX pids, the first one with a non-empty `session` string in
    vibe/<pid>.json of `cache_folder` (the hook writes the file, hook.py). '' when
    `ps` is missing, fails or is slow, or no pid has a usable file: never an id of
    another tool."""
    folder: Path | None = cache_folder()
    if folder is None:
        return ""
    try:
        text: str = subprocess.check_output(
            ["ps", "-A", "-o", "pid=,ppid="], stderr=subprocess.DEVNULL, timeout=2,
            text=True, errors="replace",
        )
    except (OSError, subprocess.SubprocessError):  # no ps
        return ""
    parent: dict[str, str] = {}
    for line in text.splitlines():
        cols: list[str] = line.split()
        if len(cols) == 2 and all(c.isascii() and c.isdigit() for c in cols):
            parent[cols[0]] = cols[1]
    pid: str = str(os.getppid())
    for _ in range(VIBE_WALK_MAX):
        try:
            data: object = json.loads(
                (folder / "vibe" / f"{pid}.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):  # no file, or one that is not JSON: go on up
            data = None
        sid: object = data.get("session") if isinstance(data, dict) else None
        if isinstance(sid, str) and sid.strip():
            return sid.strip()
        pid = parent.get(pid, "")
        if not pid:
            break
    return ""


def sid_token(sid: str) -> str:
    """The short token of session id `sid` (D-497; hook.py keeps a copy, D-288): an
    opencode id (`ses_` and 8 or more letters or digits) gives its last 8 characters,
    its random tail (its head, `ses_` and 4 slow-changing ones, is the same for every
    session of a day); any other id its first 8 (Claude Code, Codex: unchanged)."""
    return sid[-8:] if re.fullmatch(r"ses_[0-9A-Za-z]{8,}", sid) else sid[:8]


def _claimed(state: dict[str, Entry], sess: str) -> Entry | None:
    """The stage session `sess` claims (none for '')."""
    return next((x for x in state.values() if sess and x.claim == sess), None)


def _no_sid(run_from: str = "") -> str:
    """Why a claim has no session id. In a Vibe shell (VIBE_SESSION set, and rk found
    no session through its parent processes) the cause is the plugin's hooks, which
    wrote no session file; elsewhere the variables are unset, `run_from` says where."""
    if os.environ.get("VIBE_SESSION"):
        return (
            "rk found no Vibe session, so the research-kit plugin's hooks have not "
            "run in it: link the plugin (rk guide setup) and start a new session"
        )
    return f"no session id ({SID_NAMES} unset){run_from}"


def _claim_event(
    who: str, state: dict[str, Entry], stage: str, said: list[str]
) -> list[dict[str, object]]:
    """The claim line of open stage `stage` for the calling session (R3), its
    receipt line in `said`; without a session id [] and a `note: ` line (`_say`
    prints it on stderr)."""
    sess: str = session_id()
    if not sess:
        said.append(
            f"note: {stage} not claimed: {_no_sid()}; a "
            f"session takes it with rk stage-claim {stage} (parallel plain shells: "
            "export RK_SESSION_ID=<a name of your own> in each first)"
        )
        return []
    old: str = state[stage].claim if stage in state else ""  # add stage --open
    line: str = f"claimed {stage} for session {sid_token(sess)}"
    if old and old != sess:
        line += f" (taken over from {sid_token(old)})"
    held: Entry | None = _claimed(state, sess)
    if held is not None and held.id != stage:
        line += f"; {held.id} is no longer claimed by this session"
    said.append(line)
    return [make_event(who, "claim", stage, {"session": sess})]


def _say(lines: list[str]) -> None:
    """Receipt lines on stdout, `note: ` lines on stderr."""
    for x in lines:
        print(x, file=sys.stderr if x.startswith("note: ") else sys.stdout)


def _try_lock(fh: BinaryIO) -> bool:
    """Exclusive lock on the open ledger; False while another holder has it.

    POSIX: flock. Windows: msvcrt.locking of one byte at WIN_LOCK_OFFSET. The
    system frees the lock when its holder exits. Only the error that means busy
    gives False; any other is raised."""
    if not WINDOWS:
        fcntl: ModuleType = importlib.import_module("fcntl")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True
    msvcrt: ModuleType = importlib.import_module("msvcrt")
    fh.seek(WIN_LOCK_OFFSET)  # locking() starts at the current position
    try:
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as e:
        if e.errno not in (errno.EACCES, errno.EDEADLK):
            raise
        return False
    return True


def _lock(fh: BinaryIO) -> None:
    """`_try_lock` until it has the lock. After LOCK_SAY_S one line says that rk
    waits (not under a hook, which reads this output and has its own time limit);
    after LOCK_MAX_S a LedgerError."""
    start: float = time.monotonic()
    silent: bool = bool(os.environ.get("RK_HOOK_CALL"))
    while not _try_lock(fh):
        waited: float = time.monotonic() - start
        if waited >= LOCK_MAX_S:
            raise LedgerError(
                f"another rk has held the lock of {LEDGER_REL} for {LOCK_MAX_S:g} s: "
                "nothing was written; end that rk (it may be a stopped one), then run "
                "the command again"
            )
        if waited >= LOCK_SAY_S and not silent:
            silent = True
            print(
                f"rk waits for another rk that is writing to {LEDGER_REL} "
                f"({LOCK_MAX_S:g} s at most)",
                file=sys.stderr, flush=True,
            )
        time.sleep(WIN_POLL_S)


def _unlock(fh: BinaryIO) -> None:
    """Release what _lock took (the same byte on Windows)."""
    if not WINDOWS:
        fcntl: ModuleType = importlib.import_module("fcntl")
        fcntl.flock(fh, fcntl.LOCK_UN)
        return
    msvcrt: ModuleType = importlib.import_module("msvcrt")
    fh.seek(WIN_LOCK_OFFSET)
    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


def _is_file(fh: BinaryIO, path: Path) -> bool:
    """`fh` is the file that has the name `path` now, not one replaced meanwhile."""
    try:
        return os.path.samestat(os.fstat(fh.fileno()), path.stat())
    except FileNotFoundError:
        return False


def _open_ledger(repo: Path) -> BinaryIO:
    """The ledger, open to read and to append, with its lock taken; the caller unlocks
    and closes it. git and sync services put a new file in its place, and a line
    written into the old one is lost: so once the lock is there, the open file must
    still be the ledger, else the new one is opened."""

    def existing(name: str, flags: int) -> int:
        """Never makes the file: git may be about to put it there."""
        return os.open(name, flags & ~os.O_CREAT)

    path: Path = repo / LEDGER_REL
    for _ in range(OPEN_TRIES):
        try:
            fh: BinaryIO = open(path, "ab+", opener=existing)
        except FileNotFoundError:  # between the old file and the new one
            time.sleep(WIN_POLL_S)
            continue
        try:
            _lock(fh)
            if _is_file(fh, path):
                return fh
            _unlock(fh)
        except BaseException:
            fh.close()
            raise
        fh.close()
    raise LedgerError(REPLACED)


def _git_at_work(repo: Path) -> bool:
    """git may be about to replace the ledger. A pull, merge, checkout or rebase first
    decides which files it replaces and does it later: a line written in between is
    lost. git holds index.lock meanwhile, but lets go of it between two steps, so a git
    folder that has just changed (each lock changes it) counts too. Not where pm/ is
    local only, and not in a git hook: that git waits for rk. Never runs git."""
    folder: Path | None = _git_folder(repo)
    if folder is None or "GIT_INDEX_FILE" in os.environ or "GIT_DIR" in os.environ:
        return False
    try:
        age_s: float = time.time() - folder.stat().st_mtime
    except OSError:
        return False
    if abs(age_s) >= GIT_QUIET_S and not os.path.lexists(folder / "index.lock"):
        return False
    try:
        return read_config(repo)["pm"] != "local"
    except LedgerError:  # a broken config is refused elsewhere
        return True


def _let_git_finish(repo: Path, until: float) -> bool:
    """Waits while git is at work, until the time `until` (time.monotonic) at most;
    True when it is not."""
    while _git_at_work(repo):
        if time.monotonic() >= until:
            return False
        time.sleep(WIN_POLL_S)
    return True


def _put_back(repo: Path, data: bytes) -> bool:
    """Writes those lines of `data` that the ledger does not hold, since another file
    was put in its place; False when it holds them all. An entry whose number is taken
    there gets another one (MENDED has the receipt). LedgerError, and nothing written,
    when the lines do not fit there: the entry they mean is on another branch only, or
    has another number there, which no renumber line explains."""
    with _open_ledger(repo) as fh:
        try:
            fh.seek(0)
            raw: bytes = fh.read()
            own: list[bytes] = [x for x in data.split(b"\n") if x and x not in raw]
            if not own:
                return False
            both: bytes = _both(raw, own)
            try:
                rows: list[tuple[int, dict[str, object]]] = _rows(both)
                at: dict[str, object] = {  # entry -> its number there; None: it moved
                    line_key(e)[:ON_HEX]: e["id"] if e["id"] == now["id"] else None
                    for (_, e), (_, now) in zip(rows, _renumbered(rows))
                    if e.get("ev") == "add"
                }
                if any(
                    at.get(entry, "") not in (eid, None)
                    for x in own for eid, entry in _on(json.loads(x)).items()
                ):
                    raise LedgerError(REPLACED)
                new, said = _repair_lines(rows, "rk")
                both += _line_bytes(both, new)
                state: dict[str, Entry] = fold(_parse(both))
            except LedgerError:
                raise LedgerError(REPLACED) from None
            _write_whole(fh, both[len(raw):])
            MENDED.extend(said)
            _to_disk(fh)
            write_status(repo, state, after_write=True)
        finally:
            _unlock(fh)
    return True


def _make_sure(repo: Path, data: bytes, until: float) -> None:
    """After a write while git was at work, or into a file that was replaced: the lines
    `data` are in the ledger once git is done, or one line says that rk cannot tell."""
    try:
        for _ in range(OPEN_TRIES):
            done: bool = _let_git_finish(repo, until)
            if not _put_back(repo, data) and done:
                return
            if not done:
                break
    except (OSError, LedgerError):
        pass
    ids: str = _ids_in(data.split(b"\n"))
    print(
        f"warning: git or a sync service was still at work on {LEDGER_REL}, so rk "
        f"cannot make sure that what it wrote on {ids} stays in it: when git is done, "
        f"look with rk show {ids.split(',')[0]}, and run the command again if it is "
        "missing",
        file=sys.stderr,
    )


def replace_file(src: Path, dst: Path) -> None:
    """os.replace. On Windows it fails while another process has `dst` open (an
    editor, an indexer, a virus scanner): retried for about two seconds."""
    for _ in range(WIN_REPLACE_TRIES if WINDOWS else 0):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(WIN_POLL_S)
    os.replace(src, dst)


def write_utf8(path: Path, text: str) -> None:
    """`text` as UTF-8 with \\n line ends on every OS. Path.write_text would use
    the Windows code page and \\r\\n there (its newline= needs Python 3.10)."""
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _line_bytes(raw: bytes, new: list[dict[str, object]]) -> bytes:
    """What to write behind the ledger `raw` for the lines `new`."""
    data: bytes = "".join(json.dumps(e) + "\n" for e in new).encode("ascii")
    return b"\n" + data if data and raw and not raw.endswith(b"\n") else data


def _say_on(
    new: list[dict[str, object]],
    state: dict[str, Entry],
    rows: list[tuple[int, dict[str, object]]],
) -> None:
    """Puts `on` into the lines `new`, about to be written: which entry each id in
    them means (not the one an add makes). `state` is the ledger `rows` folded."""
    made: dict[str, dict[str, object]] = {
        str(ev["id"]): ev for ev in new if ev["ev"] == "add"
    }
    by_line: dict[int, dict[str, object]] = dict(rows)
    for ev in new:
        on: dict[str, str] = {}
        for x in _named(ev):
            if made.get(x) is not ev and (x in made or x in state):
                add: dict[str, object] = made.get(x) or by_line[state[x].lines[0]]
                on[x] = line_key(add)[:ON_HEX]
        if on:
            ev["on"] = on


def _date(
    new: list[dict[str, object]], state: dict[str, Entry], raw: bytes
) -> None:
    """Sees to it that each line of `new`, about to be written behind the ledger
    `raw`, counts (D-656): not dated before the last change of its entry in `state`
    (a clock that is behind, `_by_time`), and a second later while the same line is
    there already (`_rows` takes one of two)."""
    latest: dict[object, object] = {}  # id -> ts of its last line in `new`
    done: list[bytes] = []
    for ev in new:
        eid: str = str(ev["id"])
        known: object = latest.get(eid, state[eid].updated if eid in state else "")
        at: float | None = _time(ev)
        if at is not None and at < (_time({"ts": known}) or 0.0):
            ev["ts"] = known
        while (line := json.dumps(ev).encode("ascii")) in raw or line in done:
            if at is None:
                break
            ev["ts"] = (
                datetime.fromisoformat(str(ev["ts"])) + timedelta(seconds=1)
            ).isoformat()
        done.append(line)
        latest[eid] = ev["ts"]


def _file_error(err: OSError) -> str:
    """The file and the reason, as a message starts with them."""
    return f"{err.filename or LEDGER_REL}: {err.strerror or err}"


def _not_written(err: OSError) -> LedgerError:
    return LedgerError(
        f"{_file_error(err)}: nothing was written; put that right, then run the "
        "command again"
    )


def append(
    repo: Path,
    build: Callable[[dict[str, Entry]], list[dict[str, object]]],
    undo: Callable[[], None] | None = None,
) -> dict[str, Entry]:
    """Lock, fold, build events from the current state, append them.

    A LedgerError from `build` (or from validating its events) writes nothing.
    `undo` runs when anything fails before the lines are written (flushed), never
    after: under the lock once it is held, else (no ledger, a ledger that cannot
    be opened, an interrupted wait for the lock: crit1 T-427 M1) right away. A
    failure after the write leaves the ledger and what `build` did both new.

    A new line never gets an earlier time than the last change of its entry that
    this computer knows. One that already stands in the file gets a second more
    (`_date`, D-656).

    A file error before the write is a LedgerError that says nothing was written;
    one after it is a warning, since a command that fails is run again and would
    log its entry twice.

    git or a sync service may put another file in the ledger's place meanwhile: the
    lines then go into that one (`_put_back`), at the latest once git is done.
    """
    path: Path = repo / LEDGER_REL
    until: float = time.monotonic() + GIT_MAX_S
    try:
        _let_git_finish(repo, until)  # it may have written half of the file so far
        if not path.is_file():
            raise LedgerError(f"no {LEDGER_REL} in {repo}; run rk init")
        fh: BinaryIO = _open_ledger(repo)
    except BaseException as err:
        if undo is not None:
            undo()
        if isinstance(err, OSError):
            raise _not_written(err) from None
        raise
    with fh:
        written: bool = False
        try:
            fh.seek(0)
            raw: bytes = fh.read()
            rows: list[tuple[int, dict[str, object]]] = _rows(raw)
            try:
                state: dict[str, Entry] = fold(_readable(raw, _renumbered(rows)))
            except DuplicateId:
                if not REPAIR:
                    raise
                raw, said = _mend(fh, raw, "rk")
                MENDED.extend(said)
                rows = _rows(raw)
                state = fold(_readable(raw, _renumbered(rows)))
            new: list[dict[str, object]] = build(state)
            if not new:
                written = True  # nothing to write, nothing to undo
                write_status(repo, state)
                return state
            for ev in new:
                _refuse_half(ev)
            _say_on(new, state, rows)
            _date(new, state, raw)
            data: bytes = _line_bytes(raw, new)
            new_state: dict[str, Entry] = fold(_parse(raw + data))
            if not WINDOWS:  # there git waits in turn: it replaces no open file
                _let_git_finish(repo, until)  # it may have begun since
            if _is_file(fh, path):
                _write_whole(fh, data)
                written = True
                _to_disk(fh)
                write_status(repo, new_state, after_write=True)
            else:  # replaced since it was read: `build` does not run twice
                _put_back(repo, data)
                written = True
            if REPAIR:  # under rk, which tells when they are gone (`_untold_gone`)
                _wrote(repo, raw, data)
            sure: bool = _is_file(fh, path) and not _git_at_work(repo)
        except OSError as err:
            if written:
                raise
            raise _not_written(err) from None
        finally:
            if not written and undo is not None:
                undo()
            _unlock(fh)
    if not sure:
        _make_sure(repo, data, until)
    return new_state


def _to_disk(fh: BinaryIO) -> None:
    """After a write: a disk that does not confirm it is a warning, no error."""
    try:
        os.fsync(fh.fileno())
    except OSError as err:
        print(
            "warning: the entry is in the ledger, but the disk did not confirm it "
            f"({err.strerror}); look with rk recent before you log it again",
            file=sys.stderr,
        )


def _matches(state: dict[str, Entry], ref: str) -> list[Entry]:
    """Entries `ref` names other than by id: its label, or for a stage its exact
    title or its code (the title up to the first '-', `03b` of `03b-paper-x`). A
    planned title (<kind>-<topic>) has no code; an imported one keeps its own."""
    return [
        x
        for x in state.values()
        if x.extra.get("legacy_id") == ref
        or (
            x.type == "stage"
            and (
                ref == x.title
                or (
                    ref == x.title.split("-", 1)[0]
                    and (_imported(x) or bool(STAGE_RE.match(x.title)))
                )
            )
        )
    ]


def _ambiguous(ref: str, hits: list[Entry]) -> LedgerError:
    cands: str = "; ".join(f"{x.id} {x.title}" for x in hits)
    return LedgerError(f"'{ref}' names more than one entry ({cands}); pass the id")


def resolve(state: dict[str, Entry], ref: str, stage: bool = False) -> str:
    """The real id for `ref`: an id (always wins), else the single entry `ref`
    names by label, stage title or stage code. `stage`: it must be a stage, and
    only stages count as matches when one does."""
    e: Entry | None = state.get(ref)
    if e is None:
        hits: list[Entry] = _matches(state, ref)
        if stage:
            hits = [x for x in hits if x.type == "stage"] or hits
        if len(hits) > 1:
            raise _ambiguous(ref, hits)
        if not hits:
            now: str = " or ".join(  # a number that only one computer had given it
                x.id for x in state.values() if ref in numbers_before(x)
            )
            raise LedgerError(
                f"no stage '{ref}'" if stage
                else f"no such entry {ref}" + (f": it is {now} now" if now else "")
            )
        e = hits[0]
    if stage and e.type != "stage":
        name: str = ref if ref == e.id else f"{ref} ({e.id})"
        raise LedgerError(f"{name} is a {e.type}, not a stage")
    return e.id


def _default_stage(state: dict[str, Entry], typ: str, imported: bool) -> str:
    """The stage the calling session claims; else the single open stage, if
    exactly one; else '' (R1)."""
    if imported or typ == "stage":
        return ""
    mine: Entry | None = _claimed(state, session_id())
    if mine is not None:
        return mine.id
    open_: list[str] = [
        e.id for e in state.values() if e.type == "stage" and e.status == "open"
    ]
    return open_[0] if len(open_) == 1 else ""


def _name(value: str, flag: str) -> str:
    if not NAME_RE.match(value):
        raise LedgerError(f"{flag} '{value}': letters, digits, _ . - only")
    return value


def _title(value: str) -> str:
    title: str = value.strip()
    if not title or "\n" in title or "\r" in title:
        raise LedgerError("the title is one non-empty line")
    if len(title) > TITLE_MAX:
        raise LedgerError(
            f"the title has {len(title)} characters (at most {TITLE_MAX}); "
            "put detail in --note"
        )
    return title


TITLE_CUT: str = f"note: title cut to {TITLE_MAX} chars; full text kept in the note"


def _cut_title(value: str) -> tuple[str, str]:
    """D-549 (add, supersede, set --title): (title, full). A one-line title over
    TITLE_MAX is cut at the last word that fits and `full` is the whole text, which
    the caller puts at the top of the note; otherwise `full` is "" and the title is
    checked as `_title` does. One word longer than TITLE_MAX is cut inside it."""
    text: str = value.strip()
    if len(text) <= TITLE_MAX or "\n" in text or "\r" in text:
        return _title(value), ""
    cut: str = text[:TITLE_MAX]
    if not text[TITLE_MAX].isspace():  # the cut fell inside a word: drop that word
        m: re.Match[str] | None = re.search(r"\s\S*$", cut)
        if m and m.start() > 0:
            cut = cut[:m.start()]
    cut = cut.rstrip().rstrip(",;:").rstrip() or text[:TITLE_MAX]
    return _title(cut), text


# only the kit's own prefixes: "UTF-8: x" is no id, and the ids of a type that a
# project adds are left whole
_LEAD_PREFIX: str = "(?:" + "|".join(BUILTIN_TYPES.values()) + ")"
_LEAD_ID: str = _LEAD_PREFIX + r"-[0-9]+(?![0-9A-Za-z_-])"
_LEAD_RE: re.Pattern[str] = re.compile(
    rf"^{_LEAD_ID}(?:\s*\.\.\s*(?:{_LEAD_PREFIX}-)?[0-9]+(?![0-9A-Za-z_-])"
    rf"|(?:\s*[,/+]\s*|\s+and\s+|\s+){_LEAD_ID})*"
)


def title_lead(title: str) -> str:
    """T-563: the id at the start of a title that the viewer moves out of the front,
    "" for a title it shows as written. The rule of `ownTitle`
    (ui/src/lib/ledger.ts): ids first, then a colon and a blank among the first 40
    characters, and something behind; words between ids and colon that begin with a
    bracket, hold no letter or hold an id leave the title whole."""
    lead: re.Match[str] | None = _LEAD_RE.match(title)
    colon: re.Match[str] | None = re.search(r":\s", title)
    if not lead or not colon or colon.start() >= 40:
        return ""
    if not re.match(r"[:\s]", title[lead.end():]):
        return ""
    if not re.search(r"[^\W_]", title[colon.end():]):
        return ""
    words: str = title[lead.end():colon.start()].strip()
    if words and (
        words[0] in "([{"
        or not re.search(r"[^\W\d_]", words)
        or re.search(r"\b" + _LEAD_ID, words)
    ):
        return ""
    return title[:title.index("-") + 1] + re.findall(r"[0-9]+", lead[0])[0]


def _drop_head(note: str, title: str) -> str:
    """`note` without the full text a cut `title` left as its first line (D-549:
    a line over TITLE_MAX whose cut is the title), else `note` as is; a long line
    no cut wrote stays (crit1 R2-1)."""
    first, _, rest = note.partition("\n")
    cut: bool = (
        bool(title) and len(first) > TITLE_MAX and _cut_title(first)[0] == title
    )
    return rest if cut else note


def _full_note(full: str, note: str) -> str:
    """D-549: the uncut title on the first line of the note, the note below it."""
    return f"{full}\n{note}" if note.strip() else full


def _milestone(value: str | None) -> str | None:
    """--milestone NAME (design v2 3.1): a release or submission name, one
    non-empty line, stripped; None when not given."""
    if value is None:
        return None
    name: str = value.strip()
    if not name or "\n" in name or "\r" in name:
        raise LedgerError("--milestone: one non-empty line, e.g. 0.3.0")
    return name


def _label(value: str, flag: str) -> str:
    if not LABEL_RE.match(value):
        raise LedgerError(
            f"{flag} '{value}': letters, digits, _ . - / only, at most 40 characters"
        )
    if ANY_ID_RE.search(value):  # an id inside it would count on a TASK: line
        raise LedgerError(
            f"{flag} '{value}' has the form of an entry id or contains one; use "
            "the form <stage code>/<work item>, e.g. 03b/W4"
        )
    if flag == "--label" and "/" not in value:  # imported legacy ids: free form
        raise LedgerError(
            f"--label '{value}': want the form <stage code>/<work item>, e.g. "
            "03b/W4 (a / is required)"
        )
    return value


def _check_label(state: dict[str, Entry], label: str, eid: str) -> None:
    """Refuse a label that already names another entry (label, stage title/code)."""
    others: list[Entry] = [x for x in _matches(state, label) if x.id != eid]
    if others:
        o: Entry = others[0]
        hint: str = (
            f"; {o.id} is {o.status}: free the label first with "
            f"`rk set {o.id} --label <other>`"
            if o.status in ("dropped", "superseded")
            else ""
        )
        raise LedgerError(
            f"--label '{label}' already names {o.id} ({o.title}); "
            f"labels are unique{hint}"
        )


def _check_names(
    state: dict[str, Entry], typ: str, title: str, a: argparse.Namespace
) -> None:
    """The other direction of label uniqueness. A new stage's title and code must
    not name an entry already; an imported one only not a --label label (legacy
    stage numbers may overlap new ones). An imported legacy id must not name an
    entry that is not imported (legacy duplicates are tolerated)."""
    checks: list[tuple[str, str, bool]] = []  # (what, name, labels only)
    if typ == "stage":
        what: str = f"stage '{title}'"
        coded: bool = a.imported or bool(STAGE_RE.match(title))  # as `_matches`
        names: list[str] = [title, title.split("-", 1)[0]] if coded else [title]
        checks += [(what, n, a.imported) for n in names]
    if a.imported and a.legacy_id is not None:
        checks.append((f"legacy id '{a.legacy_id}'", a.legacy_id, False))
    for what, n, labels_only in checks:
        hits: list[Entry] = [
            x
            for x in _matches(state, n)
            if not (a.imported and _imported(x))
            and not (labels_only and x.extra.get("legacy_id") != n)
        ]
        if hits:
            raise LedgerError(
                f"{what}: '{n}' already names {hits[0].id} ({hits[0].title}); "
                "stage codes, stage titles and labels are unique"
            )


def _links(
    state: dict[str, Entry], links: list[str], flag: str = "--link"
) -> list[str]:
    """`links` as real ids, each resolved like any id argument; no duplicates."""
    out: list[str] = []
    # T-422: one value may list several ids (--link A,B,C); no id holds a comma
    for link in [x.strip() for v in links for x in v.split(",") if x.strip()]:
        try:
            out.append(resolve(state, link))
        except LedgerError as e:
            raise LedgerError(f"{flag} {link}: {e}") from None
    return list(dict.fromkeys(out))


# ---- what follows from a decision (D-636), how we know a task worked (D-639) --


def then_ids(e: Entry) -> list[str]:
    """The entries that carry decision `e` out; [] for "later", "nothing" or none."""
    return _ids_of(e.extra.get("then"))


def decision_state(state: dict[str, Entry], e: Entry) -> str:
    """What became of decision `e`, worked out from `then`: "to do" while an entry
    it names is unfinished or it says "later", "carried out" when all are done,
    "partly dropped" when one was dropped or shelved, "nothing to do", or
    NOT_RECORDED. An entry counts as shown (D-56): in a shelved stage, shelved."""
    then: str = str(e.extra.get("then", ""))
    if not then:
        return NOT_RECORDED
    if then.startswith("nothing:"):
        return "nothing to do"
    now: list[str] = [
        shown_status(state, state[i]) if i in state else "open" for i in then_ids(e)
    ]
    if not now or any(s in (*OPEN_STATUSES, "planned") for s in now):
        return "to do"
    return "carried out" if all(s == "done" for s in now) else "partly dropped"


def proof(e: Entry) -> str:
    """How we know that finished entry `e` worked: its `checked` text, NOT_CHECKED,
    or NOT_RECORDED for one an older kit or an import finished. A staged entry has
    its text or ""; any other status, a decision, a stage and an event have "".
    This kit writes `checked` whenever it finishes an entry, empty when nothing was
    given, so a missing field tells."""
    if e.type in ("decision", "stage") or e.status not in ("staged", "done"):
        return ""
    if e.type == "event" and "checked" not in e.extra:  # (`own_event`: has it)
        return ""
    if e.status == "staged":
        return str(e.extra.get("checked", ""))
    if "checked" not in e.extra:
        return NOT_RECORDED
    return str(e.extra["checked"]) or NOT_CHECKED


def _checked_of(a: argparse.Namespace) -> str:
    """--checked (close, staged, land), "" when it is not given."""
    return no_placeholder((getattr(a, "checked", None) or "").strip(), "--checked")


def _unproved(e: Entry) -> str:
    """Tail of a close or land receipt when nothing says how we know it worked."""
    return f" ({NOT_CHECKED})" if proof(e) == NOT_CHECKED else ""


def _check_decision(a: argparse.Namespace, typ: str, what: str) -> bool:
    """Whether one of the four decision options is given; refused on another type."""
    given: bool = bool(
        a.then or a.then_task or a.because is not None or a.rejected is not None
    )
    if given and typ != "decision":
        raise LedgerError(
            f"{what} is {_a(typ)}: --then, --then-task, --because and --rejected go "
            "only on a decision"
        )
    return given


def _why_fields(a: argparse.Namespace, need: str = "") -> dict[str, object]:
    """--because and --rejected as fields. `need`: the command (add decision,
    supersede) that is refused without what follows and without --because."""
    f: dict[str, object] = {}
    errs: list[str] = []
    if need and not a.then and not a.then_task:
        errs.append(f"{need} needs --then: {THEN_FORMS}")
    if need and a.because is None:
        errs.append(
            f"{need} needs --because: what triggered it, in the user's words where "
            "there are any"
        )
    for key in ("because", "rejected"):
        text: str | None = getattr(a, key)
        if text is None:
            continue
        if not text.strip():
            errs.append(f"--{key} needs text")
        f[key] = no_placeholder(text.strip(), f"--{key}")
    if errs:
        raise _refuse(errs)
    return f


def _then_fields(
    state: dict[str, Entry],
    who: str,
    a: argparse.Namespace,
    eid: str,
    f: dict[str, object],
) -> list[dict[str, object]]:
    """--then and --then-task of decision `eid`: puts `then` into `f`, its ids into
    the `links` of `f`, where a stage of the `then` it replaces leaves, and returns
    the add lines of the tasks that --then-task makes, for the same write. Nothing
    given: nothing done."""
    if not a.then and not a.then_task:
        return []
    ids: list[str] = []
    said: list[str] = []
    for value in a.then:
        word, _, text = value.partition(":")
        word = word.strip().lower()
        if word not in ("later", "nothing"):
            try:
                ids += _links(state, [value], "--then")
            except LedgerError as err:
                raise LedgerError(f"{err}; --then takes {THEN_FORMS}") from None
            continue
        text = " ".join(no_placeholder(text, "--then").split())
        if not text:
            what: str = "where it goes on" if word == "later" else "why"
            raise LedgerError(f'--then {word}: say {what}, "{word}:<{what}>"')
        said.append(f"{word}: {text}")
    for i in ids:
        if state[i].type not in THEN_TYPES:
            raise LedgerError(
                f"--then {i}: {i} is {_a(state[i].type)}; a decision is carried out "
                f"by a {', '.join(THEN_TYPES[:-1])} or {THEN_TYPES[-1]}"
            )
    if said and (ids or a.then_task or len(said) > 1):
        raise LedgerError(
            f'--then "{said[0]}" stands alone: no entries, no --then-task and no '
            "second text beside it"
        )
    if not (ids or said or a.then_task):
        raise LedgerError(f"--then needs {THEN_FORMS}")
    old: Entry | None = state.get(eid)  # set: the entry; add and supersede: none
    home: Entry | None = state.get(str(f.get("stage", old.stage if old else "")))
    stage: str = (  # the stage of the decision, unless no work can go into it
        home.id if home is not None and home.status in ("open", "planned")
        else _default_stage(state, "task", False)
    )
    evs: list[dict[str, object]] = []
    first: int = _num(next_id(state, BUILTIN_TYPES["task"]))
    for k, given in enumerate(a.then_task):
        title, full = _cut_title(no_placeholder(given, "--then-task"))
        tid: str = f"{BUILTIN_TYPES['task']}-{first + k}"
        note: str = f"from {eid}"
        evs.append(make_event(who, "add", tid, {
            "type": "task", "title": title, "status": "open", "owner": "lead",
            "stage": stage, "note": _full_note(full, note) if full else note,
            "links": [eid], "refs": [],
        }))  # fmt: skip
        ids.append(tid)
    f["then"] = said[0] if said else ", ".join(dict.fromkeys(ids))
    links: object = f.get("links", old.links if old else [])
    have: list[str] = links if isinstance(links, list) else []
    # set: a stage of the old `then` leaves, else the decision could sign it off later
    # (not one that --link gives now); another id may be a link given by hand
    gone: set[str] = {
        i for i in (then_ids(old) if old else [])
        if i in state and state[i].type == "stage"
    } - set(_links(state, a.link))
    now: list[str] = _union([x for x in have if x not in gone or x in ids], ids)
    if ids or now != have:
        f["links"] = now
    return evs


def _say_then(state: dict[str, Entry], e: Entry, a: argparse.Namespace) -> None:
    """Receipt of --then and --then-task: what follows, entries with their status."""
    if not a.then and not a.then_task:
        return
    now: list[str] = [f"{i} {shown_status(state, state[i])}" for i in then_ids(e)]
    print(f"  then: {', '.join(now) or e.extra['then']}")
    if any(len(t.strip()) > TITLE_MAX for t in a.then_task):
        print(TITLE_CUT)  # D-549


# ---- why a stage was opened, and its checked result (T-508, D-637) -----------


def sentences(e: Entry) -> list[tuple[str, list[str], str]]:
    """The result of stage `e`, one (text, ids, verdict) per sentence. The ids stand
    at its end, "... released (T-5, D-3)"; without such a list the text is the whole
    line. The verdict is "" while nobody has checked it."""
    checks: list[str] = str(e.extra.get("result_check", "")).splitlines()
    out: list[tuple[str, list[str], str]] = []
    for k, line in enumerate(str(e.extra.get("result", "")).splitlines()):
        text, ids = line, []
        if m := _records(line):
            text, ids = m[1] + m[3], [x.strip() for x in m[2].split(",")]
        out.append((text, ids, checks[k] if k < len(checks) else ""))
    return out


def result_gap(e: Entry) -> str:
    """Why the result of stage `e` does not count as checked, "" when it does."""
    said: list[tuple[str, list[str], str]] = sentences(e)
    if not said:
        return "has no result"
    if not e.extra.get("result_check"):
        return "has a result that is not checked"
    bad: list[str] = [
        f"{k}. {v}" for k, (_, _, v) in enumerate(said, 1) if v != "supported"
    ]
    return f"has a result that does not hold: {'; '.join(bad)}" if bad else ""


def changed_since_check(
    events: list[tuple[int, dict[str, object]]], e: Entry
) -> list[str]:
    """The sentences of stage `e` with a record that ended after the line of the last
    check, as `1. It uses A. (D-2 superseded by D-3)`: superseded, dropped, shelved,
    reopened (closed again or not), or a decision made an event. A step forward
    (running, staged, done, a planned stage opened) ends nothing. [] for a result
    that is not checked."""
    if not e.extra.get("result_check"):
        return []
    was: dict[str, object] = {}
    since: dict[str, str] = {}
    for _, ev in events:
        eid: str = str(ev.get("id"))
        f: object = ev.get("f")
        if not isinstance(f, dict):
            continue
        if eid == e.id and f.get("result_check") and not _checks_another(e, f):
            since.clear()
        old: object = was.get(eid)
        new: object = f.get("status", old)
        if old and new not in (old, "running", "staged", "done") and (old, new) != (
            "planned", "open"
        ):
            by: str = f" by {f['superseded_by']}" if f.get("superseded_by") else ""
            since[eid] = "reopened" if new == "open" else f"{new}{by}"
        elif old and f.get("type") == "event":
            since[eid] = "an event now"
        was[eid] = new
    return [
        f"{k}. {text} ({', '.join(f'{i} {since[i]}' for i in ids if i in since)})"
        for k, (text, ids, _) in enumerate(sentences(e), 1)
        if any(i in since for i in ids)
    ]


def stage_texts(e: Entry) -> dict[str, str]:
    """STAGE_FIELDS of stage `e` as show prints them, those without a value left out;
    what an older kit did not ask for is NOT_RECORDED, a draft "not checked"."""
    f: dict[str, str] = {k: str(e.extra.get(k, "")) for k in STAGE_FIELDS}
    if e.type != "stage" or e.status not in ("open", "done"):
        return {k: v for k, v in f.items() if v}
    if f["result"] and not f["result_check"]:
        f["result_check"] = "not checked"
    if e.status == "done" and not f["result"] and not f["unchecked"]:
        f["result"] = NOT_RECORDED
    f["why"] = f["why"] or NOT_RECORDED
    return {k: v for k, v in f.items() if v}


def _one_line(text: str, flag: str) -> str:
    """`text` as one line; refused when it is empty or a copied placeholder."""
    line: str = " ".join(no_placeholder(text, flag).split())
    if not line:
        raise LedgerError(f"{flag} needs text")
    return line


def _signed_off(st: Entry, d: Entry) -> bool:
    """Whether decision `d` signed stage `st` off. Up to 0.3.8 the note says so, with
    the number the decision had then."""
    return d.id in _ids_of(st.extra.get("signed_off")) or d.id in st.links and any(
        re.search(rf"\bsign-off {i}\b", st.note) for i in (d.id, *numbers_before(d))
    )


def _from_ids(
    state: dict[str, Entry], given: list[str], closed: Entry | None = None
) -> list[str]:
    """--from: the decisions a stage comes from, also replaced ones, as real ids. A
    stage that is `closed` already may come from an event (what the day arranged),
    never from its own sign-off."""
    ids: list[str] = _links(state, given, "--from")
    for x in (state[i] for i in ids):
        if x.type != "decision" and not (closed and x.type == "event"):
            way: str = (
                f" (rk set {x.id} --type decision, with --owner, --then and --because, "
                "makes it one)" if x.type == "event" else ""
            )
            raise LedgerError(
                f"--from: {x.id} is {_a(x.type)}; a stage comes from decisions{way}"
            )
        if x.status == "dropped":
            raise LedgerError(f"--from: {x.id} is dropped; it decided nothing")
        if closed and _signed_off(closed, x):
            raise LedgerError(
                f"--from: {x.id} signed {closed.id} off; name what it was opened from, "
                "or leave --from out"
            )
    return ids


def _opening(
    state: dict[str, Entry], a: argparse.Namespace, cmd: str, links: list[str]
) -> dict[str, object]:
    """The fields that say why a stage opens; its `links` get the decisions."""
    ids: list[str] = _from_ids(state, a.from_)
    if a.why is None or a.why_by is None or not ids:
        raise LedgerError(f"{cmd} needs {WHY_FORMS}")
    return {
        "why": _one_line(a.why, "--why"), "why_by": a.why_by,
        "why_from": ", ".join(ids), "links": _union(links, ids),
    }  # fmt: skip


def _is_path(ref: str) -> bool:
    """A ref that names a file or folder (not a URL, not doi:...)."""
    return "://" not in ref and not NON_PATH_RE.match(ref)


def _linked_wt(repo: Path, p: Path) -> Path | None:
    """The linked git worktree of main checkout `repo` that path `p` lies in,
    nested in the repo (pm/worktrees/) or beside it, with or without a pm/ of
    its own: the nearest folder from `p` up with a `.git`, when that `.git`
    points at `repo` (`_main_checkout`); else None (bughunt H1, M3)."""
    top: Path = repo.resolve()
    p = p.resolve()
    for d in [p, *p.parents]:
        if d == top:
            return None
        if os.path.lexists(d / ".git"):
            return d if _main_checkout(d).resolve() == top else None
    return None


def _worktree(repo: Path) -> Path | None:
    """The linked worktree of `repo` the cwd is in (find_repo sends its ledger
    calls to `repo`, the main checkout); else None."""
    return _linked_wt(repo, Path.cwd())


def _wt_hint(repo: Path, wt: Path) -> str:
    return (
        f"a ref is checked against the main checkout {repo}, which holds the "
        f"ledger, not against the worktree {wt}: merge first, or give the path "
        "relative to the repo root once the file is there"
    )


def _abs_rel(r: str, roots: list[Path]) -> str | None:
    """Absolute path `r` relative to the first of `roots` it lies under (a
    trailing / kept); None if under none."""
    for root in roots:
        try:
            rel: str = Path(r).resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
        return rel + ("/" if r.endswith("/") and rel != "." else "")
    return None


def _posix_ref(ref: str) -> str:
    """A path ref with Windows separators turned into /, the one form the ledger
    stores. Only on Windows: elsewhere a backslash is a legal file name byte."""
    return ref.replace("\\", "/") if WINDOWS and _is_path(ref) else ref


def _norm_ref(ref: str) -> str:
    """A path ref in one spelling (`./pm//x/../y/` -> `pm/y/`, a trailing /
    kept); a URL, doi:... or an empty ref as given (bughunt L1)."""
    if not ref or not _is_path(ref):
        return ref
    n: str = posixpath.normpath(ref)
    return n + "/" if ref.endswith("/") and n not in (".", "/") else n


def _outside(ref: str) -> bool:
    """A stored path ref that breaks in a clone: absolute, or above the root.
    On Windows also /x (rooted, no drive) and C:x (a drive prefix): `repo / ref`
    leaves the repo for both, though Path.is_absolute() is False for them."""
    return _is_path(ref) and (
        Path(ref).is_absolute()
        or ref.startswith("/")
        or (WINDOWS and re.match(r"[A-Za-z]:", ref) is not None)
        or posixpath.normpath(ref).split("/")[0] == ".."
    )


def _rel_refs(
    repo: Path, refs: list[str], flag: str = "--ref", strict: bool = True
) -> list[str]:
    """`refs` with absolute paths under the repo root made repo-relative (the
    ledger is committed: no home paths in it); an absolute path into a linked
    worktree of the repo (`_linked_wt`) relative to that worktree, never as a
    path into it. `strict`: refuse an empty ref and a path outside the repo
    (absolute or ../); else such a ref stays as given (--ref-drop must be able
    to name an old bad ref). Windows separators become / first (_posix_ref)."""
    out: list[str] = []
    for given in refs:
        if strict and not given.strip():
            raise LedgerError(f"{flag} '': empty; give a path, a URL or doi:...")
        r: str = _posix_ref(given)
        rel: str = r
        if _is_path(r) and Path(r).is_absolute():
            wt: Path | None = _linked_wt(repo, Path(r))
            rel = _abs_rel(r, [repo] if wt is None else [wt]) or r
        rel = _norm_ref(rel)
        if strict and _outside(rel):
            raise LedgerError(
                f"{flag} {given}: outside the repo {repo.resolve()}; a ref is a path "
                "relative to the repo root, a URL (://) or doi:..."
            )
        out.append(rel)
    return out


def _there(p: Path) -> bool:
    """True if p exists; an over-long name is absent, not an error.

    Path.exists() raises OSError for it before Python 3.12.
    """
    return os.path.exists(p)


def _check_refs(repo: Path, refs: list[str]) -> list[str]:
    """`refs` made repo-relative (_rel_refs); refused if a path does not exist
    in the checkout that holds the ledger. A ref given in or into a linked
    worktree (the cwd's, or an absolute path into one) says so (H1, M3)."""
    out: list[str] = _rel_refs(repo, refs)
    here: Path | None = _worktree(repo)
    wts: list[Path | None] = [
        _linked_wt(repo, Path(p)) if _is_path(p) and Path(p).is_absolute() else here
        for p in map(_posix_ref, refs)
    ]
    missing: list[tuple[str, Path | None]] = [
        (r, wt) for r, wt in zip(out, wts) if _is_path(r) and not _there(repo / r)
    ]
    only_wt: list[tuple[str, Path]] = [
        (r, wt) for r, wt in missing if wt is not None and _there(wt / r)
    ]
    if only_wt:
        wt: Path = only_wt[0][1]
        this: str = "this" if wt == here else "the"
        raise LedgerError(
            f"--ref {', '.join(r for r, _ in only_wt)}: exists in {this} worktree "
            f"{wt} but not in the main checkout; {_wt_hint(repo, wt)}"
        )
    if missing:
        in_wt: Path | None = next((wt for _, wt in missing if wt is not None), None)
        raise LedgerError(
            f"--ref {', '.join(r for r, _ in missing)}: no such file or folder "
            f"(relative to the repo root {repo}); write it first, or give a URL "
            "(://) or doi:..." + (f"; {_wt_hint(repo, in_wt)}" if in_wt else "")
        )
    return out


def _note_plus(old: str, text: str) -> str:
    """`text` on a new line after the old note; notes are never cut."""
    return f"{old}\n{text}" if old else text


def _check_stage_open(
    state: dict[str, Entry],
    sid: str,
    typ: str,
    status: str,
    fix: str,
    imported: bool = False,
) -> None:
    """Refuse putting an open or running task (or stage) into a stage that is
    done. Only tasks block a stage close; for any other type `stage` means
    "raised in", and an open one may sit in (or be set into) a closed stage. A
    stage entry keeps the old rule: no open stage inside a done one. D-32 (work
    runs only in an open stage): a dropped stage takes no entry, a planned or
    shelved one no running or staged entry; both not for `imported` history (as
    it was)."""
    st: Entry | None = state.get(sid) if sid else None
    if st is not None and not imported and st.status == "dropped":
        raise LedgerError(f"{sid} is dropped and takes no entry: {fix}")
    if (
        st is not None
        and not imported
        and status in ("running", "staged")
        and st.status in ("planned", "shelved")
    ):
        way: str = "open the stage: " + (
            f"rk stage-open {sid}" if st.status == "planned"
            else f"rk set {sid} --status planned, then rk stage-open {sid}"
        )
        if _imported(st):  # an imported shelved stage is not planned again
            way = fix
        raise LedgerError(
            f"{sid} is {st.status}: a {status} {typ} cannot go into it (work runs "
            f"only in an open stage): close or shelve it first, or {way}"
        )
    if (
        typ in ("task", "stage")
        and st is not None
        and status in OPEN_STATUSES
        and st.status == "done"
    ):
        art: str = "an" if status == "open" else "a"
        raise LedgerError(
            f"{sid} is closed (done); {art} {status} {typ} cannot go into it: {fix}"
        )


def _check_stage_startable(state: dict[str, Entry], e: Entry) -> None:
    """Refuse starting `e` (rk start, brief-check) while its stage is planned or
    shelved: work runs only in an open stage. An imported shelved stage cannot
    be planned again, so its text gives no way back."""
    st: Entry | None = state.get(e.stage) if e.stage else None
    if st is None or st.status not in ("planned", "shelved"):
        return
    if st.status == "planned":
        raise LedgerError(f"stage {st.id} is planned: rk stage-open {st.id} first")
    way: str = (
        "" if _imported(st)
        else f": rk set {st.id} --status planned, then rk stage-open {st.id}"
    )
    raise LedgerError(f"stage {st.id} is shelved{way}")


def _max_nn(state: dict[str, Entry]) -> int:
    """The highest NN of a stage title NN[letter]-<kind>-<topic>, imported stages
    too (else the next NN can hit a legacy folder); 0 if none."""
    return max(
        (
            int(x.title.split("-", 1)[0].rstrip(string.ascii_lowercase))
            for x in state.values()
            if x.type == "stage" and STAGE_RE.match(x.title)
        ),
        default=0,
    )


def _stage_dir(e: Entry) -> str:
    """The folder of stage `e`: pm/stages/P-<n>-<kind>-<topic>/ (n of S-n) for a
    planned title (not imported), else pm/stages/<title>/. The folder keeps the number
    the stage was planned with when it gets another one."""
    if not _imported(e) and PLAN_RE.match(e.title):
        first: str = (numbers_before(e) or [e.id])[0]
        return f"pm/stages/P-{_num(first)}-{e.title}/"
    return f"pm/stages/{e.title}/"


def _queue(state: dict[str, Entry]) -> list[Entry]:
    """The plan queue: the planned stages by their `queue` value (a Fraction as
    a string), then by id. A shelved stage's stale value is not looked at."""
    return sorted(
        (x for x in state.values() if x.type == "stage" and x.status == "planned"),
        key=lambda x: (Fraction(str(x.extra.get("queue", "0"))), _num(x.id)),
    )


def _queue_end(state: dict[str, Entry]) -> str:
    """The queue value of a newly planned stage: after the last planned one."""
    q: list[Entry] = _queue(state)
    if not q:
        return "1"
    return str(math.floor(Fraction(str(q[-1].extra.get("queue", "0")))) + 1)


def _queue_slot(
    state: dict[str, Entry], before: str | None, after: str | None
) -> str:
    """The queue value for a place: midway between planned stage `before` and its
    predecessor (its value - 1 when it is first), or between `after` and its
    successor (its value + 1 when it is last); the end when neither is given.
    The caller leaves the moved stage out of `state`."""
    ref: str | None = before if before is not None else after
    if ref is None:
        return _queue_end(state)
    flag: str = "--before" if before is not None else "--after"
    tid: str = resolve(state, ref, stage=True)
    if state[tid].status != "planned":
        raise LedgerError(
            f"{flag} {ref}: {tid} is {state[tid].status}; the target must be a "
            "planned stage"
        )
    q: list[Entry] = _queue(state)
    vals: list[Fraction] = [Fraction(str(x.extra.get("queue", "0"))) for x in q]
    i: int = [x.id for x in q].index(tid)
    if before is not None:
        return str((vals[i - 1] + vals[i]) / 2 if i else vals[i] - 1)
    return str((vals[i] + vals[i + 1]) / 2 if i + 1 < len(vals) else vals[i] + 1)


def _forecast(state: dict[str, Entry]) -> dict[str, str]:
    """`~NN` of each planned stage in queue order, as stage-open would give it
    now: the next free NN after `_max_nn` per plain stage; a follow-up (field
    `follows`, a stage with an NN) takes the next free letter of that NN and no
    place in the count. Shelved stages have none. Nothing is stored."""
    used: set[str] = set()
    out: dict[str, str] = {}
    for e in _queue(state):
        t: Entry | None = state.get(str(e.extra.get("follows", "")))
        codes: Iterator[str] = (
            f"{n:02d}" for n in itertools.count(_max_nn(state) + 1)
        )
        if t is not None and STAGE_RE.match(t.title):
            nn: str = t.title.split("-", 1)[0].rstrip(string.ascii_lowercase)
            codes = iter([nn + c for c in string.ascii_lowercase[1:]])
        code: str | None = next(
            (c for c in codes if c not in used and not _matches(state, c)), None
        )
        if code is not None:  # none: the letters b to z are all taken
            used.add(code)
            out[e.id] = f"~{code}"
    return out


# public names for the viewer (ui.py); the private ones stay for the tests
plan_queue = _queue
plan_forecast = _forecast


def _open_title(state: dict[str, Entry], topic: str, follows: str | None) -> str:
    """The title of `add stage <kind>-<topic> --open`: the next NN, or with
    `follows` (a stage NN[letter]-...) its NN plus the next letter from b. A code
    that already names an entry (a label, an imported stage) is skipped."""
    codes: Iterator[str] = (f"{n:02d}" for n in itertools.count(_max_nn(state) + 1))
    if follows is not None:
        st: Entry = state[resolve(state, follows, stage=True)]
        if st.status == "planned":
            raise LedgerError(
                f"--follows {follows}: {st.id} ({st.title}) is planned and has no NN "
                "yet; follow an opened stage"
            )
        if st.status not in ("open", "done"):
            raise LedgerError(
                f"--follows {follows}: {st.id} ({st.title}) is {st.status}; follow an "
                "open or done stage"
            )
        if not STAGE_RE.match(st.title):
            raise LedgerError(
                f"--follows {follows}: {st.id} ({st.title}) has no NN title "
                f"({STAGE_FORM})"
            )
        nn: str = st.title.split("-", 1)[0].rstrip(string.ascii_lowercase)
        codes = iter([nn + c for c in string.ascii_lowercase[1:]])
    for code in codes:
        if not _matches(state, code):
            return f"{code}-{topic}"
    raise LedgerError(f"--follows {follows}: the letters b to z are all taken")


def _repo(a: argparse.Namespace) -> Path:
    return find_repo(a.repo, explicit=True) if a.repo else find_repo(Path.cwd())


# ---- views ------------------------------------------------------------------


def age(ts: str, now: datetime) -> str:
    """'45m', '5h' or '3d'; a date-only ts counts from local midnight."""
    try:
        then: datetime = datetime.fromisoformat(ts).astimezone()
    except ValueError:
        return "?"
    secs: int = max(int((now - then).total_seconds()), 0)
    if secs < 3600:
        return f"{secs // 60}m"
    if secs < 86400:
        return f"{secs // 3600}h"
    return f"{secs // 86400}d"


def _since(e: Entry) -> str:
    """Age base: a running entry counts from its latest start, others from creation."""
    return e.started if e.status == "running" and e.started else e.created


def _num(eid: str) -> int:
    return int(eid.rsplit("-", 1)[1])


def _is_open(e: Entry) -> bool:
    """Stored: what checks decide on (drop, stage-close, start, records)."""
    return e.status in OPEN_STATUSES


def shown_status(state: dict[str, Entry], e: Entry) -> str:
    """The status shown (D-56; display only, nothing stored): an open entry
    that is not a stage, in a planned or shelved stage, shows that stage's
    status; a claimed (open) stage shows running (R4); any other entry its
    stored status."""
    if e.claim:
        return "running"
    st: Entry | None = state.get(e.stage) if e.stage else None
    if e.type != "stage" and e.status == "open" and st is not None:
        if st.status in ("planned", "shelved"):
            return st.status
    return e.status


def _shown_with_claim(state: dict[str, Entry], e: Entry) -> str:
    """`shown_status`, and for a claimed stage the session's short token (`sid_token`):
    `running aaaaaaaa` (R4: rk list, STATUS.md)."""
    return shown_status(state, e) + (f" {sid_token(e.claim)}" if e.claim else "")


def _line_word(e: Entry, word: str, own: str) -> str:
    """`word`, the status in a line that does not name the type: `event` in place of
    `done` for rk's event (D-641), which would read like a decision. `own`:
    `own_event` of the repo."""
    return "event" if e.type == "event" and word == "done" and not own else word


def _has_status(state: dict[str, Entry], e: Entry, status: str) -> bool:
    """`--status` match: the shown status; a claimed stage shows running but is
    stored open, so --status open lists it too (DB-111 F3)."""
    return shown_status(state, e) == status or (bool(e.claim) and e.status == status)


def _shown_open(state: dict[str, Entry], e: Entry) -> bool:
    """In the open list and its counts (rk list, STATUS.md): shown open."""
    return shown_status(state, e) in OPEN_STATUSES


def _imported(e: Entry) -> bool:
    return e.extra.get("imported") is True


def _sort_key(e: Entry) -> tuple[int, int, str, int]:
    """Running first, then open, then the rest; then type order, then id number."""
    rank: int = 0 if e.status == "running" else 1 if _is_open(e) else 2
    builtin: list[str] = list(BUILTIN_TYPES)
    trank: int = builtin.index(e.type) if e.type in builtin else len(builtin)
    return (rank, trank, e.type, _num(e.id))


def _clip(line: str, width: int = LINE_MAX) -> str:
    return line if len(line) <= width else line[: width - 3] + "..."


def _item(e: Entry, now: datetime, width: int = LINE_MAX) -> str:
    return _clip(
        f"- {e.id} ({e.owner}, {age(_since(e), now)}) {e.title}"
        + (" [imported]" if _imported(e) else ""),
        width,
    )


def _staged_item(e: Entry, now: datetime) -> str:
    """Staged block line: the item, then ` -- ` and the note. Over LINE_MAX the
    note (first line, at most 40 characters) stays whole and the title is cut."""
    reason: str = str(e.extra.get("reason") or "-")
    line: str = f"{_item(e, now)} -- {_cut(reason)}"
    if len(line) <= LINE_MAX:
        return line
    tail: str = f" -- {reason.splitlines()[0][:40]}"
    return _clip(_item(e, now, LINE_MAX - len(tail)) + tail)


def _stage_line(e: Entry, state: dict[str, Entry], now: datetime) -> str:
    mine: list[Entry] = [
        x for x in state.values() if x.type == "task" and x.stage == e.id
    ]
    parts: list[str] = [
        f"{n} {s}"
        for s in OPEN_STATUSES[::-1]
        if (n := sum(1 for x in mine if x.status == s))
    ]
    tasks: str = ", ".join(parts) or "none"
    return _clip(
        f"- {e.id} {e.title} ({_shown_with_claim(state, e)} {age(_since(e), now)}; "
        f"tasks: {tasks})"
    )


def _open_entries(state: dict[str, Entry], stage: Entry) -> int:
    """How many open or running entries (any type) belong to `stage`."""
    return sum(1 for x in state.values() if x.stage == stage.id and _is_open(x))


def _planned_line(state: dict[str, Entry]) -> str:
    """`planned 3: ~03 paper-scan (2 entries), ~04 paper-draft (1), ...` in
    queue order, the open entries of each stage when not 0 (D-56; the first such
    count names its unit), cut between items to LINE_MAX with `+k more`; ""
    when no stage is planned."""
    fc: dict[str, str] = _forecast(state)
    items: list[str] = []
    first: bool = True  # the first count names its unit
    for e in _queue(state):
        k: int = _open_entries(state, e)
        unit: str = (" entry" if k == 1 else " entries") if first else ""
        first = first and not k
        tail: str = f" ({k}{unit})" if k else ""
        items.append(f"{fc.get(e.id, '~?')} {e.title}{tail}")
    n: int = len(items)
    line: str = ""
    for k in range(n, -1, -1):  # k = items shown; k = 0 always fits
        more: list[str] = (
            [f"+{n - k} more: rk list --status planned"] if k < n else []
        )
        line = f"planned {n}: " + ", ".join(items[:k] + more)
        if len(line) <= LINE_MAX:
            break
    return line if n else ""


def render_status(state: dict[str, Entry], now: datetime) -> str:
    open_: list[Entry] = sorted(  # shown open: D-56
        (e for e in state.values() if _shown_open(state, e)), key=_sort_key
    )
    stages: list[Entry] = [e for e in open_ if e.type == "stage"]
    rest: list[Entry] = [e for e in open_ if e.type != "stage"]
    stamp: str = now.isoformat(timespec="seconds")
    out: list[str] = [
        "# Status (generated)",
        "",
        f"Generated from {LEDGER_REL} by rk.py at {stamp}. "
        f"Do not edit: hand edits are blocked and overwritten. Open: {len(open_)}.",
    ]

    def section(title: str, lines: list[str]) -> None:
        if lines:
            out.extend(["", f"## {title}", *lines])

    section("Stages", [_stage_line(e, state, now) for e in stages])
    section(  # D-49: work done, not on the base branch yet; the note says where
        "Staged (done, not landed)",
        [_staged_item(e, now) for e in rest if e.status == "staged"],
    )
    section(
        "Running",
        [_item(e, now) for e in rest if e.status == "running" and e.owner != "user"],
    )
    section(
        "Needs you",
        [_item(e, now) for e in rest if e.owner == "user" and e.status != "staged"],
    )
    fixed: dict[str, str] = {
        "task": "Open tasks",
        "fetch": "Open fetches",
        "debt": "Open debt",
        "handoff": "Open handoffs",
        "deferred": "Deferred",
    }
    declared: list[str] = sorted({e.type for e in rest} - set(BUILTIN_TYPES))
    for typ, title in [*fixed.items(), *((t, f"Open {t}") for t in declared)]:
        section(
            title,
            [
                _item(e, now)
                for e in rest
                if e.type == typ and e.status == "open" and e.owner != "user"
            ],
        )
    fc: dict[str, str] = _forecast(state)
    planned: list[str] = []
    for e in _queue(state):  # each stage, then its entries shown planned (D-56)
        planned.append(
            _clip(
                f"- {fc.get(e.id, '~?')} {e.id} {e.title} "
                f"(entries: {_open_entries(state, e)})"
            )
        )
        planned += [
            _clip(f"  {_item(x, now)}")
            for x in sorted(state.values(), key=_sort_key)
            if x.stage == e.id and shown_status(state, x) == "planned"
        ]
    section("Planned stages", planned)
    shelved: list[Entry] = sorted(  # known, not planned now: not in the open view
        (e for e in state.values() if shown_status(state, e) == "shelved"),
        key=_sort_key,
    )
    section("Shelved", [_item(e, now) for e in shelved])
    decs: list[Entry] = [
        e for e in state.values() if e.type == "decision" and e.status == "done"
    ]
    decs.reverse()  # the newest first: `state` is in the order they were added
    section(
        "Recent decisions",
        [
            _clip(f"- {e.id} ({e.owner}, {e.created[:10]}) {e.title}")
            for e in decs[:RECENT_DECISIONS]
        ],
    )
    return "\n".join(out) + "\n"


def write_status(
    repo: Path, state: dict[str, Entry], after_write: bool = False
) -> None:
    """Regenerate STATUS.md. `after_write`: ledger lines were just written. Then a
    file error (a full disk; on Windows a STATUS.md that a sync client, an editor or
    a scanner keeps locked past replace_file's retries) is a warning on stderr, not an
    error: the ledger is right and `rk render` catches up (D-130)."""
    path: Path = repo / STATUS_REL
    tmp: Path = path.with_name(path.name + ".tmp")
    try:
        write_utf8(tmp, render_status(state, datetime.now().astimezone()))
        replace_file(tmp, path)
    except OSError as err:
        if not after_write:
            raise
        try:
            tmp.unlink(missing_ok=True)  # ours, written just above
        except OSError:
            pass
        why: str = f"could not be written ({err.strerror})"
        if WINDOWS and isinstance(err, PermissionError):
            why = "is locked by another process"
        print(
            f"warning: ledger written, but {STATUS_REL} {why} and was not refreshed; "
            "run rk render later",
            file=sys.stderr,
        )


def _list_key(
    state: dict[str, Entry], e: Entry
) -> tuple[int, int, tuple[int, int, str, int]]:
    """Shown open before the rest (D-56); within each: stages, handoffs, owner
    user, the rest."""
    group: int = (
        0 if e.type == "stage"
        else 1 if e.type == "handoff"
        else 2 if e.owner == "user"
        else 3
    )
    return (0 if _shown_open(state, e) else 1, group, _sort_key(e))


def _more(k: int) -> str:
    return f"+{k} more: narrow with --type/--owner/--stage, or --limit 0"


def list_rows(
    state: dict[str, Entry],
    *,
    type_: str | None,
    owner: str | None,
    stage: str | None,
    include_closed: bool,
    status: str | None = None,
) -> tuple[list[Entry], list[Entry]]:
    """The selection of `rk list`, before its limit: (the shown-open entries,
    the entries the list shows, in its order). `list --json` uses it too."""
    rows: list[Entry] = [
        e
        for e in state.values()
        if (type_ is None or e.type == type_)
        and (owner is None or e.owner == owner)
        and (stage is None or e.stage == stage)
        and (status is None or _has_status(state, e, status))
    ]
    opens: list[Entry] = [e for e in rows if _shown_open(state, e)]  # D-56
    listed: list[Entry] = opens if stage is None else [  # --stage: its entries too
        e for e in rows if _is_open(e)
    ]
    shown: list[Entry] = sorted(
        rows if include_closed or status is not None else listed,
        key=lambda e: _list_key(state, e),
    )
    if status in ("planned", "shelved"):  # each stage, then its entries (D-56)
        order: list[str] = (
            [x.id for x in _queue(state)] if status == "planned"  # queue order
            else [x.id for x in shown if x.type == "stage"]
        )

        def at(e: Entry) -> tuple[int, int]:
            anchor: str = e.id if e.type == "stage" else e.stage
            pos: int = order.index(anchor) if anchor in order else len(order)
            return (pos, 0 if e.type == "stage" else 1)

        shown.sort(key=at)  # stable: the list order within one stage
    return opens, shown


def format_list(
    state: dict[str, Entry],
    now: datetime,
    *,
    type_: str | None,
    owner: str | None,
    stage: str | None,
    limit: int,
    include_closed: bool,
    status: str | None = None,
    own: str,
) -> str:
    opens, shown = list_rows(
        state, type_=type_, owner=owner, stage=stage,
        include_closed=include_closed, status=status,
    )
    fc: dict[str, str] = _forecast(state)
    # --status of a not-open status: its own head, counts in list order (DB-41)
    closed_view: bool = status is not None and status not in OPEN_STATUSES
    counts: dict[str, int] = {}
    for e in shown if closed_view else sorted(opens, key=_sort_key):
        counts[e.type] = counts.get(e.type, 0) + 1
    running: int = sum(1 for e in opens if shown_status(state, e) == "running")
    staged: int = sum(1 for e in opens if e.status == "staged")
    parts: list[str] = [f"{t} {c}" for t, c in counts.items()]
    head: str = ""
    for k in range(len(parts), -1, -1):  # within LINE_MAX, cut between counts
        shown_parts: list[str] = parts[:k] + (["..."] if k < len(parts) else [])
        if closed_view:
            head = f"{status} {len(shown)}"
        else:
            head = f"open {len(opens)} (running {running}"
            head += f", staged {staged})" if staged else ")"
        head += ": " + ", ".join(shown_parts) if shown_parts else ""
        if len(head) <= LINE_MAX:
            break
    lines: list[str] = [head]
    unfiltered: bool = type_ is None and owner is None and stage is None
    planned: str = _planned_line(state) if unfiltered and status is None else ""
    if planned:  # line 2: the session-start hook prints this list as it is
        lines.append(planned)
    cap: list[Entry] = shown[:limit] if limit else shown
    sw: int = max(  # DB-111 F6: the status column fits `running <sid8>`
        [7, *(len(_shown_with_claim(state, e)) for e in cap)]
    )
    for e in cap:
        title: str = ("[imp] " if _imported(e) else "") + e.title
        if e.status == "planned":  # forecast and entries, as in STATUS.md (D-56)
            m: int = _open_entries(state, e)
            title = f"{fc.get(e.id, '~?')} {title} ({m} entr{'y' if m == 1 else 'ies'})"
        word: str = _line_word(e, _shown_with_claim(state, e), own)
        lines.append(
            _clip(
                f"{e.id:<5} {word:<{sw}} {e.owner[:8]:<8} "
                f"{age(_since(e), now):>4}  {title}"
            )
        )
    if len(cap) < len(shown):
        lines.append(_more(len(shown) - len(cap)))
    return "\n".join(lines)


# ---- commands ---------------------------------------------------------------


def _add_step(
    a: argparse.Namespace, types: dict[str, str], own: str, key_links: bool = False
) -> Callable[[dict[str, Entry]], tuple[str, dict[str, object]]]:
    """Validate an add (what needs no ledger state now); the returned step checks
    the rest against a state and gives (new id, event fields). Shared by add and
    import. `own`: `own_event` of the repo. `key_links`: links "@KEY" pass unchecked
    (import resolves them)."""
    typ: str = check_type(a.type, types)
    event: bool = typ == "event" and not own  # D-641: a title is enough
    born: str = "done" if typ == "decision" or event else "open"
    # D-549: a long title is cut (the full text heads the note); imported rows and
    # stage names (a folder name) are still refused
    title, full = (
        (_title(a.title), "") if a.imported or typ == "stage" else _cut_title(a.title)
    )
    if a.imported:  # DB-93, D-209: no silent `lead`, no ending without a reason
        why: list[str] = []
        if not (a.owner or "").strip():
            why.append(
                "owner is required (who did or decided it; there is no default)"
            )
        end: str = a.status or born
        if end in ("done", "dropped") and not (a.note or "").strip() and not event:
            why.append(f"a {end} row needs a note: why it ended")
        if why:
            raise LedgerError("; ".join(why))
    if typ == "decision" and a.owner is None:
        raise LedgerError(
            "a decision needs --owner (who decided: user, lead or a teammate name)"
        )
    import_only: list[str] = [
        flag
        for flag, val in (
            ("--date", a.date),
            ("--legacy-id", a.legacy_id),
            ("--source", a.source),
        )
        if val is not None
    ]
    if a.status == "planned":
        raise LedgerError(
            "--status planned: a stage is planned by add stage <kind>-<topic> "
            "without --status; no other add and no import row sets it"
        )
    if a.status == "staged":  # D-50: one way in
        raise LedgerError(
            "--status staged: an entry is staged by rk staged ID --note TEXT --desc "
            "TEXT, no add sets it"
        )
    if a.status in ("superseded", "shelved"):  # shelved needs a reason: rk shelve
        import_only.append(f"--status {a.status}")
    if import_only and not a.imported:
        raise LedgerError(f"{', '.join(import_only)}: only with --imported")
    # DB-106, D-162: every add; imports and events (D-641) exempt
    if not a.imported and not event and not _desc_of(a):
        raise LedgerError(NO_DESC)
    _check_decision(a, typ, f"'{title}'")
    why_f: dict[str, object] = (  # D-636; imported history: as it was
        _why_fields(a, "" if a.imported else "add decision") if typ == "decision"
        else {}
    )
    if a.imported and not a.source:
        raise LedgerError("--imported needs --source FILE:LINE")
    if a.date is not None:
        try:
            date.fromisoformat(a.date)
        except ValueError:
            raise LedgerError(f"--date '{a.date}': want YYYY-MM-DD") from None
    new_stage: bool = typ == "stage" and not a.imported
    plain: str = "planned" if new_stage and not a.open else born
    status: str = a.status or plain
    if event and status in OPEN_STATUSES:
        raise LedgerError(
            f"--status {status}: an event has happened when it is logged; what is "
            'still to do is a task: add task "<title>" --note N --desc T'
        )
    if typ == "decision" and status in OPEN_STATUSES:
        raise LedgerError(
            "a decision is in force when logged (status done); an open question "
            'for the user is a deferred entry: add deferred "<question>" --owner '
            'user --desc "<text>"'
        )
    if new_stage and status != plain:
        raise LedgerError(
            f"--status {status}: a new stage is planned (add stage <kind>-<topic>) "
            "or opened with --open, and closed with stage-close; another status "
            "only with --imported"
        )
    if typ == "task" and not a.imported and not a.note.strip():
        raise LedgerError(TASK_NOTE)
    if (a.open or a.follows is not None) and not new_stage:
        raise LedgerError(
            "--open and --follows: only on a new stage, add stage <kind>-<topic> "
            "[--open] [--follows S-m]"
        )
    if (a.why is not None or a.why_by is not None or a.from_) and not a.open:
        raise LedgerError(
            "--why, --why-by and --from: a stage takes them when it opens (stage-open "
            "S-n, or add stage <kind>-<topic> --open)"
        )
    if a.next is not None and not event:
        raise LedgerError(
            "--next: only on add event, the next step for whoever goes on"
        )
    if (a.before is not None or a.after is not None) and (not new_stage or a.open):
        raise LedgerError(
            "--before/--after: only when a stage is planned (add stage "
            "<kind>-<topic>, without --open)"
        )
    if a.open and not PLAN_RE.match(title):
        raise LedgerError(
            f"stage title '{title}' with --open: want {PLAN_FORM}, the NN is "
            "computed (letters, digits, _ . - in the topic)"
        )
    if new_stage and not a.open and STAGE_RE.match(title):
        raise LedgerError(
            f"stage title '{title}' has an NN: use <kind>-<topic>; the NN comes at "
            "stage-open; to open it now: rk add stage <kind>-<topic> --open --desc T"
        )
    if new_stage and not PLAN_RE.match(title):
        raise LedgerError(
            f"stage title '{title}' is not a stage name; want {PLAN_FORM} "
            "(letters, digits, _ . - in the topic)"
        )
    label: str | None = _label(a.label, "--label") if a.label is not None else None
    milestone: str | None = _milestone(a.milestone)
    checked: str = _checked_of(a)  # as close stores it, on what close takes
    if a.checked is not None and (
        a.status != "done" or born != "open" or typ == "stage"
    ):
        raise LedgerError(
            "--checked: only with --status done, and not on a decision, stage or event"
        )
    # the stand-in owner (DB-120) only here, after every refusal above
    owner: str = _name(a.owner or "lead", "--owner")

    def step(state: dict[str, Entry]) -> tuple[str, dict[str, object]]:
        name: str = _title(_open_title(state, title, a.follows)) if a.open else title
        eid: str = next_id(state, types[typ])
        folder: list[str] = []
        if new_stage:  # the P- form of `_stage_dir` while planned
            pre: str = f"P-{_num(eid)}-" if status == "planned" else ""
            folder = [f"pm/stages/{pre}{name}/"]
        refs: list[str] = list(dict.fromkeys([*folder, *a.ref]))
        links: list[str] = []  # "@KEY" links stay as given; import resolves them
        for x in a.link:  # T-422: a value may list several ids (A,B,C)
            links += [x] if key_links and x.startswith("@") else _links(state, [x])
        stage: str = (
            resolve(state, a.stage, stage=True)
            if a.stage
            else _default_stage(state, typ, a.imported)
        )
        _check_stage_open(  # imported history: as it was
            state, stage, typ, status, "pass --stage with an open stage", a.imported
        )
        if label is not None:
            _check_label(state, label, eid)
        _check_names(state, typ, name, a)
        f: dict[str, object] = {
            "type": typ,
            "title": name,
            "status": status,
            "owner": owner,
            "stage": stage,
            "note": _full_note(full, a.note) if full else a.note,
            "links": list(dict.fromkeys(links)),
            "refs": refs,
            **why_f,
        }
        if a.open:
            f.update(_opening(state, a, "add stage --open", list(dict.fromkeys(links))))
        if a.next is not None:
            f["next"] = _one_line(a.next, "--next")
        if status == "done" and typ != "stage" and born == "open" and (
            checked or not a.imported
        ):
            f["checked"] = checked  # empty too (`proof`)
        if a.pin:  # design v2 3.1: a boolean and a string field, no new event
            f["pin"] = True
        if milestone is not None:
            f["milestone"] = milestone
        if label is not None:
            f["legacy_id"] = label
        if _desc_of(a):
            f["desc"] = _desc_of(a)
        if status == "planned":
            f["queue"] = _queue_slot(state, a.before, a.after)
            if a.follows is not None:  # stage-open falls back to it
                _open_title(state, name, a.follows)  # the target must have an NN
                f["follows"] = resolve(state, a.follows, stage=True)
        if a.imported:
            f["imported"] = True
            f["source"] = a.source
            if a.legacy_id is not None:
                f["legacy_id"] = a.legacy_id
            if a.date is not None:
                f["date"] = a.date
        return eid, f

    return step


# A decision's own words that it replaces another one (index link kind
# says-replaces, and the add-time note): "supersedes D-3", "replacing D-3 and
# D-4", "replaces the rule of D-3", "instead of the tabs of D-3", "(was D-3)",
# "no longer as D-3 said", "D-3 no longer holds". Up to SAYS_GAP plain words may
# stand between a verb or "instead of" and the id. No claim: "replaced by D-3"
# (this one is the replaced one), "instead of waiting for D-3", and a cause,
# since "no longer" and "was" take no free words ("no longer needed because
# D-3 ...", "the trigger was D-3"). Only explicit wording (D-244, DB-138).
SAYS_GAP: int = 3  # words allowed between "replaces" and the id it names
_SAYS_ID: str = r"D-[1-9][0-9]*"
_SAYS_IDS: str = rf"{_SAYS_ID}(?:\s*(?:,|/|&|\+|\band\b|\bor\b)\s*{_SAYS_ID})*"
_SAYS_SEP: str = r"[^\w.;]+"  # never across a sentence end
_SAYS_WORDS: str = rf"(?:{_SAYS_SEP}[A-Za-z']+){{0,{SAYS_GAP}}}{_SAYS_SEP}"
_SAYS_HOLDS: str = r"(?:holds?|appl(?:y|ies)|valid|in\s+force|stands?)"
SAYS_REPLACES_RE: re.Pattern[str] = re.compile(
    rf"(?i:\b(?:supersed|replac|overrid)\w*"
    rf"|\binstead\s+of(?!{_SAYS_SEP}[A-Za-z']*ing\b))"
    rf"(?!\s+by\b){_SAYS_WORDS}({_SAYS_IDS})\b"
    rf"|(?i:\bno\s+longer\s+as)\s+(?i:in\s+)?({_SAYS_IDS})\b"
    rf"|(?<=\()(?i:was)\s+({_SAYS_IDS})\b"
    rf"|\b({_SAYS_IDS})\b{_SAYS_SEP}(?i:(?:is|are)\s+)?"
    rf"(?i:no\s+longer\s+{_SAYS_HOLDS})\b"
)
SAYS_VERB_RE: re.Pattern[str] = re.compile(r"\b(?:supersed|replac|overrid)\w*", re.I)
# a passive "replaced ... by D-n" names the newer one, no claim (DB-147), also
# over a line end (re.S)
SAYS_PASSIVE_RE: re.Pattern[str] = re.compile(
    r"(?:supersed|replac|overrid)(?:ed|den)\b.*\bby\b", re.I | re.S
)
# "May" is the month, no denial, next to a number ("May 2027", "5 May") or
# after one of these (DB-154)
_MONTH_BEFORE: frozenset[str] = frozenset(
    {"in", "from", "since", "until", "of", "by", "early", "late", "mid"}
)
# a denial, a contrast ("instead of / rather than replacing"), a question or a
# condition before the verb: no claim (D-244, DB-139, DB-141)
DENIALS: frozenset[str] = frozenset({
    "not", "never", "no", "without", "cannot", "neither", "nor", "instead",
    "rather", "if", "whether", "should", "would", "could", "might", "may",
})
# a clause ends at ; or a line end, and at . ! ? before a blank ("v0.3" is
# none), but not at the dot of an abbreviation such as "e.g." (DB-140)
_ABBREVIATIONS: tuple[str, ...] = (
    "e.g", "i.e", "etc", "vs", "cf", "approx", "incl", "resp", "esp", "viz",
)
_CLAUSE_END: str = (
    "".join(rf"(?<!\b{re.escape(a)})" for a in _ABBREVIATIONS)
    + r"[.!?](?=\s|$)|[;\n]"
)
CLAUSE_END_RE: re.Pattern[str] = re.compile(_CLAUSE_END, re.I)
# words in quotes are a mention, not a claim; an apostrophe inside a word, as
# in doesn't or D-1's, opens no quote (DB-143). A quote runs to its closing
# mark on the line, across a clause end too ("'Done. This replaces D-3'"), so
# "Rock 'n roll. This replaces D-3; the bands' view" hides the claim: the
# accepted miss of DB-144 (D-244, the safe direction)
QUOTED_RE: re.Pattern[str] = re.compile(
    r"\"[^\"\n]*\"|`[^`\n]*`|(?<!\w)'[^\n]*?'(?!\w)"
)


def says_denied(text: str, start: int, end: int) -> bool:
    """The replaces-wording found at text[start:end] is denied: "does not
    replace D-1", "does not in any way replace D-1", "never supersedes D-4",
    "no longer replaces D-2", "without replacing D-1", "doesn't override D-5",
    "instead of replacing D-1", "should this replace D-1", "if this replaces
    D-1". One of DENIALS or a word ending in n't stands anywhere in the clause
    before the verb (before the wording, when it holds no such verb), or the
    clause ends with "?". A parenthesis still open at the verb starts its own
    clause: "never push (replaces D-1)" is a claim. Unclear wording counts as
    denied (D-244: showing an older rule once too often beats hiding it), so
    "not only replaces D-1 but also D-2" is denied too. "May" next to a date
    is the month, no denial: before a number ("May 2027"), after a day number
    standing alone ("5 May", not "D-5 May" or "v0.3 May": DB-156) or after
    one of _MONTH_BEFORE ("from May on", "mid-May"); Title Case "Panels May
    Replace D-3" stays denied (DB-146, DB-154). One rule for the add-time note
    and for what the index shows as replaced (says_replaces)."""
    verb: re.Match[str] | None = SAYS_VERB_RE.search(text, start, end)
    head: str = CLAUSE_END_RE.split(text[: verb.start() if verb else start])[-1]
    if head.rfind("(") > head.rfind(")"):
        head = head[head.rfind("(") + 1:]
    toks: list[re.Match[str]] = list(re.finditer(r"[A-Za-z0-9']+", head))
    words: list[str] = [t.group() for t in toks]

    def month(i: int) -> bool:
        """words[i] is "May" next to a date."""
        return words[i] == "May" and (
            (i + 1 < len(words) and words[i + 1][0].isdigit())
            or (i > 0 and words[i - 1].lower() in _MONTH_BEFORE)
            or re.search(r"(?<![\w.-])\d{1,2}\s+$", head[: toks[i].start()])
            is not None
        )

    tail: re.Match[str] | None = CLAUSE_END_RE.search(text, end)
    return (tail is not None and tail.group() == "?") or any(
        (w.lower() in DENIALS and not month(i)) or w.lower().endswith("n't")
        for i, w in enumerate(words)
    )


def says_replaces(text: str) -> list[str]:
    """The decision ids `text` says it replaces, in order (SAYS_REPLACES_RE),
    minus denied, asked or conditional wording (says_denied), a passive
    "replaced ... by D-n" and wording in quotes. The one reading of the
    add-time note and of the index (DB-142)."""
    plain: str = QUOTED_RE.sub(lambda m: " " * len(m.group()), text)
    return [
        x
        for m in SAYS_REPLACES_RE.finditer(plain)
        if not says_denied(plain, m.start(), m.end())
        and not SAYS_PASSIVE_RE.match(plain, m.start(), m.end())
        for x in re.findall(_SAYS_ID, " ".join(g for g in m.groups() if g))
    ]


def _note_replaces(state: dict[str, Entry], e: Entry) -> None:
    """T-222 stretch (CORE-L 2, QW-1): decision `e` whose title, note or desc
    says it supersedes, replaces or overrides a decision still in force gets one
    stderr `note:` line naming rk supersede. Information only, never refused."""
    if e.type != "decision":
        return
    named: list[str] = sorted(
        {x for text in (e.title, e.note, e.desc) for x in says_replaces(text)},
        key=_num,
    )
    live: list[str] = [
        i for i in named
        if i != e.id and (x := state.get(i)) is not None
        and x.type == "decision" and x.status == "done"
    ]
    if live:
        print(
            f"note: {e.id} says it replaces {', '.join(live)}, still in force: rk "
            'supersede D-<n> "<title>" --owner NAME --desc TEXT --then WHAT '
            "--because TEXT replaces one and marks it superseded",
            file=sys.stderr,
        )


def _cmd_add(a: argparse.Namespace) -> int:
    add_entry(a)
    return 0


def _check_stages_allowed(repo: Path) -> None:
    """D-606: light mode has no stages; a mode rk does not know refuses nothing."""
    if core_values(repo)["mode"] == "light":
        raise LedgerError(
            "this repo is in light mode, which has no stages; rk upgrade switches it "
            "to full mode (ask the user first)"
        )


def add_entry(a: argparse.Namespace) -> str:
    """rk add: log the entry, print its receipt; the new id (rk inbox take)."""
    repo: Path = _repo(a)
    who: str = _name(a.who, "--who")
    if a.type == "stage" and not a.imported:  # imported history: as it was
        _check_stages_allowed(repo)
    if not a.imported:  # imported history may name files that are gone
        a.ref = _check_refs(repo, a.ref)
    step: Callable[[dict[str, Entry]], tuple[str, dict[str, object]]] = _add_step(
        a, known_types(repo), own_event(repo)
    )
    if a.commit and a.type != "event":
        raise LedgerError(
            "--commit: only on add event (work that needs no task); on another entry "
            "rk close, staged, land or set --commit records it"
        )
    made: list[str] = []
    said: list[str] = []

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        eid, f = step(state)
        made.append(eid)
        files, commits = _trace_commits(repo, a.commit)
        if commits:
            f.update(files=files, commits=commits)
            if LOAD:
                f.update(LOAD[0]("rk_trail", "trail.py").changes(repo, commits))
        tasks: list[dict[str, object]] = _then_fields(state, who, a, eid, f)
        ev: dict[str, object] = make_event(who, "add", eid, f)
        if f["type"] == "stage" and not a.imported:
            ev["rules"] = rule_stamps(repo)
        if f["type"] == "stage" and f["status"] == "open" and not a.imported:
            return [ev, *_claim_event(who, state, eid, said)]  # R3
        return [ev, *tasks]

    state: dict[str, Entry] = append(repo, build)
    e: Entry = state[made[0]]
    print(f"logged {e.id}: {e.title}{_add_tail(e, state)}")
    if first := title_lead(e.title):  # T-563
        print(
            f"hint: the title starts with {first}; begin with words and give the "
            "other entry with --link",
            file=sys.stderr,
        )
    _say_then(state, e, a)
    if not a.imported and e.type != "stage" and len(a.title.strip()) > TITLE_MAX:
        print(TITLE_CUT)  # D-549
    if not a.imported:
        _note_replaces(state, e)
    if e.type == "stage" and not a.imported:  # after the write: a refused add
        folder: Path = repo / _stage_dir(e)  # makes no folder
        # D-119: `add stage --open` uses an NN folder that is there; say so
        there: str = " (uses the existing folder)" if a.open and folder.is_dir() else ""
        try:
            for sub in STAGE_DIRS:
                (folder / sub).mkdir(parents=True, exist_ok=True)
        except OSError as err:
            raise LedgerError(
                f"{e.id} is logged, but the folder {folder} could not be made: "
                f"{err.strerror}; make it by hand"
            ) from None
        dirs: str = " ".join(f"{s}/" for s in STAGE_DIRS)
        print(f"folder {_stage_dir(e)} ({dirs}){there}")
    _say(said)
    return e.id


IMPORT_STR_KEYS: tuple[str, ...] = (
    "type", "title", "source", "owner", "stage", "note", "status", "legacy_id", "label",
    "date", "key",
)
IMPORT_LIST_KEYS: tuple[str, ...] = ("link", "ref")
IMPORT_DESCRIPTION: str = """\
Import history as imported entries, all or nothing: every row of every FILE is
checked first; one bad row and nothing is written. Errors print as
FILE:LINE: message. Each FILE is JSON Lines: one JSON object per line, blank
lines skipped. Several FILEs are one batch, read in the order given: a stage
row in an earlier file can be named by "stage" in a later one (--dry-run too).
"stage" takes a stage id, title or code, never @KEY; the stage row must come
before the row that names it in the batch (earlier in the same file, or in a
file given earlier), a stage row further down fails with "no stage".
"""
IMPORT_EPILOG: str = """\
row keys (required: type, title, source; every value a string, link and ref a
list of strings):
  type       entry type: task, decision, stage, ... or a type declared in
             pm/kinds/
  title      one line, at most 160 characters
  source     where the row came from, e.g. "pm/living/TASKS.md:44"
  status     open (default; a decision: done), running, done, dropped,
             superseded or shelved (known, not planned now)
  owner      name, required (who did or decided it; no default)
  stage      a stage id, the exact title of one stage, its code (03b) or
             its label; default: no stage. A done (closed) stage refuses
             only a task or stage row that is open or running (such a row
             fails the whole batch); every other row may name it
             (backfill)
  note       free text; required for a done or dropped row, a decision
             without a status included (it is done): why it ended. The
             same two rules hold for rk add --imported
  legacy_id  the row's id in the old system; it is the entry's label
  label      same as legacy_id (give one of them): letters, digits, _ . - /,
             at most 40 characters; not checked for uniqueness
  date       YYYY-MM-DD, the original date (becomes the entry's created)
  link       entry ids or labels; "@KEY" names the row with that key in this
             batch (it may come later in the batch)
  ref        paths
  key        name for "@KEY" links: letters, digits, _ . - only; unique in
             the batch; not stored in the entry

A row already imported (same source and legacy_id, or same source and title
when it has no legacy_id), in the ledger or earlier in the batch, is refused.
Example FILE, one row per line (the task links the fetch by its key):
  {"type": "stage", "title": "01-pilot", "source": "A.md:3", "status": "done", "owner": "ann", "note": "ok"}
  {"type": "task", "title": "port", "source": "A.md:5", "owner": "ann", "link": ["@s20"]}
  {"type": "fetch", "title": "smith2020", "source": "A.md:9", "owner": "ann", "key": "s20"}
"""  # noqa: E501 (example rows stay one per line)


def _import_row(obj: object, who: str) -> argparse.Namespace:
    """A JSONL row as the namespace `add --imported` would have parsed."""
    if not isinstance(obj, dict):
        raise LedgerError("not a JSON object")
    unknown: list[str] = [k for k in obj if k not in IMPORT_STR_KEYS + IMPORT_LIST_KEYS]
    if unknown:
        raise LedgerError(f"unknown key {', '.join(map(repr, unknown))}")
    for key in ("type", "title", "source"):
        if key not in obj:
            raise LedgerError(f"missing key {key!r}")
    for key in IMPORT_STR_KEYS:
        if key in obj and not isinstance(obj[key], str):
            raise LedgerError(f"{key} must be a string")
    for key in IMPORT_LIST_KEYS:
        val: object = obj.get(key, [])
        if not isinstance(val, list) or not all(isinstance(v, str) for v in val):
            raise LedgerError(f"{key} must be a list of strings")
    if obj.get("status", "open") not in STATUSES:
        raise LedgerError(f"status '{obj['status']}': one of {', '.join(STATUSES)}")
    if "key" in obj:
        _name(obj["key"], "key")
    row: dict[str, object] = dict(obj)
    if "label" in row:
        if "legacy_id" in row:
            raise LedgerError("give label or legacy_id, not both")
        row["legacy_id"] = _label(str(row.pop("label")), "label")
    fields: dict[str, object] = {
        "who": who, "imported": True, "owner": None, "stage": None, "note": "",
        "link": [], "ref": [], "status": None, "legacy_id": None, "label": None,
        "date": None, "key": None, "open": False, "follows": None, "before": None,
        "after": None, "pin": False, "milestone": None,  # add's flags, no row keys
        "then": [], "then_task": [], "because": None, "rejected": None,  # same
        "why": None, "why_by": None, "from_": [], "next": None,  # same
        "checked": None,  # same
    }
    return argparse.Namespace(**{**fields, **row})


def _import_key(source: object, legacy: object, title: object) -> tuple[str, str, str]:
    """What the re-run guard compares: source plus legacy id, else title."""
    return str(source), "id" if legacy else "title", str(legacy or title)


def _import_summary(made: list[tuple[str, str, str]], dry: bool) -> list[str]:
    """One line per type (status counts, id range), then the total."""
    out: list[str] = []
    for typ in dict.fromkeys(t for t, _, _ in made):
        rows: list[tuple[str, str, str]] = [m for m in made if m[0] == typ]
        counts: str = ", ".join(
            f"{s} {sum(1 for r in rows if r[1] == s)}"
            for s in STATUSES
            if any(r[1] == s for r in rows)
        )
        out.append(f"{typ}: {len(rows)} ({counts}) {rows[0][2]}..{rows[-1][2]}")
    verb: str = "would be imported (dry run, nothing written)" if dry else "imported"
    return [*out, f"total {len(made)} {verb}"]


def _cmd_import(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    who: str = _name(a.who, "--who")
    types: dict[str, str] = known_types(repo)
    own: str = own_event(repo)
    rows: list[tuple[str, bytes]] = []  # (FILE:LINE, line) over the whole batch
    errs: list[tuple[int, str]] = []  # (index into rows, message): sorted on print
    for file in a.files:
        try:
            raw: bytes = Path(file).read_bytes()
        except OSError as e:
            raise LedgerError(f"{file}: {e.strerror}") from None
        lines: list[tuple[str, bytes]] = [
            (f"{file}:{n}", b) for n, b in enumerate(raw.split(b"\n"), 1) if b.strip()
        ]
        if not lines:
            errs.append((len(rows), f"{file}: no rows"))
        rows.extend(lines)
    made: list[tuple[str, str, str]] = []
    titles: list[str] = []  # DB-97: `<ID> <status> <title>` per entry, for --dry-run

    def plan(state: dict[str, Entry]) -> list[dict[str, object]]:
        events: list[dict[str, object]] = []
        seen: dict[tuple[str, str, str], str] = {
            _import_key(e.extra.get("source"), e.extra.get("legacy_id"), e.title): e.id
            for e in state.values()
            if e.extra.get("imported")
        }
        keys: dict[str, str] = {}  # row key -> FILE:LINE of its row
        ids: dict[str, str] = {}  # row key -> id given to its row
        linked: list[tuple[int, dict[str, object], list[str]]] = []
        for i, (where, bline) in enumerate(rows):
            try:
                try:
                    obj: object = json.loads(bline.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    raise LedgerError("not a JSON line") from None
                ns: argparse.Namespace = _import_row(obj, who)
                rkey: str | None = ns.key
                if rkey is not None:
                    if rkey in keys:
                        raise LedgerError(
                            f"duplicate key '{rkey}' (first at {keys[rkey]})"
                        )
                    keys[rkey] = where
                eid, f = _add_step(ns, types, own, key_links=True)(state)
                key: tuple[str, str, str] = _import_key(
                    f["source"], f.get("legacy_id"), f["title"]
                )
                if key in seen:
                    raise LedgerError(f"already imported as {seen[key]}")
                seen[key] = eid
                if rkey is not None:
                    ids[rkey] = eid
                ev: dict[str, object] = make_event(who, "add", eid, f)
                _refuse_half(ev)  # here too: the message then names the row
                fold([(i + 1, ev)], state)
                events.append(ev)
                made.append((str(f["type"]), str(f["status"]), eid))
                titles.append(f"{eid} {f['status']} {f['title']}")
                linked.append((i, f, ns.link))
            except LedgerError as e:
                errs.append((i, f"{where}: {e}"))
        for i, f, links in linked:  # "@KEY" -> id, now that every row has one
            out: list[str] = []
            for link in links:
                if link.startswith("@") and link[1:] not in keys:
                    errs.append((i, f"{rows[i][0]}: link {link}: no row with that key"))
                # a key whose row failed stays unresolved: the batch is refused
                out.append(ids.get(link[1:], link) if link.startswith("@") else link)
            f["links"] = list(dict.fromkeys(out))
        if errs:
            raise LedgerError("import refused")
        return events

    try:
        if a.dry_run:
            plan(load(repo))
        else:
            append(repo, plan)
    except LedgerError:
        if not errs:
            raise
        print("\n".join(m for _, m in sorted(errs, key=lambda x: x[0])))
        return 1
    if a.dry_run:
        print("\n".join(titles))
    print("\n".join(_import_summary(made, a.dry_run)))
    return 0


def _in_stage(e: Entry) -> str:
    """Receipt tail: the stage an entry went into; none for a stage itself."""
    return "" if e.type == "stage" else f" ({_stage_word(e)})"


def _stage_word(e: Entry) -> str:
    return f"stage {e.stage}" if e.stage else "no stage"


def _add_tail(e: Entry, state: dict[str, Entry]) -> str:
    """Receipt tail of an add. A closed entry linked to a closed stage gets no
    stage (the default is the open stage); say why. No `set --stage` hint: for
    an entry that is done a late fact belongs to the stage now open, and the
    closed stage's LEDGER.md is frozen. An open entry gets the plain tail (its
    stage is the default one, or none; it may be set into a closed stage)."""
    if e.type == "stage" and e.status == "planned":
        return " (planned)"
    if e.type == "event":  # D-641: named, so that the user can object at once
        return f" (event, {_stage_word(e)})"
    if e.stage or e.type == "stage" or e.status in OPEN_STATUSES:
        return _in_stage(e)
    for x in (state.get(i) for i in e.links):
        if x is not None and x.type == "stage" and x.status == "done":
            return f" (no stage: {x.id} is closed)"
    return _in_stage(e)


def _entry(state: dict[str, Entry], ref: str) -> Entry:
    return state[resolve(state, ref)]


NOTE_FOR: dict[str, str] = {  # T-422: the needs-note error says what it is for
    "staged": "where the work sits (branch, commits, report)",
    "land": "where the work landed (the merge or fast-forward)",
    "stage-unclaim": "why the stage is freed",
}


def _need_note(a: argparse.Namespace) -> str:
    note: str = (a.note or "").strip()
    if not note:
        what: str = NOTE_FOR.get(a.cmd, "why it has this status now")
        raise LedgerError(
            f"{a.cmd} needs --note TEXT: {what}; it is added as a new line of the "
            "note and stored as the entry's reason"
        )
    return note


def _cut(note: str) -> str:
    return note.splitlines()[0][:60]


def _desc_of(a: argparse.Namespace) -> str:
    """The stripped --desc of a command ('' when not given); a placeholder is
    refused (`no_placeholder`), except on an import."""
    desc: str = (getattr(a, "desc", None) or "").strip()
    return desc if getattr(a, "imported", False) else no_placeholder(desc)


def no_placeholder(text: str, flag: str = "--desc") -> str:
    """`text`, unless all of it is an example's `<...>` placeholder (blind9 2):
    an agent that copied `--desc "<for a human>"` as is."""
    if PLACEHOLDER_RE.fullmatch(text.strip()):
        want: str = (
            "full sentences for a human reader" if flag == "--desc" else "your own text"
        )
        raise LedgerError(
            f"{flag} {text.strip()!r} is a placeholder from an example: replace "
            f"it with {want}"
        )
    return text


def _need_desc(cmd: str, e: Entry, desc: str) -> None:
    """DB-89: an ending command needs a desc, given now or earlier on `e`."""
    if not desc and not e.desc:
        if cmd in ("drop", "shelve"):
            raise LedgerError(
                f"{cmd} {e.id} needs --desc: one or two sentences for a human "
                f"reader, why it is {'dropped' if cmd == 'drop' else 'shelved'}; "
                "--note stays the agent trace"
            )
        raise LedgerError(
            f"{cmd} {e.id} needs --desc: full sentences for a human reader (what "
            "was done, why, which files in words); --note stays the agent trace"
        )


def _refuse(msgs: list[str]) -> LedgerError:
    """One error for several refusals: main prints each as its own `error:` line."""
    return LedgerError("\nerror: ".join(dict.fromkeys(msgs)))


def _all_or_none(
    items: list[str], one: Callable[[str], _T], prior: list[str] | None = None
) -> list[_T]:
    """DB-92: `one` of every item, all checked before anything is written; each
    refusal is one error line, led by its item when there are several and the
    text does not name it (as a whole id: T-1 is not named by T-10), and any
    refuses the whole call. `prior`: refusals found earlier (DB-104), listed
    first."""
    out: list[_T] = []
    errs: list[str] = list(prior or [])
    many: bool = len(items) > 1 or bool(errs)
    for x in items:
        try:
            out.append(one(x))
        except LedgerError as err:
            msg: str = str(err)
            if msg in errs:  # a call-level refusal already listed (DB-104)
                continue
            named: bool = bool(
                re.search(rf"(?<![\w.-]){re.escape(x)}(?![\w-]|\.\w)", msg)
            )
            errs.append(msg if not many or named else f"{x}: {msg}")
    if errs:
        raise _refuse(errs)
    return out


def _ids(
    state: dict[str, Entry], refs: list[str]
) -> tuple[list[str], list[str]]:
    """The ids `refs` name, duplicates collapsed (an id and its label too), and
    one refusal line per ref that names none (DB-104: the caller checks the
    known ids too, then raises both sets together)."""
    uniq: list[str] = list(dict.fromkeys(refs))
    found: list[str] = []
    bad: list[str] = []
    for r in uniq:
        try:
            found.append(resolve(state, r))
        except LedgerError as err:
            bad.append(str(err) if len(uniq) == 1 or r in str(err) else f"{r}: {err}")
    return list(dict.fromkeys(found)), bad


ONCE: str = "give one ID, and run the command once per ID"  # DB-285: the way out
ONE_ID: dict[str, str] = {
    "--desc": f"--desc describes one entry: {ONCE}",
    "--commit": f"--commit names the work of one entry: {ONCE}",
}


def _one_id(count: int, given: list[str]) -> None:
    """DB-92 Q2: with several ids (`count`: the refs named, known or not), an
    option that sets one entry's own value is refused, one error line per
    option."""
    if count > 1 and given:
        raise _refuse(
            [ONE_ID.get(g, f"{g} sets one entry: {ONCE}") for g in given]
        )


def _refusal(check: Callable[[], object]) -> list[str]:
    """The refusal `check` raises, as lines for `_all_or_none` (DB-104: a
    call-level refusal is listed with the unknown ids and the per-entry ones,
    not raised ahead of them); no lines when it passes."""
    try:
        check()
    except LedgerError as err:
        return [str(err)]
    return []


def _union(old: list[str], new: list[str]) -> list[str]:
    return list(dict.fromkeys([*old, *new]))


def _cmd_start(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    who: str = _name(a.who, "--who")
    owner: str | None = _name(a.owner, "--owner") if a.owner else None
    if a.branch is not None and not GITNAME_RE.match(a.branch):
        raise LedgerError(f"--branch {a.branch}: not a branch name")
    if a.desc is not None and not a.desc.strip():
        raise LedgerError("--desc needs text: full sentences for a human reader")
    desc: str = _desc_of(a)  # T-422: start takes --desc; it replaces the desc
    out: list[str] = []

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        out.clear()
        ids, bad = _ids(state, a.ids)
        given: list[str] = [
            g for g, v in (("--branch", a.branch), ("--desc", desc)) if v
        ]
        bad += _refusal(lambda: _one_id(len(ids) + len(bad), given))
        evs: list[dict[str, object] | None] = _all_or_none(
            ids, lambda i: one(state, state[i]), bad
        )
        return [ev for ev in evs if ev is not None]

    def one(state: dict[str, Entry], e: Entry) -> dict[str, object] | None:
        if e.type == "stage":
            raise LedgerError(
                f"{e.id} is a stage: stages are not started; it stays open "
                "until stage-close"
            )
        if e.status == "running":
            out.append(f"{e.id} already running")
            more: dict[str, object] = {}
            if a.branch is not None and a.branch != e.branch:
                more["branch"] = a.branch
                out[-1] += f"; branch {a.branch} recorded"
            if desc and desc != e.desc:
                more["desc"] = desc
                out[-1] += "; desc recorded"
            if owner is not None and owner != e.owner:
                out[-1] += (
                    f"; owner stays {e.owner} (rk set {e.id} --owner {owner} "
                    "changes it)"
                )
            return make_event(who, "set", e.id, more) if more else None
        if e.status not in ("open", "staged"):  # staged: more work, a fix round
            raise LedgerError(f"{e.id} is {e.status}: use reopen first")
        _check_stage_startable(state, e)  # first: its text names stage-open
        _check_stage_open(
            state, e.stage, e.type, "running",
            f"re-stage it first: set {e.id} --stage S-<x>",
        )
        f: dict[str, object] = {"status": "running"}
        if owner is not None:
            f["owner"] = owner
        if a.branch is not None:
            f["branch"] = a.branch
        if desc:
            f["desc"] = desc
        out.append(f"started {e.id}: {e.title}")
        return make_event(who, "set", e.id, f)

    append(repo, build)
    print("\n".join(out))
    if any(x.startswith("started ") for x in out):  # stderr: the receipts stay pinned
        print(
            "note: running ends with rk staged, then rk land (work on a branch), "
            "or rk close (landed, or no branch); staged and close need --desc",
            file=sys.stderr,
        )
    return 0


def _close_drop_reopen(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    who: str = _name(a.who, "--who")
    note: str = _need_note(a)
    a.ref = _check_refs(repo, a.ref)
    cmd: str = a.cmd
    desc: str = _desc_of(a)
    checked: str = _checked_of(a)
    new: str = {
        "close": "done", "drop": "dropped", "shelve": "shelved", "reopen": "open"
    }[cmd]
    ids: list[str] = []
    keeps: list[str] = []  # entries that keep their own desc (several ids)
    said: list[str] = []  # the claim of a reopened stage

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        nonlocal desc
        ids[:], bad = _ids(state, a.ids)
        n: int = len(ids) + len(bad)
        given: list[str] = [
            g for g, v in (("--desc", desc), ("--commit", getattr(a, "commit", [])))
            if v and cmd == "close"
        ]  # fmt: skip
        bad += _refusal(lambda: _one_id(n, given))
        if n > 1 and given:  # the entries are checked without what was refused
            desc = "-" if desc else ""  # (a stand-in: no "needs --desc" per entry)
            a.commit = []
        if n > 1 and cmd != "reopen":  # a bad --link: one line, not per id
            bad += _refusal(lambda: _links(state, a.link))
        reopened: list[Entry] = []  # stages this call reopens
        evs: list[dict[str, object]] = _all_or_none(
            ids, lambda i: one(state, state[i], reopened), bad
        )
        if reopened:  # R2: the session claims it (several: the last one named)
            evs += _claim_event(who, state, reopened[-1].id, said)
        return evs

    def one(
        state: dict[str, Entry], e: Entry, reopened: list[Entry]
    ) -> dict[str, object]:
        if e.type == "stage" and cmd != "reopen" and e.status == "planned":
            raise LedgerError(
                f"{e.id} is a planned stage: use rk set {e.id} --status "
                "shelved|dropped --note ..."
            )
        if e.type == "stage" and cmd != "reopen" and e.status == "shelved":
            back: str = "" if _imported(e) else " (or --status planned)"
            raise LedgerError(
                f"{e.id} is a shelved stage: use rk set {e.id} --status dropped "
                f"--note ...{back}"
            )
        if e.type == "stage" and cmd != "reopen":
            raise LedgerError(f"{e.id} is a stage: use stage-close")
        if e.type == "decision" and cmd != "drop":  # shelve: Q1, every type but this
            raise LedgerError(
                f"{e.id} is a decision; decisions are in force when logged: "
                "supersede or drop"
            )
        event: bool = e.type == "event" and not own_event(repo)
        if event and cmd != "drop":
            raise LedgerError(
                f"{e.id} is an event: it has happened, there is nothing to {cmd}; "
                f"rk drop {e.id} takes back one that was logged by mistake"
            )
        allowed: tuple[str, ...] = {
            "close": OPEN_STATUSES,
            "drop": OPEN_STATUSES + ("shelved",)
            + (("done",) if e.type == "decision" or event else ()),
            "shelve": OPEN_STATUSES,
            "reopen": (
                ("done",) if e.type == "stage"
                else ("done", "dropped", "shelved", "staged", "running")  # DB-127
            ),
        }[cmd]
        if e.status not in allowed:
            how: str = ""
            if cmd == "reopen" and e.type == "stage" and not _imported(e):
                how = {
                    "planned": f": rk stage-open {e.id}",
                    "shelved": f": rk set {e.id} --status planned, then rk "
                    f"stage-open {e.id}",
                }.get(e.status, "")
            raise LedgerError(f"cannot {cmd} {e.id}: it is {e.status}{how}")
        stage_e: Entry | None = state.get(e.stage) if e.stage else None
        if cmd == "reopen" and not (  # DB-103 m4: its closed stage reopens here too
            stage_e is not None and stage_e.id in ids and stage_e.status == "done"
        ):
            both: str = (  # D-207: a closed stage reopens in the same call
                f", or reopen its stage with it: rk reopen {e.stage} {e.id}"
                if stage_e is not None and stage_e.type == "stage"
                and stage_e.status == "done" else ""
            )
            _check_stage_open(
                state, e.stage, e.type, "open",
                f"re-stage it first: set {e.id} --stage S-<x>{both}",
            )
        if cmd == "reopen" and e.type == "stage":
            if e.title in (".", "..") or not NAME_RE.match(e.title):
                raise LedgerError(
                    f"cannot reopen {e.id}: its title '{e.title}' is no folder "
                    "name, so it can have no stage record (an imported stage); add "
                    "a new stage"
                )
            folder: Path | None = _record_folder(repo, e)
            if folder is None or not folder.is_dir():
                raise LedgerError(
                    f"cannot reopen {e.id}: no folder {_stage_dir(e)} (an "
                    "imported or folderless stage); restore it or add a new stage"
                )
            reopened.append(e)
        if cmd != "reopen" and not event:
            _need_desc(cmd, e, desc)
        f: dict[str, object] = {
            "status": new,
            "note": _note_plus(e.note, note),
            "reason": note,  # why it has this status now; the next one replaces it
        }
        if desc and len(ids) > 1 and e.desc:  # Q3: a shared desc fills, keeps
            if desc != e.desc:
                keeps.append(e.id)
        elif desc:
            f["desc"] = desc
        if cmd == "close":
            # also empty (`proof`); a staged entry keeps what staged stored
            f["checked"] = checked or (proof(e) if e.status == "staged" else "")
            f.update(trace_fields(repo, state, e, a))  # --commit: its files
        if a.ref:
            f["refs"] = _union(e.refs, a.ref)
        links: list[str] = _links(state, [] if cmd == "reopen" else a.link)
        if links:
            f["links"] = _union(e.links, links)
        if e.type == "stage":  # T-508: a reopened one needs a new check to close
            f.update({k: "" for k in ("result_check", "check_by", "unchecked")
                      if e.extra.get(k)})
        return make_event(who, "set", e.id, f)

    state: dict[str, Entry] = append(repo, build)
    verb: str = {
        "close": "closed", "drop": "dropped", "shelve": "shelved", "reopen": "reopened"
    }[cmd]
    for i in ids:
        print(f"{verb} {i}: {_cut(note)}{_in_stage(state[i])}{_unproved(state[i])}")
    _say(said)
    for i in keeps:
        print(f"note: {i} keeps its desc; rk set {i} --desc replaces it",
              file=sys.stderr)
    for i in ids if cmd == "close" else []:
        if not a.commit:  # close reads no branch: say so when one has work
            _warn_unmerged(repo, state, state[i])
        _warn_uncommitted(repo, state[i])
    return 0


def _bare_land(state: dict[str, Entry], sid: str) -> list[str]:
    """The staged entries a `land` without ids lands (D-240): those of stage
    `sid` (--stage), else of the stage the calling session claims, else of the
    single open stage. Without such a stage it refuses and lists every staged
    id per stage, unless nothing is staged (landed 0)."""
    staged: list[Entry] = sorted(
        (e for e in state.values() if e.status == "staged"), key=lambda x: x.lines[0]
    )
    scope: str = sid or _default_stage(state, "task", False)
    if scope or not staged:
        return [e.id for e in staged if e.stage == scope]
    sess: str = session_id()
    who: str = (
        "this session claims no stage" if sess
        else f"no session id ({SID_NAMES} unset)"
    )
    k: int = sum(1 for e in state.values() if e.type == "stage" and e.status == "open")
    opens: str = "no stage is open" if not k else f"{k} stages are open"
    by: dict[str, list[str]] = {}
    for e in staged:
        by.setdefault(e.stage, []).append(e.id)
    parts: str = "; ".join(
        f"{s or 'no stage'}: {', '.join(ids)}" for s, ids in by.items()
    )
    raise LedgerError(
        "a bare land lands the staged entries of this session's stage only: "
        f"{who} and {opens}; staged: {parts}; name them (rk land ID... --note T) "
        "or pass --stage S-<n>"
    )


def _cmd_staged_land(a: argparse.Namespace) -> int:
    """`staged ID...`: open or running -> staged (D-49/D-50, work done, not
    landed). `land [ID...] [--stage S]`: staged -> done, all staged entries or
    the named ones, within one stage with --stage (D-51). One locked write, one
    receipt line per entry; any refusal refuses the whole call."""
    repo: Path = _repo(a)
    who: str = _name(a.who, "--who")
    note: str = _need_note(a)
    a.ref = _check_refs(repo, a.ref)
    staging: bool = a.cmd == "staged"
    desc: str = _desc_of(a)
    checked: str = _checked_of(a)
    ids: list[str] = []

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        sid: str = resolve(state, a.stage, stage=True) if a.stage else ""
        named: list[str]
        named, bad = _ids(state, a.ids)  # DB-102: every bad id is listed
        if not staging and not named and not bad:
            named = _bare_land(state, sid)

        def check(i: str) -> str:
            e: Entry = state[i]
            if staging and e.type == "stage":
                raise LedgerError(f"{i} is a stage: a stage closes with stage-close")
            if staging and e.type == "decision":
                raise LedgerError(
                    f"{i} is a decision: decisions are in force when logged"
                )
            if staging and e.status not in ("open", "running"):
                raise LedgerError(f"cannot stage {i}: it is {e.status}")
            if not staging and e.status != "staged":
                raise LedgerError(f"cannot land {i}: it is {e.status}, not staged")
            if not staging and sid and e.stage != sid:
                raise LedgerError(
                    f"cannot land {i}: it is in {e.stage or 'no stage'}, not {sid}"
                )
            if staging:  # D-32: no work in a planned or shelved stage
                st: Entry | None = state.get(e.stage) if e.stage else None
                if st is not None and st.status in ("planned", "shelved"):
                    way: str = (
                        f"rk stage-open {st.id}" if st.status == "planned"
                        else f"re-stage it: rk set {i} --stage S-<x>" if _imported(st)
                        else f"rk set {st.id} --status planned, then rk stage-open "
                        f"{st.id}"
                    )
                    raise LedgerError(
                        f"cannot stage {i}: its stage {st.id} is {st.status} (work "
                        f"runs only in an open stage): {way}"
                    )
                _check_stage_open(
                    state, e.stage, e.type, "staged", "pick an open stage"
                )
            _need_desc(a.cmd, e, desc)
            return i

        _all_or_none(named, check, bad)
        if (a.branch or a.commit) and len(named) != 1:
            raise LedgerError(
                f"--branch and --commit name the work of one entry: {ONCE}"
            )
        if desc and len(named) > 1 and any(not state[i].desc for i in named):
            raise LedgerError(ONE_ID["--desc"])  # one text, not on several entries
        ids[:] = named
        for i in named:
            if desc and state[i].desc and desc != state[i].desc:
                print(f"note: {i} keeps its desc; rk set {i} --desc replaces it",
                      file=sys.stderr)
        return [
            make_event(who, "set", i, {
                "status": "staged" if staging else "done",
                "note": _note_plus(state[i].note, note),
                "reason": note,  # where the work sits / where it landed
                # also empty (`proof`); a landing keeps what staged stored
                "checked": checked or ("" if staging else proof(state[i])),
                # staged/land fill a missing desc; rk set --desc replaces one
                **({"desc": desc} if desc and not state[i].desc else {}),
                **trace_fields(repo, state, state[i], a),
                **({"refs": _union(state[i].refs, a.ref)} if a.ref else {}),
            })
            for i in named
        ]  # fmt: skip

    state: dict[str, Entry] = append(repo, build)
    verb: str = "staged" if staging else "landed"
    for i in ids:
        print(f"{verb} {i}: {_cut(note)}{_in_stage(state[i])}{_unproved(state[i])}")
    if not ids:
        print(f"{verb} 0")
    return 0


def _stage_status(
    state: dict[str, Entry], e: Entry, status: str
) -> dict[str, object]:
    """The fields of `set S-n --status`: planned -> shelved, shelved -> planned
    (at the queue end, the old reason cleared), planned or shelved -> dropped (no
    open entry left in the stage). Anything else is refused with the command that
    does it; the caller adds the note as `reason`."""
    if e.type != "stage":
        raise LedgerError(
            f"--status {status}: set gives a status to a stage only; for {e.id} "
            "use start, staged, land, close, drop, shelve or reopen"
        )
    if status == "open":
        raise LedgerError(f"--status open: only stage-open opens: rk stage-open {e.id}")
    if status == "done":
        raise LedgerError(
            f"--status done: a stage closes with its sign-off: use stage-close {e.id}"
        )
    if (e.status, status) not in (
        ("planned", "shelved"), ("shelved", "planned"),
        ("planned", "dropped"), ("shelved", "dropped"),
    ):
        raise LedgerError(
            f"cannot set {e.id} from {e.status} to {status}: set --status takes "
            "planned -> shelved, shelved -> planned, planned or shelved -> dropped"
        )
    if status == "planned" and _imported(e):  # Q5: a legacy path, no P- folder
        raise LedgerError(
            f"{e.id} is imported: it has no P- folder and is not planned again; "
            "drop it or plan a new stage"
        )
    if status == "dropped":
        busy: list[Entry] = sorted(
            (x for x in state.values() if x.stage == e.id and _is_open(x)),
            key=lambda x: x.lines[0],
        )
        if busy:
            raise LedgerError(
                f"cannot drop {e.id}: entries of it are not closed: "
                + ", ".join(x.id for x in busy)
                + "; close, drop or re-stage each (set ID --stage S-x) first"
            )
    f: dict[str, object] = {"status": status}
    if status == "planned":
        f["queue"] = _queue_end(state)
        f["reason"] = ""
    return f


def _check_retype(state: dict[str, Entry], e: Entry, to: str) -> None:
    """Refuse `set --type` on an entry that is neither a decision nor an event, on a
    decision that rk itself or a reader looks for (a spec, a release, the sign-off or
    the origin of a stage, one end of a replacement), and on one that still has work
    to do."""
    if e.type not in ("decision", "event"):
        raise LedgerError(
            f"{e.id} is {_a(e.type)}: --type makes a decision an event or an event "
            "a decision"
        )
    if e.type == to or to == "decision":
        return
    label: str = str(e.extra.get("legacy_id", ""))
    stages: list[Entry] = [x for x in state.values() if x.type == "stage"]
    signed: list[str] = [x.id for x in stages if _signed_off(x, e)]
    opened: list[str] = [  # T-508
        x.id for x in stages if e.id in str(x.extra.get("why_from", "")).split(", ")
    ]
    why: list[str] = [
        text for text, holds in (
            (f"it has the label {label}", label.endswith("/SPEC")),
            (f"it marks milestone {e.extra.get('milestone')}",
             e.extra.get("milestone")),
            (f"it signed off {', '.join(signed)}", signed),
            (f"{', '.join(opened)} was opened from it", opened),
            (f"it supersedes {e.extra.get('supersedes')}", e.extra.get("supersedes")),
            (f"it was superseded by {e.extra.get('superseded_by')}",
             e.extra.get("superseded_by")),
        ) if holds
    ]
    if why:
        raise LedgerError(f"{e.id} stays a decision: {'; '.join(why)}")
    if decision_state(state, e) == "to do":  # an event has no state: forgotten there
        now: dict[str, str] = {
            i: shown_status(state, state[i]) if i in state else "open"
            for i in then_ids(e)
        }
        left: list[str] = [
            f"{i} {s}" for i, s in now.items() if s in (*OPEN_STATUSES, "planned")
        ]
        raise LedgerError(
            f"{e.id} has work to do: {', '.join(left) or e.extra['then']}; settle it "
            f"first (rk set {e.id} --then ...) or keep it a decision"
        )


def _cmd_set(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    who: str = _name(a.who, "--who")
    title: str | None = None
    full: str = ""  # D-549: the uncut title, put at the top of the note
    if a.title is not None:
        title, full = _cut_title(a.title)
    owner: str | None = _name(a.owner, "--owner") if a.owner is not None else None
    label: str | None = _label(a.label, "--label") if a.label is not None else None
    milestone: str | None = _milestone(a.milestone)
    if not (
        title is not None
        or owner is not None
        or label is not None
        or a.stage is not None
        or a.note is not None
        or a.note_replace is not None
        or a.desc is not None
        or a.link
        or a.commit
        or a.commit_drop
        or a.ref
        or a.ref_drop
        or a.before is not None
        or a.after is not None
        or a.status is not None
        or a.pin is not None
        or milestone is not None
        or a.then
        or a.then_task
        or a.because is not None
        or a.rejected is not None
        or a.type is not None
        or a.correction is not None
    ):
        raise LedgerError(
            "nothing to set (give --title, --owner, --label, --stage, --status, "
            "--note, --note-replace, --desc, --link, --commit, --commit-drop, --ref, "
            "--ref-drop, --before, --after, --pin, --no-pin, --milestone, --type; on a "
            "decision --then, --then-task, --because or --rejected; on a stage "
            "--correction)"
        )
    if a.correction is not None:
        a.correction = _one_line(a.correction, "--correction")
    own: str = own_event(repo) if a.type is not None else ""
    if own:
        raise LedgerError(
            f"--type: {own}, a type of this project; rk's own events, which --type "
            "is for, do not exist here"
        )
    if a.desc is not None and not a.desc.strip():
        raise LedgerError("--desc needs text: full sentences for a human reader")
    if a.desc is not None:
        no_placeholder(a.desc)
    if a.status in ("shelved", "dropped") and a.note is None:  # Q4
        raise LedgerError(
            f"--status {a.status} needs --note: why (it is stored as the reason)"
        )
    a.ref = _check_refs(repo, a.ref)
    a.ref_drop = _rel_refs(repo, a.ref_drop, "--ref-drop", strict=False)
    if a.note is not None and not a.note.strip():
        raise LedgerError(
            "--note adds a line to the note and needs text; "
            "--note-replace '' clears the note"
        )
    keys: dict[str, list[str]] = {}
    ids: list[str] = []

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        nonlocal title, label
        ids[:], bad = _ids(state, a.ids)
        n: int = len(ids) + len(bad)
        given: list[str] = [  # DB-92 Q2: --note, --ref, --link, --owner, --stage shared
            g for g, v in (
                ("--label", a.label), ("--title", a.title),
                ("--note-replace", a.note_replace), ("--status", a.status),
                ("--before", a.before), ("--after", a.after), ("--desc", a.desc),
                ("--then", a.then or None), ("--then-task", a.then_task or None),
                ("--because", a.because), ("--rejected", a.rejected),
                ("--type decision", True if a.type == "decision" else None),
                ("--correction", a.correction),
            ) if v is not None
        ] + (["--ref-drop"] if a.ref_drop else []) + (  # fmt: skip
            ["--commit"] if a.commit else []
        ) + (["--commit-drop"] if a.commit_drop else [])
        bad += _refusal(lambda: _one_id(n, given))
        if n > 1 and given:  # the entries are checked without what was refused
            title = label = None
            a.note_replace = a.status = a.before = a.after = a.desc = None
            a.because = a.rejected = a.type = a.correction = None
            a.then, a.then_task = [], []
            a.ref_drop = []
            a.commit, a.commit_drop = [], []
        if n > 1:  # a bad shared value: one line, not one per id
            bad += _refusal(lambda: _links(state, a.link))
            if a.stage is not None:
                bad += _refusal(lambda: resolve(state, a.stage, stage=True))
        return [ev for evs in _all_or_none(ids, lambda i: one(state, state[i]), bad)
                for ev in evs]

    def one(state: dict[str, Entry], e: Entry) -> list[dict[str, object]]:
        f: dict[str, object] = {}
        typ: str = e.type
        if a.type is not None:
            _check_retype(state, e, a.type)
            if a.type != typ:
                f["type"] = typ = a.type
        if a.status is not None:
            f.update(_stage_status(state, e, a.status))
            if a.note is not None:
                f["reason"] = a.note  # why it has this status now
        if a.before is not None or a.after is not None:
            if e.type != "stage" or e.status != "planned":
                what: str = e.status if e.type == "stage" else _a(e.type)
                raise LedgerError(
                    f"{e.id} is {what}: --before/--after move a planned stage"
                )
            flag: str = "--before" if a.before is not None else "--after"
            ref: str = a.before if a.before is not None else a.after
            if resolve(state, ref, stage=True) == e.id:
                raise LedgerError(
                    f"{flag} {ref}: a stage cannot move relative to itself"
                )
            others: dict[str, Entry] = {k: v for k, v in state.items() if k != e.id}
            f["queue"] = _queue_slot(others, a.before, a.after)
        if title is not None:
            if e.type == "stage" and not _imported(e):
                raise LedgerError(
                    f"{e.id} is a stage: its title is its folder name "
                    f"({_stage_dir(e)}) and gives its code; rename it with rk "
                    f"stage-rename {e.id} <kind>-<topic>"
                )
            f["title"] = title
        if owner is not None:
            f["owner"] = owner
        if label is not None:
            old: object = e.extra.get("legacy_id")
            if _imported(e) and old not in (None, label):
                raise LedgerError(
                    f"{e.id} is imported with legacy id '{old}', its label and the "
                    "key that stops a second import of its row; it keeps it"
                )
            _check_label(state, label, e.id)
            f["legacy_id"] = label
        if a.stage is not None:
            sid: str = resolve(state, a.stage, stage=True)
            if sid == e.id:  # bughunt L2
                raise LedgerError(f"{e.id} cannot be in itself: --stage names {sid}")
            if sid != e.stage:  # the same stage again: no event
                _check_stage_open(state, sid, e.type, e.status, "pick an open stage")
                f["stage"] = sid
        if a.note is not None:
            f["note"] = _note_plus(e.note, a.note)
        elif a.note_replace is not None:
            f["note"] = a.note_replace
        if title is not None and (title != e.title or full):  # D-549, crit1 B1
            body: str = str(f.get("note", e.note))
            if a.note_replace is None:  # the old title's full text goes with it
                body = _drop_head(body, e.title)
            headed: str = _full_note(full, body) if full else body
            if headed != e.note:  # (the same long title again: unchanged)
                f["note"] = headed
        if a.desc is not None:
            f["desc"] = a.desc.strip()
        # T-222: written only when it changes the entry (unset pin = False)
        if a.pin is not None and e.extra.get("pin", False) is not a.pin:
            f["pin"] = a.pin
        if milestone is not None and e.extra.get("milestone") != milestone:
            f["milestone"] = milestone
        if a.correction is not None:  # T-508: beside why and result, only added to
            if e.type != "stage":
                raise LedgerError(
                    f"{e.id} is {_a(e.type)}: --correction stands beside the why and "
                    "the result of a stage"
                )
            f["corrections"] = _note_plus(
                str(e.extra.get("corrections", "")), a.correction
            )
        links: list[str] = _links(state, a.link)
        if links:
            f["links"] = _union(e.links, links)
        tasks: list[dict[str, object]] = []  # made by --then-task
        made: bool = f.get("type") == "decision"  # an event so far
        if _check_decision(a, typ, e.id) or made:  # D-636: replaces what is stored
            f.update(_why_fields(a, "set --type decision" if made else ""))
            tasks = _then_fields(state, who, a, e.id, f)
        if made and not (e.desc or f.get("desc")):
            raise LedgerError(NO_DESC)
        if made and owner is None:  # an event has the default owner, or its logger
            raise LedgerError(
                "set --type decision needs --owner: whose decision it is, the user's "
                f"or an agent's ({e.id} is an event of {e.owner} so far)"
            )
        rest: Entry = e
        if a.commit_drop:  # T-555: before --commit, so that old goes and new comes
            less: dict[str, object] = _drop_fields(repo, e, a.commit_drop)
            f.update(less)
            rest = replace(e, extra=dict(e.extra))
            _apply(rest, less, 0)
        if a.commit:  # T-422: the files of these commits, on any status
            if e.type == "stage":
                raise LedgerError(f"{e.id} is a stage: a stage records no files")
            f.update(trace_fields(repo, state, rest, a))
        if a.ref or a.ref_drop:
            # compared normalised: an old ref may be stored as typed (L1)
            mine: set[str] = {_norm_ref(r) for r in e.refs}
            unknown: list[str] = [r for r in a.ref_drop if r not in mine]
            if unknown:
                have: str = ", ".join(e.refs) or "none"
                raise LedgerError(
                    f"--ref-drop {', '.join(unknown)}: not a ref of {e.id} "
                    f"(refs: {have})"
                )
            kept: list[str] = [r for r in e.refs if _norm_ref(r) not in a.ref_drop]
            f["refs"] = _union(kept, a.ref)
        keys[e.id] = ["label" if k == "legacy_id" else k for k in f]
        return [make_event(who, "set", e.id, f), *tasks] if f else []

    state: dict[str, Entry] = append(repo, build)
    for i in ids:
        tail: str = _in_stage(state[i])
        if "type" in keys[i]:  # named, so that the user can object at once
            by: str = f" of {state[i].owner}" if state[i].type == "decision" else ""
            tail = f" ({state[i].type}{by}, {_stage_word(state[i])})"
        print(f"updated {i}: {', '.join(keys[i])}{tail}" if keys[i]
              else f"unchanged {i}{tail}")
        _say_then(state, state[i], a)
        if full and title is not None and "title" in keys[i]:
            print(TITLE_CUT)  # D-549
    folder: str = _stage_dir(state[ids[0]])  # --status: one id
    if a.status == "dropped" and "/P-" in folder and (repo / folder).is_dir():
        print(f"folder {folder} is left: move it to pm/waste")  # the waste step
    return 0


def _cmd_supersede(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    who: str = _name(a.who, "--who")
    title, full = _cut_title(a.title)  # D-549
    if a.owner is None:
        raise LedgerError(
            "supersede needs --owner (who decided: user, lead or a teammate name)"
        )
    owner: str = _name(a.owner, "--owner")
    if not _desc_of(a):  # DB-106, D-162
        raise LedgerError(NO_DESC)
    why_f: dict[str, object] = _why_fields(a, "supersede")  # D-636
    a.ref = _check_refs(repo, a.ref)
    made: list[str] = []

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        old: Entry = _entry(state, a.id)
        if old.type != "decision":
            raise LedgerError(f"{old.id} is {_a(old.type)}, not a decision")
        if old.status != "done":
            raise LedgerError(f"{old.id} is {old.status}, not in force")
        links: list[str] = _links(state, a.link)
        eid: str = next_id(state, BUILTIN_TYPES["decision"])
        f: dict[str, object] = {
            "type": "decision",
            "title": title,
            "status": "done",
            "owner": owner,
            "stage": _default_stage(state, "decision", False),
            "note": _full_note(full, a.note or "") if full else a.note or "",
            "desc": _desc_of(a),
            "links": _union([old.id], links),
            "refs": _union([], a.ref),
            "supersedes": old.id,
            **why_f,
        }
        if a.pin or old.extra.get("pin") is True:  # T-222: inherits the pin
            f["pin"] = True
        tasks: list[dict[str, object]] = _then_fields(state, who, a, eid, f)
        made.extend([eid, old.id])
        return [
            make_event(who, "add", eid, f),
            make_event(
                who, "set", old.id, {"status": "superseded", "superseded_by": eid}
            ),
            *tasks,
        ]

    state: dict[str, Entry] = append(repo, build)
    new: Entry = state[made[0]]
    print(f"logged {made[0]}: {title} (supersedes {made[1]}; {_stage_word(new)})")
    _say_then(state, new, a)
    if full:
        print(TITLE_CUT)  # D-549
    _note_replaces(state, new)
    return 0


def _moved_ref(repo: Path, r: str, old: str, new: str) -> str | None:
    """`r` with the leading path `old` (whole path components, compared after
    normpath, so ./pm/x matches pm/x) replaced by `new`; None if no match. `old`
    and `new`: normpath'd repo paths."""
    if not _is_path(r):
        return None
    n: str = posixpath.normpath(_rel_refs(repo, [r], strict=False)[0])
    if n != old and not n.startswith(old + "/"):
        return None
    return new + n[len(old):] + ("/" if r.endswith("/") else "")


def _refs_moved(
    repo: Path, state: dict[str, Entry], old: str, new: str
) -> tuple[dict[str, list[str]], int]:
    """The new refs of each entry with a ref under folder `old` (moved to `new`),
    by id, and how many ref strings change."""
    out: dict[str, list[str]] = {}
    k: int = 0
    for e in sorted(state.values(), key=lambda x: x.lines[0]):
        pairs: list[tuple[str, str | None]] = [
            (r, _moved_ref(repo, r, old, new)) for r in e.refs
        ]
        hits: int = sum(1 for _, m in pairs if m is not None)
        if hits:
            k += hits
            out[e.id] = list(dict.fromkeys(m or r for r, m in pairs))
    return out, k


def _append_renaming(
    repo: Path,
    build: Callable[[dict[str, Entry]], list[dict[str, object]]],
    moves: list[tuple[Path, Path]],
) -> dict[str, Entry]:
    """`append`; the folder renames `build` made (it lists them in `moves`, as
    its last step) are undone, under the lock, when anything fails before the
    ledger lines are written. A failure after that keeps them: the ledger and
    the folder are both new, and the error goes on."""

    def undo() -> None:
        for src, dst in reversed(moves):
            os.rename(dst, src)

    return append(repo, build, undo)


def _cmd_stage_open(a: argparse.Namespace) -> int:
    """Open planned stage S-n in one locked step: the next NN (a letter with
    --follows), its P- folder renamed to the NN folder, every ref under it
    rewritten; the rename is undone if anything fails before the ledger line is
    written, and kept if something fails after it."""
    repo: Path = _repo(a)
    who: str = _name(a.who, "--who")
    _check_stages_allowed(repo)
    moves: list[tuple[Path, Path]] = []
    said: list[str] = []

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        sid: str = resolve(state, a.id, stage=True)
        st: Entry = state[sid]
        if st.status != "planned":
            how: str = (
                f": rk set {sid} --status planned first"
                if st.status == "shelved" and not _imported(st) else ""
            )
            raise LedgerError(
                f"{sid} is {st.status}: only a planned stage opens{how}"
            )
        kept: object = st.extra.get("follows")  # given at plan time
        follows: str | None = (
            a.follows if a.follows is not None
            else kept if isinstance(kept, str) else None
        )
        title: str = _title(_open_title(state, st.title, follows))
        _check_names(state, "stage", title, a)
        old: str = _stage_dir(st)
        new: str = f"pm/stages/{title}/"
        refs, k = _folder_move_refs(repo, state, f"stage-open {sid}", old, new)
        ev: dict[str, object] = make_event(
            who, "set", sid,
            {"status": "open", "title": title, "refs": refs.pop(sid, st.refs),
             **_opening(state, a, f"stage-open {sid}", st.links)},
        )  # fmt: skip
        ev["rules"] = rule_stamps(repo)
        said[:] = [f"opened {sid}: {title}", f"folder {old} -> {new}"]
        said.append(f"refs: {k} rewritten")
        evs: list[dict[str, object]] = [ev] + [
            make_event(who, "set", i, {"refs": r}) for i, r in refs.items()
        ] + _claim_event(who, state, sid, said)
        _rename_folder(repo, f"stage-open {sid}", old, new, moves)
        return evs

    _append_renaming(repo, build, moves)
    _say(said)
    return 0


def _cmd_stage_claim(a: argparse.Namespace) -> int:
    """The calling session claims open stage S-n (R3): one claim line; it takes
    the stage over from another session and ends its own claim elsewhere."""
    repo: Path = _repo(a)
    who: str = _name(a.who, "--who")
    if not session_id():
        raise LedgerError(
            f"stage-claim {a.id}: "
            + _no_sid("; run it from the session that takes the stage")
        )
    said: list[str] = []

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        sid: str = resolve(state, a.id, stage=True)
        st: Entry = state[sid]
        if st.status != "open":
            how: str = f": rk stage-open {sid}" if st.status == "planned" else ""
            raise LedgerError(
                f"{sid} is {st.status}: only an open stage is claimed{how}"
            )
        if st.claim == session_id():
            said.append(f"{sid} is claimed by this session already")
            return []
        return _claim_event(who, state, sid, said)

    append(repo, build)
    _say(said)
    return 0


def _cmd_stage_unclaim(a: argparse.Namespace) -> int:
    """Any session frees open stage S-n (D-214..D-216): the set of reason and
    note, then a claim line with an empty session; the stage is plain open. A
    running task of the stage gets a warning line, never a refusal."""
    repo: Path = _repo(a)
    who: str = _name(a.who, "--who")
    note: str = _need_note(a)
    said: list[str] = []
    warn: list[str] = []

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        sid: str = resolve(state, a.id, stage=True)
        st: Entry = state[sid]
        if st.status != "open":
            raise LedgerError(
                f"{sid} is {st.status}: only an open stage is unclaimed"
            )
        if not st.claim:
            said[:] = [f"{sid} is not claimed"]
            return []
        said[:] = [
            f"unclaimed {sid} from session {sid_token(st.claim)}: {_cut(note)}"
        ]
        warn[:] = [
            f"warning: {x.id} running (owner {x.owner}): rk staged, shelve or close "
            f"{x.id}"
            for x in sorted(state.values(), key=lambda x: x.lines[0])
            if x.stage == sid and x.status == "running"
        ]
        return [
            make_event(
                who, "set", sid, {"note": _note_plus(st.note, note), "reason": note}
            ),
            make_event(who, "claim", sid, {"session": ""}),
        ]

    append(repo, build)
    _say(said)
    for line in warn:
        print(line, file=sys.stderr)
    return 0


# ---- stage sessions (DB-265, D-532..D-535) -------------------------------------


def session_records(repo: Path) -> list[dict[str, object]]:
    """The records of pm/sessions/records.jsonl (the hooks append one per session and
    teammate at its start, hook.py `_note_session`), in file order; [] for no file. A
    line that is no JSON object is skipped."""
    try:
        raw: bytes = (repo / SESSIONS_REL).read_bytes()
    except FileNotFoundError:
        return []
    out: list[dict[str, object]] = []
    for line in raw.splitlines():
        try:
            obj: object = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def stage_sessions(
    events: list[tuple[int, dict[str, object]]], stage: str, state: dict[str, Entry]
) -> list[tuple[str, str]]:
    """(harness, sid) of every session of `stage`, first seen first: the session of
    each of its claims (with the claim event's harness) and the writer of each event
    of the stage or of its entries (id `stage`, f.stage `stage`, or an id whose entry
    in `state` is of `stage` now). harness '' for an event written before events
    carried it; such a pair goes when the same sid is also seen with a harness."""
    seen: dict[tuple[str, str], None] = {}
    for _, ev in events:
        f: object = ev.get("f")
        fields: dict[str, object] = f if isinstance(f, dict) else {}
        e: Entry | None = state.get(str(ev.get("id")))
        if ev.get("id") != stage and fields.get("stage") != stage and not (
            e is not None and e.stage == stage
        ):
            continue
        tool: object = ev.get("harness")
        claimed: object = fields.get("session") if ev.get("ev") == "claim" else None
        for sid in (claimed, ev.get("sid")):
            if isinstance(sid, str) and sid.strip():
                seen[(tool if isinstance(tool, str) else "", sid.strip())] = None
    named: set[str] = {s for h, s in seen if h}
    return [(h, s) for h, s in seen if h or s not in named]


def _merged(recs: list[dict[str, object]], key: str) -> list[dict[str, object]]:
    """`recs` merged by the value of `key` (first seen first); a later record's
    non-empty fields win (a teammate's start line, then its stop line with the
    transcript)."""
    out: dict[str, dict[str, object]] = {}
    for r in recs:
        k: str = str(r.get(key))
        out[k] = {**out.get(k, {}), **{f: v for f, v in r.items() if v}}
    return list(out.values())


def _size(path: Path) -> int | None:
    """Bytes of a transcript: a file's size, a folder's files summed (Vibe keeps a
    session as a folder); None when there is neither."""
    if path.is_file():
        return path.stat().st_size
    if not path.is_dir():
        return None
    return sum(
        os.path.getsize(os.path.join(d, n))
        for d, _, names in os.walk(path) for n in names
        if os.path.isfile(os.path.join(d, n))
    )


def _session_row(r: dict[str, object], who: str) -> str:
    """One row of rk stage-sessions: harness, role, `who`, then the transcript with
    exists yes/no, its size and a flag over 100 MB; else the export command."""
    head: str = f"{r.get('harness') or '-'}  {r.get('role')}  {who}"
    path: object = r.get("transcript")
    if isinstance(path, str) and path:
        size: int | None = _size(Path(path))
        if size is None:
            return f"{head}  {path}  exists no"
        big: str = "  OVER 100 MB" if size > BIG_TRANSCRIPT else ""
        return f"{head}  {path}  exists yes  {size / 1e6:.1f} MB{big}"
    export: object = r.get("export")
    if isinstance(export, str) and export:
        return f"{head}  export: {export}"
    return f"{head}  no transcript recorded"


def _chat_folders(repo: Path, near: Path | None = None) -> list[Path]:
    """The folders that hold Claude Code's chats of this project: `near`, then those
    beside it (no `near`: in projects/ of $CLAUDE_CONFIG_DIR, else ~/.claude) named
    after the main checkout `repo` or a path below it, where a session in a worktree
    keeps its chat; the name is the path with a - for all but letters and digits."""
    conf: str = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    top: Path = near.parent if near else Path(conf) / "projects"
    name: str = re.sub(r"[^A-Za-z0-9]", "-", str(repo))
    try:
        beside: list[Path] = sorted(
            d for d in top.iterdir()
            if d != near and (d.name == name or d.name.startswith(f"{name}-"))
        )
    except OSError:  # no such folder: Claude Code never ran here
        beside = []
    return [near, *beside] if near else beside


@functools.cache
def _chat_head(path: Path) -> tuple[str, str, str]:
    """(team, teammate, start) of a Claude Code chat file from its first 40 lines: the
    first line with a `teamName` (line 6 to 8 in 105 files of six weeks, 2026-12-22)
    and the first `timestamp`; '' for what is not there or not readable."""
    start: str = ""
    try:
        with path.open("rb") as fh:
            for raw in itertools.islice(fh, 40):
                try:
                    obj: object = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    continue
                start = start or str(obj.get("timestamp") or "")
                if obj.get("teamName"):
                    return str(obj["teamName"]), str(obj.get("agentName") or ""), start
    except OSError:
        pass
    return "", "", start


def _chat_record(role: str, path: Path, **more: object) -> dict[str, object]:
    """A record as `session_records` gives it, for a chat file found by a search."""
    return {"sid": path.stem, "harness": "claude-code", "role": role,
            "transcript": str(path), **more}


def _moment(stamp: str) -> float:
    """The `timestamp` of a chat's line in seconds; 0.0 for none or another format."""
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _started(chat: Path) -> list[tuple[str, float]]:
    """(agent id, time) of each teammate the lead of `chat` started, from the results
    of its Agent calls; for one in a pane the id is <name>@<team>. A lead's chat may
    have 200 MB: only lines with a `team_name` are parsed."""
    out: list[tuple[str, float]] = []
    try:
        with chat.open("rb") as fh:
            for raw in fh:
                if b'"team_name"' not in raw:
                    continue
                try:
                    obj: Any = json.loads(raw)
                    who: str = str(obj["toolUseResult"]["agent_id"])
                    out.append((who, _moment(str(obj.get("timestamp")))))
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:  # the chat is gone
        pass
    return out


def pane_mates(leads: dict[str, list[Path]], repo: Path) -> list[dict[str, object]]:
    """Records of the teammates of the Claude Code `leads` (id: its chats) that ran in
    a pane, by start (DB-298): each is a session of its own whose chat names its team
    and its name there; its own record calls it a lead and names no parent. Its lead is
    the one whose chat says it started that name in that team, of several the nearest
    in time: after a /clear the lead has a new id, its team keeps the old one. Else it
    is the lead the team is named after, session-<first 8 of its id>. A file last
    changed before a lead's chat began is not for that lead (not before its record:
    that may be hours late)."""
    folders: dict[Path, None] = {}
    began: dict[str, float] = {}
    named: dict[str, list[tuple[str, float]]] = {}
    for lead, own in leads.items():
        began[lead] = min((_moment(_chat_head(c)[2]) for c in own), default=0.0)
        for chat in own:
            if chat.parent not in folders:
                folders.update(dict.fromkeys(_chat_folders(repo, chat.parent)))
            if _chat_head(chat)[0]:  # a teammate itself: it starts none in a pane
                continue
            for who, at in _started(chat):
                named.setdefault(who, []).append((lead, at))
    found: list[tuple[str, dict[str, object]]] = []
    for path in (p for d in folders for p in d.glob("*.jsonl")):
        try:
            changed: float = path.stat().st_mtime
        except OSError:  # removed a moment ago
            continue
        able: list[str] = [s for s in leads if s != path.stem and began[s] <= changed]
        if not able:
            continue
        team, name, start = _chat_head(path)
        born: float = _moment(start) or changed
        mine: list[str] = [s for _, s in sorted((
            (abs(born - at), s) for s, at in named.get(f"{name}@{team}", ())
            if s in able and began[s] <= born  # not the same name before a /clear
        ), key=lambda x: x[0])] or [s for s in able if team == f"session-{s[:8]}"]
        if mine:
            found.append((start, _chat_record(
                "teammate", path, parent=mine[0], agent_id=path.stem, name=name)))
    return [r for _, r in sorted(found, key=lambda x: (x[0], str(x[1]["sid"])))]


def _helper_records(chat: Path) -> list[dict[str, object]]:
    """Records of the helpers that ran inside the Claude Code session of `chat`, by
    their files agent-<agent id>.jsonl in <sid>/subagents/ beside it, those of a
    Workflow in workflows/<run>/ there."""
    below: Path = chat.with_suffix("") / "subagents"
    return [
        _chat_record("teammate", f, sid=f.stem[6:], agent_id=f.stem[6:],
                     parent=chat.stem)
        for deep in ("", "workflows/*/")
        for f in sorted(below.glob(f"{deep}agent-*.jsonl"))
    ]


@functools.cache
def _own_calls(log: Path) -> tuple[float, ...]:
    """When Claude Code made a recap ("The user stepped away ...") or a compact in a
    session: calls of its own that start a helper and write no chat, only lines in
    subagents/model-calls/calls.jsonl.record (`log`) with that source. The format is
    Claude Code's own, seen in versions 2.1.353 to 2.1.355; other lines are skipped."""
    out: list[float] = []
    try:
        lines: list[bytes] = log.read_bytes().splitlines()
    except OSError:
        return ()
    for raw in lines:
        try:
            obj: Any = json.loads(raw)
            if obj["attachment"]["source"] in ("recap", "compact"):
                at: str = obj["timestamp"].replace("Z", "+00:00")
                out.append(datetime.fromisoformat(at).timestamp())
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return tuple(out)


def _is_own_call(r: dict[str, object]) -> bool:
    """Whether helper record `r` is a call of Claude Code's own (`_own_calls`), not a
    lost chat: its file does not exist and such a call was made within 5 seconds of
    its start. Web calls do not count: they lie as close to helpers with a chat."""
    path: Path = Path(str(r.get("transcript") or ""))
    if r.get("harness") != "claude-code" or path.suffix != ".jsonl" or path.exists():
        return False
    try:
        start: float = datetime.fromisoformat(str(r.get("t"))).timestamp()
    except ValueError:
        return False
    log: Path = path.parent / "model-calls" / "calls.jsonl.record"
    return any(abs(start - at) <= 5 for at in _own_calls(log))


def _cmd_stage_sessions(a: argparse.Namespace) -> int:
    """rk stage-sessions S-n (D-532): each session of the stage with its teammates and
    the transcript each recorded at its start, for Claude Code also what no record
    names: a lead's chat by its id, teammates that ran in a pane, the helpers of both
    (DB-298); writes nothing."""
    repo: Path = _repo(a)
    events: list[tuple[int, dict[str, object]]] = read_events(repo)
    state: dict[str, Entry] = fold(events)
    stage: str = resolve(state, a.id, stage=True)
    recs: list[dict[str, object]] = session_records(repo)
    pairs: list[tuple[str, str]] = stage_sessions(events, stage, state)

    def records_of(role: str, h: str, sid: str) -> list[dict[str, object]]:
        """The records of `role` with `sid`; with harness `h` unless it is ''."""
        return [
            r for r in recs if r.get("role") == role and r.get("sid") == sid
            and (not h or r.get("harness") == h)
        ]

    def below(sid: str, tool: str) -> list[dict[str, object]]:
        """The teammates of session `sid` of harness `tool`, one record for each."""
        return _merged([
            x for x in recs if x.get("role") == "teammate"
            and x.get("parent") == sid and x.get("harness") == tool
        ], "agent_id")

    def show_mates(sid: str, tool: str) -> None:
        """Print the teammates of a lead, below one that ran in a pane its helpers."""
        for r in below(sid, tool):
            print("  " + _session_row(r, str(r.get("name") or r.get("agent_id"))))
            for k in below(str(r["sid"]), tool) if r.get("sid") in heads else ():
                print("    " + _session_row(k, str(k.get("name") or k.get("agent_id"))))

    searched: dict[str, list[Path]] = {}  # Claude Code's leads: where each chat is
    for h, sid in pairs:
        if h not in ("", "claude-code") or records_of("teammate", h, sid):
            continue
        if not records_of("lead", h, sid):
            chats: list[Path] = [d / f"{sid}.jsonl" for d in _chat_folders(repo)]
            there: list[Path] = [c for c in chats if c.is_file()]
            recs += [_chat_record("lead", c) for c in there]
            searched[sid] = there or chats  # gone: its teammates may still be there
        else:
            searched[sid] = list(dict.fromkeys(
                Path(str(r["transcript"]))
                for r in records_of("lead", "claude-code", sid) if r.get("transcript")
            ))
        for chat in searched[sid]:
            recs += _helper_records(chat)
    panes: list[dict[str, object]] = pane_mates(searched, repo)
    recs += panes
    for p in panes:
        recs += _helper_records(Path(str(p["transcript"])))
    heads: set[str] = {s for h, s in pairs if records_of("lead", h, s)}
    heads |= {*searched, *(str(p["sid"]) for p in panes)}  # theirs stand below them
    recs = [r for r in recs if r.get("parent") not in heads or not _is_own_call(r)]
    pairs = [  # a teammate's own id (its shell's rk writes): listed under its lead;
        # a worker's worker (its parent a teammate) keeps its own row (DB-270 N1)
        (h, s) for h, s in pairs
        if not any(r.get("parent") in heads for r in records_of("teammate", h, s))
    ]
    lone: int = sum(  # a teammate row whose lead is not of the stage (DB-270 N3)
        1 for h, s in pairs
        if not records_of("lead", h, s) and records_of("teammate", h, s)
    )
    print(f"{stage}: {len(pairs) - lone} sessions (its claims and events); records: "
          f"{SESSIONS_REL}")
    for h, sid in pairs:
        leads: list[dict[str, object]] = records_of("lead", h, sid)
        if not leads:
            mates: list[dict[str, object]] = records_of("teammate", h, sid)
            for r in _merged(mates, "agent_id"):  # its lead is not of the stage
                print(_session_row(r, str(r.get("name") or r.get("agent_id"))))
            if not mates:
                print(f"{h or '-'}  lead  {sid}  no record")
                show_mates(sid, "claude-code")  # only there they are searched for
            continue
        found: list[str] = sorted({str(r.get("harness")) for r in leads})
        if len(found) > 1:  # an old event names no harness: every match is shown
            print(f"note: {sid} has records of {', '.join(found)}: check which ran it")
        for hv in found:
            mine: list[dict[str, object]] = [x for x in leads if x.get("harness") == hv]
            for r in _merged(mine, "transcript"):
                print(_session_row(r, sid))
            show_mates(sid, hv)
    return 0


def _code(st: Entry) -> str:
    """A stage's code (`03b` of `03b-paper-x`); its id for a title without one."""
    return st.title.split("-", 1)[0] if STAGE_RE.match(st.title) else st.id


def token(state: dict[str, Entry], sess: str) -> str:
    """The file token of session `sess` (D-154, R7): the code of the stage it
    claims, else its short token (`sid_token`); '' without an id."""
    mine: Entry | None = _claimed(state, sess)
    return _code(mine) if mine is not None else sid_token(sess)


def _cmd_token(a: argparse.Namespace) -> int:
    """Read-only: the calling session's file token (nothing without a session
    id); --stages: `S-n <code> <claiming session's token or ->` per open stage
    (hooks)."""
    state: dict[str, Entry] = load(_repo(a))
    if not a.stages:
        tok: str = token(state, session_id())
        if tok:
            print(tok)
        return 0
    for st in sorted(state.values(), key=lambda x: x.lines[0]):
        if st.type == "stage" and st.status == "open":
            print(f"{st.id} {_code(st)} {sid_token(st.claim) or '-'}")
    return 0


def _folder_move_refs(
    repo: Path, state: dict[str, Entry], what: str, old: str, new: str
) -> tuple[dict[str, list[str]], int]:
    """Before stage folder `old` becomes `new` (`what`: the command and id, for
    the refusals): refuse a missing `old` or a `new` that is there (folders are
    never merged); then `_refs_moved` of the two."""
    if not (repo / old).is_dir():
        raise LedgerError(f"cannot {what}: no folder {old}; restore it first")
    same: bool = (  # a case-only rename where the file system ignores case
        old.lower() == new.lower()
        and not os.path.islink(repo / new)
        and os.path.lexists(repo / new)
        and os.path.samefile(repo / old, repo / new)
    )
    if os.path.lexists(repo / new) and not same:
        raise LedgerError(
            f"cannot {what}: {new} is there already; folders are not merged: move "
            "it away first"
        )
    return _refs_moved(repo, state, old.rstrip("/"), new.rstrip("/"))


def _rename_folder(
    repo: Path, what: str, old: str, new: str, moves: list[tuple[Path, Path]]
) -> None:
    """The last step of a `build` under `_append_renaming`: rename `old` to `new`
    and list it in `moves`; nothing may fail in `build` after it."""
    try:
        os.rename(repo / old, repo / new)
    except OSError as err:
        raise LedgerError(f"cannot {what}: {old} -> {new}: {err.strerror}") from None
    moves.append((repo / old, repo / new))


def _renamed_title(e: Entry, topic: str) -> str:
    """Stage `e`'s title with its kind-topic part replaced by `topic`: the
    NN[letter]- prefix of an opened or done stage stays; a planned or shelved one
    (no NN; its P-<n> is in the folder name) is just `topic`."""
    if STAGE_RE.match(e.title):
        return f"{e.title.split('-', 1)[0]}-{topic}"
    return topic


def _cmd_stage_rename(a: argparse.Namespace) -> int:
    """Rename a stage's kind-topic in one locked step: the NN or P-<n> stays,
    the folder is renamed, every ref under it rewritten (as stage-open); a done
    stage needs --note and gets its record written again."""
    repo: Path = _repo(a)
    who: str = _name(a.who, "--who")
    if not PLAN_RE.match(a.topic):
        raise LedgerError(
            f"stage-rename {a.id} '{a.topic}': want {PLAN_FORM} (letters, digits, "
            "_ . - in the topic); the NN or P-<n> stays"
        )
    if a.note is not None and not a.note.strip():
        raise LedgerError("--note needs text")
    moves: list[tuple[Path, Path]] = []
    said: list[str] = []
    done: list[str] = []

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        sid: str = resolve(state, a.id, stage=True)
        st: Entry = state[sid]
        if _imported(st):
            raise LedgerError(
                f"{sid} is imported: its folder is a legacy path and keeps its name"
            )
        if st.status in ("dropped", "superseded"):
            raise LedgerError(
                f"{sid} is {st.status}: a dropped or superseded stage is not renamed"
            )
        if st.status == "done" and a.note is None:
            raise LedgerError(
                f"{sid} is done: renaming a closed stage needs --note: why (text "
                "outside the ledger keeps the old path)"
            )
        title: str = _title(_renamed_title(st, a.topic))
        if title == st.title:
            raise LedgerError(f"{sid} is named {title} already: nothing to rename")
        others: dict[str, Entry] = {k: v for k, v in state.items() if k != sid}
        _check_names(others, "stage", title, a)  # its own code stays its own
        old: str = _stage_dir(st)
        new: str = _stage_dir(replace(st, title=title))
        refs, k = _folder_move_refs(repo, state, f"stage-rename {sid}", old, new)
        f: dict[str, object] = {"title": title, "refs": refs.pop(sid, st.refs)}
        if a.note is not None:
            f["note"] = _note_plus(st.note, a.note)
        evs: list[dict[str, object]] = [make_event(who, "set", sid, f)] + [
            make_event(who, "set", i, {"refs": r}) for i, r in refs.items()
        ]
        _rename_folder(repo, f"stage-rename {sid}", old, new, moves)
        said[:] = [f"renamed {sid}: {st.title} -> {title}", f"folder {old} -> {new}"]
        said.append(f"refs: {k} rewritten")
        done[:] = [sid] if st.status == "done" else []
        return evs

    state: dict[str, Entry] = _append_renaming(repo, build, moves)
    print("\n".join(said))
    if done:  # its record is written again with the stage-close writer
        print(_write_stage_record(repo, state[done[0]]))
    return 0


def _cmd_reref(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    who: str = _name(a.who, "--who")
    if not a.old.strip() or not a.new.strip():
        raise LedgerError("reref needs a non-empty OLD and NEW")
    # NEW as any --ref (absolute inside the repo made relative; outside refused);
    # OLD made relative the same way, but may name an old ref outside the repo
    old: str = posixpath.normpath(_rel_refs(repo, [a.old], "OLD", strict=False)[0])
    new: str = posixpath.normpath(_rel_refs(repo, [a.new], "NEW")[0])
    if new == old or new.startswith(old + "/"):
        raise LedgerError(
            f"reref: NEW {a.new} lies inside OLD {a.old}; a second run would apply "
            "again: move to a path outside OLD"
        )

    changed: list[tuple[str, str, str]] = []  # (id, old ref, new ref)

    def plan(state: dict[str, Entry]) -> list[dict[str, object]]:
        changed.clear()
        out: list[dict[str, object]] = []
        for e in sorted(state.values(), key=lambda x: x.lines[0]):
            pairs: list[tuple[str, str | None]] = [
                (r, _moved_ref(repo, r, old, new)) for r in e.refs
            ]
            hits: list[tuple[str, str]] = [(r, m) for r, m in pairs if m is not None]
            if not hits:
                continue
            refs: list[str] = list(dict.fromkeys(m or r for r, m in pairs))
            changed.extend((e.id, r, m) for r, m in hits)
            out.append(make_event(who, "set", e.id, {"refs": refs}))
        missing: list[str] = [
            f"{i} {n}" for i, _, n in changed if _is_path(n) and not _there(repo / n)
        ]
        if missing:
            more: str = f"\n  +{len(missing) - 20} more" if len(missing) > 20 else ""
            lines: str = "\n  ".join(missing[:20])
            raise LedgerError(
                f"reref refused, nothing written: {len(missing)} new path(s) do not "
                f"exist (move the files first):\n  {lines}{more}"
            )
        return out

    if a.dry_run:
        plan(load(repo))
    else:
        append(repo, plan)
    if not changed:
        print(f"no ref starts with '{a.old}'; nothing written")
        return 0
    for eid, o, n in changed:
        print(f"{eid} {o} -> {n}")
    n_ids: int = len({i for i, _, _ in changed})
    verb: str = "would change" if a.dry_run else "changed"
    tail: str = " (dry run, nothing written)" if a.dry_run else ""
    print(f"{verb} {len(changed)} refs of {n_ids} entries{tail}")
    return 0


def _nonneg(value: int, flag: str) -> int:
    if value < 0:
        raise LedgerError(f"{flag} must not be negative")
    return value


def entry_json(state: dict[str, Entry], e: Entry) -> dict[str, object]:
    """JSON-OUT: every field of the entry plus `shown`, the status to display;
    the object `rk ui` serves in /api/ledger `entries[]` (a new `Entry` field
    shows up in both by itself)."""
    return {**asdict(e), "shown": shown_status(state, e)}


FIELD_ALIAS: dict[str, str] = {"label": "legacy_id"}  # show prints it as label


def field_lines(state: dict[str, Entry], e: Entry, name: str) -> list[str]:
    """T-422 `show --field NAME`: the value of one field of `e` as plain lines (a
    list: one item per line; a file or other object: one JSON line each; empty:
    no line). The names are those of `show --json`, plus `label` and the keys
    an entry keeps beside them (reason, milestone, pin, ...)."""
    d: dict[str, object] = entry_json(state, e)
    extra: object = d.pop("extra", {})
    more: dict[str, object] = dict(extra) if isinstance(extra, dict) else {}
    more.update(stage_texts(e))
    more["checked"] = proof(e)  # worked out, as show prints them
    if e.type == "decision":
        more["state"] = decision_state(state, e)
    key: str = FIELD_ALIAS.get(name, name)
    if key in d:
        v: object = d[key]
    elif key in more:
        v = more[key]
    elif name in (  # known, not set here
        "label", "reason", "milestone", "pin", "then", "because", "rejected", "state",
        "next", *STAGE_FIELDS,
    ):
        v = None
    else:
        known: list[str] = sorted({*d, *more, "label"} - {"lines"})
        raise LedgerError(f"--field {name}: no such field; known: {', '.join(known)}")
    if v is None or v == "" or v == []:
        return []
    if isinstance(v, list):
        return [x if isinstance(x, str) else json.dumps(x) for x in v]
    if isinstance(v, (dict, bool)):
        return [json.dumps(v)]
    return str(v).splitlines() or [""]


def _print_json(entries: list[dict[str, object]]) -> None:
    """`--json`: one line, one ASCII object `{"entries": [...]}`, nothing else."""
    print(json.dumps({"entries": entries}))


def _cmd_list(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    state: dict[str, Entry] = load(repo)
    typ: str | None = check_type(a.type, known_types(repo)) if a.type else None
    stage: str | None = resolve(state, a.stage, stage=True) if a.stage else None
    if a.json:  # the text list's selection; cut only by an explicit --limit
        _, shown = list_rows(
            state, type_=typ, owner=a.owner, stage=stage,
            include_closed=a.all, status=a.status,
        )
        cut: int = _nonneg(a.limit, "--limit") if a.limit is not None else 0
        _print_json([entry_json(state, e) for e in (shown[:cut] if cut else shown)])
        return 0
    print(
        format_list(
            state,
            datetime.now().astimezone(),
            type_=typ,
            owner=a.owner,
            stage=stage,
            limit=_nonneg(LIST_LIMIT if a.limit is None else a.limit, "--limit"),
            include_closed=a.all,
            status=a.status,
            own=own_event(repo),
        )
    )
    return 0


def _val(v: object) -> str:
    s: str = v if isinstance(v, str) else json.dumps(v)
    return s.replace("\n", "\\n")[:60]


def _meta(ev: dict[str, object]) -> str:
    """kit, sid and rules of an event as one line ('' when it has none)."""
    parts: list[str] = []
    for k in ("kit", "sid", "rules"):
        v: object = ev.get(k)
        if k == "rules" and isinstance(v, dict):
            v = ",".join(f"{f}:{s}" for f, s in v.items()) or "none"
        if v is not None:
            parts.append(f"{k}={v if isinstance(v, str) else json.dumps(v)}")
    return " ".join(parts)


def _cmd_show(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    events: list[tuple[int, dict[str, object]]] = read_events(repo)
    state: dict[str, Entry] = fold(events)
    entries: list[Entry] = [_entry(state, ref) for ref in a.id]  # all or none
    if a.json:  # JSON-OUT: argument order, no history (the events are the ledger)
        _print_json([entry_json(state, e) for e in entries])
        return 0
    if a.field is not None:  # T-422: one field per entry, an id line when several
        blocks: list[list[str]] = [field_lines(state, e, a.field) for e in entries]
        for e, lines in zip(entries, blocks):
            if len(entries) > 1:
                print(f"{e.id}:")
            for line in lines:
                print(line)
        return 0
    own: str = own_event(repo)
    for i, e in enumerate(entries):
        if i:
            print()
        _show_one(e, state, events, _notes().show_lines(repo, e.id, state), own)
    return 0


# rk.py's loader of a file next to it; rk.py's `_load_sibling` (or ui.py's loader)
# puts it here when it loads this file (DB-213: one copy of the load-by-path code)
LOAD: list[Callable[[str, str], ModuleType]] = []


def _notes() -> ModuleType:
    """notes.py next to this file (SHOW-NOTES), loaded on first use (it imports
    this module) through the loader in LOAD."""
    if "rk_notes" in sys.modules:
        return sys.modules["rk_notes"]
    if not LOAD:
        raise ImportError("ledger.py needs rk.py's loader for notes.py: load it "
                          "with rk._load_sibling()")
    return LOAD[0]("rk_notes", "notes.py")


def _work_line(e: Entry) -> str:
    """`branch t/T-1, commits a1b2c3d, ...` of an entry with traced files."""
    parts: list[str] = [f"branch {e.branch}"] * bool(e.branch)
    parts += [f"commits {', '.join(e.commits)}"] * bool(e.commits)
    return "; ".join(parts) or "no branch or commit"


def _file_line(x: dict[str, object]) -> str:
    """One file of the `files:` block of show, like `git diff --stat`: status
    letter, path (`old -> new` for a rename), +add -del or `binary`."""
    name: str = f"{x['old']} -> {x['path']}" if x["status"] == "R" else str(x["path"])
    count: str = "binary" if x["add"] == -1 else f"+{x['add']} -{x['del']}"
    at: str = f" ({x['commit']})" if x["commit"] else ""
    return f"  {x['status']} {name}  {count}{at}"


def _paused_reason(e: Entry, events: list[tuple[int, dict[str, object]]]) -> bool:
    """`e`'s reason was set by rk stage-unclaim: the last line that sets a
    reason is followed by an empty claim (blind9 3: show prints it only while
    the stage is `unclaimed`)."""
    mine: list[dict[str, object]] = [ev for _, ev in events if ev.get("id") == e.id]
    k: int = max(
        (i for i, ev in enumerate(mine)
         if isinstance(f := ev.get("f"), dict) and "reason" in f),
        default=-1,
    )
    nxt: dict[str, object] | None = mine[k + 1] if 0 <= k < len(mine) - 1 else None
    return nxt is not None and nxt.get("ev") == "claim" and nxt.get("f") == {
        "session": ""
    }


def _show_one(
    e: Entry,
    state: dict[str, Entry],
    events: list[tuple[int, dict[str, object]]],
    notes: list[str],
    own: str,
) -> None:
    hide: str = "" if e.unclaimed or not _paused_reason(e, events) else "reason"
    more: dict[str, str | bool] = {**e.extra, "checked": proof(e)}
    if e.type == "decision":  # D-636: also when an older kit logged it
        more = {
            "then": NOT_RECORDED, "because": NOT_RECORDED, **more,
            "state": decision_state(state, e),
        }
    for k in ("checked", "changes"):  # changes: empty after a --commit-drop
        if not more.get(k, True):
            del more[k]
    if e.type == "stage":  # T-508
        more = {
            **{k: v for k, v in more.items() if k not in STAGE_FIELDS + DRAFT_KEYS},
            **stage_texts(e),
        }
    fields: list[tuple[str, str]] = [  # the legacy_id field shows as label
        ("id", e.id), ("label", str(e.extra.get("legacy_id", ""))),
        ("type", e.type), ("title", e.title),
        *([("desc", e.desc.replace("\n", "\\n"))] if e.desc else []),
        ("status", e.status),
        *(  # D-56: one line when the shown status differs; R4: a claimed stage
            [("shown", f"running {sid_token(e.claim)} (claimed by session {e.claim})")]
            if e.claim
            else [("shown", f"{s} (stage {e.stage} is {s})")]
            if (s := shown_status(state, e)) != e.status else []
        ),
        ("owner", e.owner), ("stage", e.stage),
        ("note", e.note.replace("\n", "\\n")),
        ("links", ", ".join(e.links)), ("refs", ", ".join(e.refs)),
        ("created", e.created), ("updated", e.updated),
        *(
            (k, str(v).replace("\n", "\\n"))
            for k, v in more.items()
            if k not in ("legacy_id", hide) and (k != "queue" or e.status == "planned")
        ),
    ]
    for k, v in fields:
        print(f"{k}: {v}")
    for other in state.values():
        if e.id in numbers_before(other):
            until: str = str(other.extra["was"]).partition(" until ")[2]
            print(f"also {e.id} until {until}: {other.id} {other.title}")
    if e.files or e.branch or e.commits:
        print(f"files: ({_work_line(e)})")
        for changed in e.files:
            print(_file_line(changed))
    linked: list[str] = _union(
        e.links, [x.id for x in state.values() if e.id in x.links]
    )
    if linked:
        print("linked:")
        for lid in linked:
            x: Entry | None = state.get(lid)
            word: str = _line_word(x, _shown_with_claim(state, x), own) if x else ""
            print(_clip(f"  {lid} {word}: {x.title}") if x else f"  {lid} unknown")
    for line in notes:  # SHOW-NOTES: the live viewer notes linking this entry
        print(line)
    print("history:")
    held: str = ""  # the last claiming session: an unclaim names it (D-215)
    for _, ev in events:
        if ev.get("id") != e.id:
            continue
        f: object = ev.get("f")
        pairs: str = ", ".join(
            f"{k}={_val(v)}" for k, v in (f.items() if isinstance(f, dict) else [])
        )
        if ev.get("ev") == "claim" and isinstance(f, dict):
            sess: object = f.get("session")
            if sess == "":
                pairs += f" (unclaimed from session {held or '-'})"
            elif isinstance(sess, str):
                held = sess
        print(f"  {ev.get('ts')} {ev.get('who')} {ev.get('ev')} {pairs}")
        meta: str = _meta(ev)
        if meta:
            print(f"    {meta}")


def _names_file(e: Entry, path: str) -> bool:
    """`path` (normalized) is a traced file of `e` (also the old name of a
    rename) or one of its refs."""
    return any(
        path in (posixpath.normpath(str(x["path"])),
                 posixpath.normpath(str(x["old"])) if x["old"] else "")
        for x in e.files
    ) or any(  # a ref may carry a :line or #anchor suffix (the viewer matches so)
        posixpath.normpath(re.split(r"[:#]", r, maxsplit=1)[0]) == path
        for r in e.refs
    )


def _cmd_search(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    state: dict[str, Entry] = load(repo)
    typ: str | None = check_type(a.type, known_types(repo)) if a.type else None
    exact: bool = (
        a.source is not None or a.legacy_id is not None or a.file is not None
    )
    if a.text is None and not exact:
        raise LedgerError("search needs TEXT, --source, --label or --file")
    needle: str = (a.text or "").lower()
    path: str | None = None if a.file is None else posixpath.normpath(
        _rel_refs(repo, [a.file], "--file", strict=False)[0]  # DB-133: absolute too
    )
    if path == ".":
        raise LedgerError("--file needs a file path, not a folder or empty")
    hits: list[Entry] = [  # newest first (DB-133): the limit cuts the oldest
        e
        for e in reversed(list(state.values()))
        if (typ is None or e.type == typ)
        and (a.source is None or e.extra.get("source") == a.source)
        and (a.legacy_id is None or e.extra.get("legacy_id") == a.legacy_id)
        and (path is None or _names_file(e, path))
        and any(
            needle in str(s).lower()
            for s in (e.title, e.note, e.desc, e.extra.get("legacy_id", ""),
                      e.extra.get("source", ""))
        )
    ]
    limit: int = _nonneg(a.limit, "--limit")
    cap: list[Entry] = hits[:limit] if limit else hits
    own: str = own_event(repo)
    for e in cap:
        src: str = f" [src {e.extra['source']}]" if _imported(e) else ""
        word: str = _line_word(e, _shown_with_claim(state, e), own)
        print(f"{e.id} {word}: {e.title}{src}")
    if len(cap) < len(hits):
        print(_more(len(hits) - len(cap)))
    if LOAD:  # a search of this session: its next question may be asked (D-640)
        LOAD[0]("rk_recall", "recall.py").note_search(repo, session_id())
    return 0


def _cmd_recent(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    events: list[tuple[int, dict[str, object]]] = read_events(repo)
    state: dict[str, Entry] = fold(events)
    if a.n < 1:
        raise LedgerError("-n must be at least 1")
    own: str = own_event(repo)
    seen: set[str] = set()
    for _, ev in reversed(events):
        eid: str = str(ev["id"])
        if eid in seen:
            continue
        seen.add(eid)
        e: Entry = state[eid]
        print(
            _clip(
                f"{str(ev['ts'])[:16]} {ev['who']} {ev['ev']} {eid} "
                f"{_line_word(e, e.status, own)}: {e.title}"
            )
        )
        if len(seen) == a.n:
            break
    return 0


def _cmd_render(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    state: dict[str, Entry] = append(repo, lambda s: [])
    n: int = sum(1 for e in state.values() if _shown_open(state, e))  # D-56
    print(f"wrote {STATUS_REL} ({n} open)")
    return 0


def _sign_off_problems(
    state: dict[str, Entry], sid: str, sign: str | None, reopened: int = 0
) -> list[str]:
    """Why `sign` is not a valid sign-off for stage `sid` (empty = valid).
    `reopened`: ledger line of a reopen of the stage after `sign` was logged (0:
    none, `_reopen_line`); it signed off the earlier close, not this one."""
    fix: str = (
        f"ask the user to sign off {sid}: show the user the result with the question "
        f"(rk show {sid} --field result); only after the user has given it, log "
        f'it (add decision "sign-off: {state[sid].title}" --owner user --desc <text> '
        f'--then "nothing:<why>" --because <the user\'s words> --link {sid}) and pass '
        "its id. Never log a sign-off the user has not given"
    )
    if not sign:
        return [f"needs --sign-off D-<m>, a user decision with --link {sid}; {fix}"]
    d: Entry | None = state.get(sign)
    if d is None or d.type != "decision":
        return [f"{sign} is not a decision; {fix}"]
    out: list[str] = []
    if d.owner != "user":
        out.append(f"{sign} has owner {d.owner}; the sign-off needs owner user")
    if d.status != "done":
        out.append(f"{sign} is {d.status}, not in force")
    if sid not in d.links:  # its stage field alone is not enough: decisions
        # default to the caller's open stage, so any user decision would pass
        out.append(f"{sign} does not link {sid} (--link {sid}); {fix}")
    elif sid in then_ids(d):  # linked as the work that carries the decision out
        out.append(f"{sign} names {sid} in --then, so it does not sign it off; {fix}")
    elif sign in str(state[sid].extra.get("why_from", "")).split(", "):  # T-508
        out.append(f"{sign} is what {sid} was opened from, not its sign-off; {fix}")
    if reopened:
        out.append(
            f"{sign} was logged before {sid} was reopened (line {reopened}); a "
            f"reopened stage needs a new sign-off; {fix}"
        )
    return out


def _reopen_line(
    events: list[tuple[int, dict[str, object]]], sid: str, sign: str
) -> int:
    """Line of the last reopen of stage `sid` (a set to open) after decision `sign`
    was logged; 0 if none. The stage-open of a planned stage (planned -> open) is no
    reopen."""
    line: int = 0
    was: object = None
    for n, ev in events:
        if ev.get("id") == sign and ev.get("ev") == "add":
            line = 0
        f: object = ev.get("f")
        if ev.get("id") != sid or not isinstance(f, dict):
            continue
        if ev.get("ev") == "set" and f.get("status") == "open" and was != "planned":
            line = n
        was = f.get("status", was)
    return line


def _stage_checks(repo: Path, ref: str, local: bool, hard_only: bool = False) -> None:
    """The doctor checks of one open stage, before it is closed: prints what
    they find; refuses (LedgerError) on a missing ref or stage folder.
    `local`: pm/ is local only (`_findings`). `hard_only`: the rerun under the
    lock (DB-21), silent unless it refuses."""
    raw: bytes = (repo / LEDGER_REL).read_bytes()
    events: list[tuple[int, dict[str, object]]] = _parse(raw)
    state: dict[str, Entry] = fold(events)
    sid: str = resolve(state, ref, stage=True)
    if state[sid].status != "open":
        return  # refused below, with the reason
    found, notes = _findings(repo, raw, events, state, sid, False, local)
    if not found or (hard_only and not any(h for h, _, _ in found)):
        return  # the git and pm notes alone are not worth a line (D-73)
    n_hard: int = _print_findings(found, notes, f"checks {sid}")
    if n_hard:
        raise LedgerError(
            f"stage-close {sid} refused: {n_hard} HARD finding(s) above; a missing "
            "ref: restore the file or set <id> --ref-drop <path>; a missing stage "
            f"folder: restore {_stage_dir(state[sid])}"
        )


def _stamps(ev: dict[str, object] | None) -> str:
    rules: object = ev.get("rules") if ev else None
    if not isinstance(rules, dict) or not rules:
        return "none"
    return ", ".join(f"{k} {v}" for k, v in sorted(rules.items()))


def render_stage_record(
    events: list[tuple[int, dict[str, object]]], sid: str
) -> str:
    """The record of closed stage `sid` as of its close: a function of the ledger
    lines up to the close alone (no clock), so it is the same when made again.
    Stage entries, entries touched in the window (the stage's open spans: add or
    reopen to close), decisions by owner, what is left open, the kit, session
    and rule values seen. A reopened stage's record also carries RECORD_MARK and
    a `Reopened` part; a stage never reopened gets no such line. The one thing
    read after the close (D-43): a later title change adds the line `renamed to
    <title> on <date>` (the last one) below the head, which keeps the title at
    the close."""
    upto: list[tuple[int, dict[str, object]]] = _until_close(events, sid)
    end: int = upto[-1][0]
    at: dict[int, int] = {n: k for k, (n, _) in enumerate(upto)}  # by time, not line
    state: dict[str, Entry] = fold(upto)
    st: Entry = state[sid]
    spans: list[tuple[int, int]] = [
        (lo, end if hi is None else hi)
        for lo, hi in _record_spans(upto, sid, st.lines[0])
    ]
    first: int = spans[0][0]  # the add line, or the stage-open of a planned add
    added_closed: bool = spans[0] == (first, first)  # span 0 is the add line only
    window: list[tuple[int, dict[str, object]]] = [
        (n, v) for n, v in upto if any(at[lo] <= at[n] <= at[hi] for lo, hi in spans)
    ]
    by_line: dict[int, dict[str, object]] = dict(upto)
    from_ts: object = (  # created: an imported stage's --date, as in 0.2.4
        st.created if first == st.lines[0] else by_line[first].get("ts")
    )
    window_line: str = (  # one span: the form of 0.2.3, byte for byte
        f"Window: ledger lines {first} to {end}, {from_ts} to {st.updated}."
        if len(spans) == 1
        else "Window: ledger lines " + ", ".join(  # times per span, not across gaps
            f"{lo} to {hi} ({by_line[lo].get('ts')} to {by_line[hi].get('ts')})"
            for lo, hi in spans
        ) + "."
    )
    add_f: object = by_line[st.lines[0]].get("f")
    add_status: object = add_f.get("status") if isinstance(add_f, dict) else None
    reopens: list[str] = []
    for k, ((lo, _), (_, closed)) in enumerate(zip(spans[1:], spans)):
        ev: dict[str, object] = by_line[lo]
        f: object = ev.get("f")
        why: object = f.get("reason") if isinstance(f, dict) else None
        tail: str = f": {_cut(why)}" if isinstance(why, str) and why.strip() else ""
        since: str = (  # span 0 of a stage imported not open was no close
            f"import at line {closed} ({add_status})"
            if k == 0 and added_closed
            else f"close at line {closed}"
        )
        reopens.append(
            f"- line {lo}, {str(ev.get('ts'))[:10]}, {ev.get('who')}, after the "
            f"{since}{tail}"
        )
    touched: set[object] = {v.get("id") for _, v in window} - {sid}
    mine: list[Entry] = [e for e in state.values() if e.stage == sid and e.id != sid]
    other: list[Entry] = [
        e for e in state.values() if e.id in touched and e.stage != sid
    ]

    def line(e: Entry) -> str:
        why: object = e.extra.get("reason")  # beside a dropped entry: the why
        tail: str = (
            f" -- reason: {_cut(why)}"
            if e.status in ("dropped", "shelved") and isinstance(why, str) and why
            else ""
        )
        return f"- {e.id} {e.type} {e.status} ({e.owner}) {e.title}{tail}"

    def part(title: str, lines: list[str]) -> list[str]:
        return ["", f"## {title}", *(lines or ["none"])]

    decs: list[Entry] = [e for e in [*mine, *other] if e.type == "decision"]
    by_owner: list[str] = []
    for who in sorted({e.owner for e in decs}):
        by_owner += [f"### {who}"] + [
            f"- {e.id} {e.title}" + ("" if e.status == "done" else f" ({e.status})")
            for e in decs
            if e.owner == who
        ]

    def seen(key: str) -> str:
        vals: list[str] = [str(v[key]) for _, v in window if v.get(key)]
        return ", ".join(dict.fromkeys(vals)) or "none"

    close_ev: dict[str, object] = by_line[end]
    renamed: list[str] = []  # D-43: a title change after the close, the last one
    for _, v in events[len(upto):]:
        nf: object = v.get("f")
        if v.get("id") == sid and isinstance(nf, dict) and "title" in nf:
            renamed = [f"renamed to {nf['title']} on {str(v.get('ts'))[:10]}"]
            if nf["title"] == st.title:  # back to the title at the close
                renamed = []
    out: list[str] = [
        _record_head(st),
        *renamed,
        *([RECORD_MARK.format(sid=sid, end=end)] if reopens else []),
        "",
        f"Generated from {LEDGER_REL} by rk.py when the stage was closed; frozen",
        "with the stage. Do not edit: hand edits are blocked.",
        window_line,
        *(part(f"Reopened ({len(reopens)})", reopens) if reopens else []),
        *part(f"Entries of the stage ({len(mine)})", [line(e) for e in mine]),
        *part(
            f"Entries touched in the window, not of the stage ({len(other)})",
            [f"{line(e)} [{_stage_word(e)}]" for e in other],
        ),
        *part("Decisions by owner", by_owner),
        *part(
            "Left open",
            [line(e) for e in [*mine, *other] if _is_open(e)],
        ),
        "",
        "## Seen in the window",
        f"kit: {seen('kit')}",
        f"sid: {seen('sid')}",
        f"rules at open: {_stamps(by_line[first])}",
        f"rules at close: {_stamps(close_ev)}",
    ]
    return "\n".join(out) + "\n"


def _record_head(st: Entry) -> str:
    return f"# Ledger of stage {st.id} {st.title} (generated)"


def _record_current(
    text: str | None, events: list[tuple[int, dict[str, object]]], sid: str
) -> bool:
    """Whether `text` is the record of the last close of stage `sid`: its first
    line (the title at the close) and its RECORD_MARK match the record made now.
    A record without the mark (a stage never reopened, or written by 0.2.3 and
    earlier) matches by its `Window:` line in the 0.2.3 form, frozen here so
    that a later change of the record's wording does not make it stale."""
    if text is None:
        return False
    want: str = render_stage_record(events, sid)
    if text.split("\n", 1)[0] != want.split("\n", 1)[0]:
        return False

    def renamed(t: str) -> str | None:
        """The `renamed to` line below the head (D-43), if there is one."""
        second: list[str] = t.split("\n", 2)[1:2]
        return second[0] if second and second[0].startswith("renamed to ") else None

    if renamed(text) != renamed(want):  # a title change after the close
        return False
    mark: re.Match[str] | None = RECORD_MARK_RE.search(text)
    if mark is not None:
        now: re.Match[str] | None = RECORD_MARK_RE.search(want)
        return now is not None and now.group(0) == mark.group(0)
    upto: list[tuple[int, dict[str, object]]] = _until_close(events, sid)
    end: int = upto[-1][0]
    st: Entry = fold(upto)[sid]
    lo: int = _record_spans(upto, sid, st.lines[0])[0][0]  # add line, or the open
    from_ts: object = st.created if lo == st.lines[0] else dict(upto)[lo].get("ts")
    old: str = (  # 0.2.3: one span, add to close; never change this literal
        f"Window: ledger lines {lo} to {end}, {from_ts} to {st.updated}."
    )
    return old in text.split("\n")


def _file_text(path: Path) -> str | None:
    """A file's text; None if it is not there or not readable."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _record_folder(repo: Path, st: Entry) -> Path | None:
    """The folder for the record of stage `st`; None when its title is no folder
    name (`.`, `..`, odd characters) or an imported stage has no folder."""
    folder: Path = repo / _stage_dir(st)
    if st.title in (".", "..") or not NAME_RE.match(st.title):
        return None
    return None if _imported(st) and not os.path.isdir(folder) else folder


def _first_line(path: Path) -> str | None:
    """First line of a file; None if it is not there or not readable."""
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            return fh.readline().rstrip("\n")
    except OSError:
        return None


def _write_stage_record(repo: Path, st: Entry) -> str:
    """Write LEDGER.md into the folder of the closed stage `st`; the receipt line.
    Only stage-close calls this; the file is never edited by hand. A file that
    is there without the generated header is not overwritten."""
    rel: str = f"{_stage_dir(st)}{STAGE_RECORD}"
    folder: Path | None = _record_folder(repo, st)
    if folder is None:
        return f"no {STAGE_RECORD}: {st.id} has no folder {_stage_dir(st)}"
    tmp: Path = folder / (STAGE_RECORD + ".tmp")
    again: str = f"; then run rk stage-close {st.id} to write it"
    try:
        text: str = render_stage_record(read_events(repo), st.id)
        have: str | None = _first_line(folder / STAGE_RECORD)
        # its own record under any title (a rename between closes, bughunt M1)
        own: re.Pattern[str] = re.compile(
            rf"# Ledger of stage {re.escape(st.id)} \S+ \(generated\)"
        )
        if have is not None and not own.fullmatch(have):
            raise LedgerError(
                f"{st.id} is closed, but {rel} is there and is not a generated "
                f"record: not overwritten; move it away{again}"
            )
        folder.mkdir(parents=True, exist_ok=True)
        write_utf8(tmp, text)
        replace_file(tmp, folder / STAGE_RECORD)
    except OSError as err:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise LedgerError(
            f"{st.id} is closed, but {rel} could not be written: {err.strerror}"
            f"; fix that{again}"
        ) from None
    return f"wrote {rel}"


def _named_by(state: dict[str, Entry], e: Entry) -> list[str]:
    """The entries logged after `e` that link it (`state` is in the order they were
    added)."""
    ids: list[str] = list(state)
    return [i for i in ids[ids.index(e.id) + 1:] if e.id in state[i].links]


def event_candidates(state: dict[str, Entry], sid: str) -> list[Entry]:
    """Events of stage `sid` that may be decisions (D-641): a later entry links
    them, or their title reads like a rule. In ledger order."""
    return [
        e for e in state.values()
        if e.type == "event" and e.stage == sid and e.status == "done"
        and (RULE_WORD_RE.search(e.title) or _named_by(state, e))
    ]


def _say_candidates(repo: Path, state: dict[str, Entry], sid: str) -> None:
    found: list[Entry] = event_candidates(state, sid)
    if not found or own_event(repo):
        return
    what: str = "1 event may be a decision"
    if len(found) > 1:
        what = f"{len(found)} events may be decisions"
    print(
        f"{what} (a later entry names it, or it reads like a rule); ask the user, "
        "then: rk set ID --type decision --owner NAME --desc TEXT --then WHAT "
        "--because TEXT"
    )
    for e in found:
        by: str = ", ".join(_named_by(state, e))
        print(f"- {e.id} {e.title}{f' (named by {by})' if by else ''}")


RESULT_STEPS: str = (
    "rk stage-result {sid} --file DRAFT stores it, then rk stage-result {sid} "
    "--verdicts FILE --who NAME stores the check by an agent that did not do the work"
)


def _file_lines(name: str, flag: str) -> list[str]:
    """The lines of a text file an agent wrote, stripped, without the empty ones."""
    try:
        text: str = Path(name).read_text(encoding="utf-8-sig")
    except OSError as err:
        raise LedgerError(f"{flag} {name}: {err.strerror}") from None
    except UnicodeDecodeError:
        raise LedgerError(f"{flag} {name}: not UTF-8 text") from None
    return [x.strip() for x in text.splitlines() if x.strip()]


def _record_state(state: dict[str, Entry], eid: str) -> str:
    """`T-5 done (ran the tests): title`: what the ledger says of a record now."""
    e: Entry | None = state.get(eid)
    if e is None:
        return f"{eid} unknown"
    more: str = proof(e)
    if e.status == "superseded":
        more = f"by {e.extra.get('superseded_by', '?')}"
    elif e.type == "decision" and e.status == "done":
        more = decision_state(state, e)
    return f"{eid} {shown_status(state, e)}{f' ({more})' if more else ''}: {e.title}"


def _no_record(state: dict[str, Entry], ids: list[str]) -> str:
    """Why no verdict makes a sentence with these `ids` supported, "" when one can."""
    gone: list[str] = [i for i in ids if i not in state]
    if gone:
        return f"{', '.join(gone)} {'does' if len(gone) == 1 else 'do'} not exist"
    return "" if ids else "no existing record at its end, as in (T-5, D-3)"


def _next_result(e: Entry, rest: str) -> str:
    """The next `rk stage-result` call for stage `e`, open or closed."""
    late: str = " --afterwards" if e.status == "done" else ""
    return f"rk stage-result {e.id}{late} {rest}"


def _say_result(state: dict[str, Entry], e: Entry) -> None:
    """The result of stage `e` with what the ledger says of each record: what the
    agent that checks it starts from."""
    said: list[tuple[str, list[str], str]] = sentences(e)
    s: str = "" if len(said) == 1 else "s"
    print(f"stored the result of {e.id}: {len(said)} sentence{s}, not checked")
    for k, (text, ids, _) in enumerate(said, 1):
        print(f"{k}. {text}")
        for i in ids:
            print(f"   {_record_state(state, i)}")
        if lack := _no_record(state, ids):
            print(f"   unsupported: {lack}; no verdict makes it supported")
    print(
        "next: an agent that did not do the work compares each sentence with its "
        "records and writes one line per sentence into a file: supported, too "
        "strong: WHY, or wrong: WHY; then "
        + _next_result(e, "--verdicts FILE --who NAME")
    )


def _draft_closed(repo: Path, e: Entry) -> bool:
    """The draft of stage `e` is older than its close: it stays as it is."""
    events: list[tuple[int, dict[str, object]]] = read_events(repo)
    upto: list[tuple[int, dict[str, object]]] = _until_close(events, e.id)
    return bool(upto and e.extra.get("result")) and not any(
        ev.get("id") == e.id and isinstance(f := ev.get("f"), dict) and f.get("result")
        for _, ev in events[len(upto):]
    )


def _say_verdicts(repo: Path, e: Entry) -> None:
    """Every sentence with its verdict and records: whoever checked sees when the
    verdicts went to another draft than the one that was read."""
    said: list[tuple[str, list[str], str]] = sentences(e)
    n: int = sum(1 for _, _, v in said if v == "supported")
    print(f"checked {e.id}: {n} of {len(said)} sentences supported")
    for k, (text, ids, v) in enumerate(said, 1):
        print(f"{k}. {text}: {v}" + (f" ({', '.join(ids)})" if ids else ""))
    if n < len(said) and _draft_closed(repo, e):
        print(
            "next: the draft is from before the close and stays; rk set "
            f"{e.id} --correction TEXT puts a line beside it"
        )
    elif n < len(said):
        print(f"next: correct the draft, then {_next_result(e, '--file DRAFT')}")


def _check_afterwards(repo: Path, e: Entry, a: argparse.Namespace) -> None:
    """What a closed stage still takes (T-508, D-644): what it lacks, in any order. A
    checked result, one from before the close, and a why, origin or turns that are
    there stay."""
    beside: str = f"rk set {e.id} --correction TEXT puts a line beside it"
    for flag, given, key in (
        ("--why", a.why is not None, "why"), ("--from", a.from_, "why_from"),
        ("--turns", a.turns, "turns"),
    ):
        if given and e.extra.get(key):
            raise LedgerError(f"{flag}: {e.id} has this already and keeps it; {beside}")
    if a.file is None and a.verdicts is None:
        return
    if not result_gap(e):
        raise LedgerError(f"the result of {e.id} is checked and stays; {beside}")
    if a.file is not None and _draft_closed(repo, e):
        raise LedgerError(f"the result of {e.id} is from before the close; {beside}")


def _cmd_stage_result(a: argparse.Namespace) -> int:
    """The result of a stage (T-508, D-637): the draft, the verdicts on it, the turning
    points; a closed stage takes them, and its why, with --afterwards."""
    repo: Path = _repo(a)
    who: str = _name(a.who, "--who")
    _check_stages_allowed(repo)
    late: str = (  # opened by an older kit
        "a stage that opened without a why takes it after the close (rk stage-result "
        f"{a.id} --afterwards --why TEXT --from D-n)"
    )
    if (a.why is not None or a.from_) and not a.afterwards:
        raise LedgerError(
            f"--why and --from: a stage gets them at stage-open and keeps them; {late}"
        )
    if a.file is None and a.verdicts is None and not (a.turns or a.why or a.from_):
        raise LedgerError(
            "stage-result needs --file DRAFT, --verdicts FILE or --turns ID[,ID...]"
        )
    draft: list[str] = [] if a.file is None else _file_lines(a.file, "--file")
    if a.file is not None and not draft:
        raise LedgerError(f"--file {a.file}: no sentence in it")
    if len(draft) > RESULT_MAX:
        raise LedgerError(
            f"--file {a.file}: {len(draft)} sentences; a result has at most "
            f"{RESULT_MAX}, one per line"
        )
    checks: list[str] = (
        [] if a.verdicts is None else _file_lines(a.verdicts, "--verdicts")
    )
    for k, line in enumerate(checks, 1):
        if not VERDICT_RE.fullmatch(line):
            raise LedgerError(
                f"--verdicts line {k}, {line!r}: want supported, too strong: WHY, or "
                "wrong: WHY"
            )
    made: list[str] = []

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        e: Entry = state[resolve(state, a.id, stage=True)]
        if e.status not in ("open", "done"):
            raise LedgerError(f"{e.id} is {e.status}: it has no result")
        if e.status == "done" and not a.afterwards:
            raise LedgerError(f"{e.id} is closed: --afterwards writes what it lacks")
        if e.status == "open" and a.afterwards:
            raise LedgerError(
                f"{e.id} is open: --afterwards is for a closed stage; {late}"
            )
        if a.afterwards:
            _check_afterwards(repo, e, a)  # under append's lock
        f: dict[str, object] = {}
        if a.why is not None:
            f.update(why=_one_line(a.why, "--why"), why_by="afterwards")
        if a.from_:
            ids: list[str] = _from_ids(state, a.from_, closed=e)
            f.update(why_from=", ".join(ids), links=_union(e.links, ids))
        if draft:
            f.update(result="\n".join(draft), result_by=who, result_check="",
                     check_by="")  # fmt: skip
            # its text, author and time: the same words on another computer may name
            # other entries, so they are another draft
            key: str = line_key(make_event(who, "set", e.id, f))
            f["result_key"] = key[:ON_HEX]
        if a.verdicts is not None:
            f.update(_verdict_fields(state, e, checks, who))
        if a.turns:
            turns: list[str] = _links(state, a.turns, "--turns")
            if not 0 < len(turns) <= TURNS_MAX:
                raise LedgerError(
                    f"--turns names {len(turns)} entries: want at least one and at "
                    f"most {TURNS_MAX}"
                )
            f["turns"] = ", ".join(turns)
        made.append(e.id)
        return [make_event(who, "set", e.id, f)]

    state: dict[str, Entry] = append(repo, build)
    e: Entry = state[made[0]]
    for key, given in (("why", a.why), ("why_from", a.from_), ("turns", a.turns)):
        if given:
            print(f"stored for {e.id}: {key}: {e.extra[key]}")
    if draft:
        _say_result(state, e)
    if a.verdicts is not None:
        _say_verdicts(repo, e)
    return 0


def _verdict_fields(
    state: dict[str, Entry], e: Entry, checks: list[str], who: str
) -> dict[str, object]:
    """--verdicts: one line per sentence of the result of `e`, not by its author. A
    sentence without a record, or with one that does not exist, is unsupported,
    whatever the check says."""
    said: list[tuple[str, list[str], str]] = sentences(e)
    n: int = len(said)
    if not n:
        raise LedgerError(f"--verdicts: {e.id} has no result yet (--file DRAFT)")
    if who.lower() == str(e.extra.get("result_by", "")).lower():
        raise LedgerError(
            f"--verdicts: {who} wrote the result of {e.id}; an agent that did not do "
            "the work checks it (--who NAME)"
        )
    if len(checks) != n:
        raise LedgerError(
            f"--verdicts: {len(checks)} line{'' if len(checks) == 1 else 's'} for "
            f"{n} sentence{'' if n == 1 else 's'}; want one line each"
        )
    bare: list[str] = [
        f"{k}. {text} ({lack})" for k, (text, ids, _) in enumerate(said, 1)
        if checks[k - 1] == "supported" and (lack := _no_record(state, ids))
    ]
    if bare:
        raise LedgerError(
            f"--verdicts: supported, but a record is missing: {'; '.join(bare)}; a new "
            "draft names the record or leaves the sentence out"
        )
    f: dict[str, object] = {
        "result_check": "\n".join(checks), "check_by": who,
        "check_key": e.extra.get("result_key", ""),
    }
    if e.extra.get("unchecked") and all(x == "supported" for x in checks):
        f["unchecked"] = ""  # closed without the check, which is there now
    return f


def _cmd_stage_close(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    local: bool = read_config(repo)["pm"] == "local"  # broken: refused, no write
    who: str = _name(a.who, "--who")
    unchecked: str = (
        "" if a.unchecked is None else _one_line(a.unchecked, "--unchecked")
    )
    a.ref = _check_refs(repo, a.ref)
    state: dict[str, Entry] = load(repo)
    st: Entry = state[resolve(state, a.id, stage=True)]
    folder: Path | None = _record_folder(repo, st)
    if (  # a closed stage without the record of its last close: write it only
        st.status == "done"
        and folder is not None
        and not _record_current(
            _file_text(folder / STAGE_RECORD), read_events(repo), st.id
        )
    ):
        print(f"{st.id} is already closed; no ledger line written")
        print(_write_stage_record(repo, st))
        return 0
    _stage_checks(repo, a.id, local)
    out: list[str] = []
    closed: list[str] = []

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        sid: str = resolve(state, a.id, stage=True)
        stage: Entry = state[sid]
        sign: str = a.sign_off or ""
        if sign and sign not in state and _matches(state, sign):
            sign = resolve(state, sign)  # a label; an unknown ref stays as given
        if stage.status != "open":  # the one reason: the rest would not apply
            raise LedgerError(
                f"stage-close {sid} refused: {sid} is {stage.status}, not open"
            )
        _stage_checks(repo, sid, local, hard_only=True)  # R5, DB-21: the lock's view
        problems: list[str] = []
        busy: list[Entry] = sorted(
            (
                e
                for e in state.values()
                if e.type == "task" and e.stage == sid and _is_open(e)
            ),
            key=lambda e: _num(e.id),
        )
        if busy:
            t: str = busy[0].id
            land: str = (
                "land the staged ones once merged (rk land T-<n>...), "
                if any(e.status == "staged" for e in busy) else ""
            )
            problems.append(
                ", ".join(f"{e.id} {e.status}" for e in busy)
                + f": {land}close, drop, shelve, re-stage (set {t} --stage S-<x>) or "
                f"defer them (add deferred ... --desc T --link {t}, then drop {t} "
                '--note "deferred as DF-<k>")'
            )
        events: list[tuple[int, dict[str, object]]] = read_events(repo)  # append's lock
        gap: str = result_gap(stage)  # T-508, D-639: before the sign-off on it
        way: str = RESULT_STEPS.format(sid=sid)
        stale: list[str] = [] if gap else changed_since_check(events, stage)
        if stale:
            gap = "has sentences whose records changed since the check: " + "; ".join(
                stale
            )
            way = f"check it again: rk stage-result {sid} --verdicts FILE --who NAME"
        if gap and not unchecked:
            problems.append(
                f"{sid} {gap} ({way}; --unchecked WHY closes without, and the stage "
                "then shows as not checked)"
            )
        elif unchecked and not gap:
            problems.append(f"the result of {sid} is checked: leave --unchecked out")
        problems += _sign_off_problems(
            state, sid, sign, _reopen_line(events, sid, sign)
        )
        if problems:
            raise LedgerError(f"stage-close {sid} refused: " + "; ".join(problems))
        f: dict[str, object] = {
            "status": "done",
            "note": _note_plus(stage.note, "closed"),  # no number: it could move
            "signed_off": ", ".join(
                _union(_ids_of(stage.extra.get("signed_off")), [sign])
            ),
            "links": _union(stage.links, [sign]),
        }
        if "reason" in stage.extra:  # a reopen's why must not stand beside done
            f["reason"] = "closed"
        if unchecked:
            f["unchecked"] = unchecked
        if stale:  # the check no longer holds: --afterwards takes a new one
            f.update(result_check="", check_by="")
        if a.ref:
            f["refs"] = _union(stage.refs, a.ref)
        out.append(f"closed {sid}: sign-off {sign}")
        closed.append(sid)
        ev: dict[str, object] = make_event(who, "set", sid, f)
        ev["rules"] = rule_stamps(repo)
        return [ev]

    state = append(repo, build)
    print(out[0])
    print(_write_stage_record(repo, state[closed[0]]))
    _say_candidates(repo, state, closed[0])
    return 0


# ---- doctor -----------------------------------------------------------------

Finding = tuple[bool, str, str]  # (hard, group, one line)
G_PARSE: str = "ledger does not parse"
G_REF: str = "missing ref"
G_FOLDER: str = "missing stage folder"
G_HEAD: str = "ledger not append-only against HEAD"
G_IGNORED: str = (
    "ref in a git-ignored or waste folder (move the file to the stage's "
    "notes/team/ or pm/logs/team/, then rk reref)"
)
G_UNCOMMITTED: str = "done stage not in HEAD (the user commits it)"
G_NOSTAGE: str = (
    "entry without stage, made while one or more stages were open (set ID "
    "--stage S-n)"
)
G_LATE: str = (
    "entry without stage, made while no stage was open, after one closed "
    "(set ID --stage S-n; an open task only into an open stage)"
)
G_RUNNING: str = (
    f"task running over {RUNNING_MAX_H} h (close, drop or shelve it, or set ID "
    "--note why)"
)
G_IMPORTED: str = (
    "missing refs of imported entries (rk set ID --ref-drop PATH, or rk reref "
    "after a move)"
)
G_SOURCES: str = (
    "imported entries whose source file is gone (where the row came from, kept "
    "as history; nothing to fix, rk search --source finds them)"
)
G_CLAIM_IGNORED: str = (
    "claim line on a stage that is not open, ignored (harmless after a union "
    "merge that put it behind the stage's close; otherwise a damaged line)"
)
G_ON: str = (
    "line whose `on` is the key of no entry (it counts for the number it names; a "
    "damaged line, or the entry's first line is gone)"
)
G_GUESS: str = (
    "line of an older kit that does not say which of two entries it means (rk goes by "
    "its session, else by the order; nothing to do when it is right)"
)
G_COPY: str = "second ledger file in pm/ (rk deletes none; one without use can go)"
G_GONE: str = (
    "ledger lines this computer wrote are gone (another version of the file took its "
    "place; put an older one from the cloud service beside it, as pm/ledger-old.jsonl: "
    "rk joins it)"
)
G_HALF: str = (
    "text with a character that is not valid UTF-8, shown as ? (an older kit took it; "
    "give the text again)"
)
HALF_FIX: dict[str, str] = {  # field -> the option of rk set that replaces it
    "title": "--title TEXT", "note": "--note-replace TEXT", "desc": "--desc TEXT",
    "because": "--because TEXT", "rejected": "--rejected TEXT",
    "refs": "--ref-drop PATH",
}
G_WASTE_GONE: str = (
    "ref into the waste folder, file gone (rk set ID --ref-drop PATH)"
)
G_IGNORED_GONE: str = (
    "ref to a git-ignored file that is not here (a clone has none; lost if this "
    "is the main checkout: git keeps no copy; if gone for good: rk set ID "
    "--ref-drop PATH)"
)
G_FOLDER_EMPTY: str = (
    "stage folder not here, and git has no file of it (a clone has no empty "
    "folders; mkdir it when work starts)"
)
G_OUTSIDE: str = (
    "ref outside the repo or absolute (breaks in a clone: rk set ID --ref-drop "
    "PATH --ref <repo-relative path>, or rk reref)"
)
G_STATUS_WORD: str = (
    "imported entry titled with a status word, the old system's state (rk set "
    "ID --title TEXT; the entry's own status is the real one)"
)
G_DONE_OPEN: str = (
    "done entry whose title starts with 'open:' or 'OPEN ' (rk set ID --title TEXT)"
)
STATUS_WORD_RE: re.Pattern[str] = re.compile(r"^(open|done|todo)[:\s]", re.I)
# "open access check" is a title; "OPEN: ..." / "OPEN ..." is a status
DONE_OPEN_RE: re.Pattern[str] = re.compile(r"^(?:(?i:open):|OPEN\s)")
G_DECISIONS: str = "decisions of the stage not owned by user (for the sign-off)"
G_HOOK: str = "commits of this clone get no Task: line by themselves"
_CONFIG_REL: str = "pm/config.json"
_G_CONFIG: str = f"{_CONFIG_REL} does not parse"
_LOCAL_NOTICE: str = f"pm: local only ({_CONFIG_REL}): git checks on pm/ skipped"


def read_config(repo: Path) -> dict[str, object]:
    """The object of pm/config.json with `pm` always set ("tracked" without the
    file or key); a linked worktree without the file reads its main checkout's
    (`_main_checkout`). The only reader of the file; no git, no write."""
    try:
        raw: bytes = (repo / _CONFIG_REL).read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        main: Path = _main_checkout(repo)
        if main == repo:
            return {"pm": "tracked"}
        try:
            return read_config(main)
        except LedgerError as e:  # name the file read: the main checkout's (DB-68)
            msg: str = str(e).removeprefix(_CONFIG_REL)
            raise LedgerError(f"{main / _CONFIG_REL}{msg}") from None
    except OSError:  # a folder, no permission: as unreadable JSON
        raw = b""
    try:
        obj: object = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):  # not UTF-8, not JSON, nested too deep
        obj = None
    if not isinstance(obj, dict):
        raise LedgerError(f"{_CONFIG_REL}: not a JSON object")
    cfg: dict[str, object] = obj
    cfg.setdefault("pm", "tracked")
    if cfg["pm"] not in ("local", "tracked"):
        raise LedgerError(f'{_CONFIG_REL}: "pm" must be "local" or "tracked"')
    base: object = cfg.get("base", "main")  # the branch rk staged/land diff against
    if not (isinstance(base, str) and GITNAME_RE.match(base)):
        raise LedgerError(f'{_CONFIG_REL}: "base" must be a branch name')
    return cfg


def sandbox_off(start: Path) -> bool:
    """D-692: pm/config.json of the repo around `start` says "sandbox": "off". Always
    the main checkout's file, never the copy in a linked worktree, which its teammate
    can write. No repo, no main checkout with a ledger, a .git file that names no
    folder, a broken file or any other value: False (rk run sandboxes, the
    teammate-line rule holds)."""
    try:
        repo: Path = find_repo(start)
        git: Path = repo / ".git"
        if git.is_file():
            text: str = git.read_text(encoding="utf-8", errors="replace")
            gitdir: Path = repo / text.partition("gitdir:")[2].strip()
            if gitdir.parent.name == "worktrees" or not gitdir.is_dir():
                return False  # its main checkout has no ledger (_main_checkout)
        return read_config(repo).get("sandbox") == "off"
    except (LedgerError, OSError):
        return False


def _under_pm(ref: str) -> bool:
    """`ref` lies under pm/ (design I7)."""
    p: str = posixpath.normpath(ref)
    return p == "pm" or p.startswith("pm/")


def _git(
    repo: Path, args: list[str], stdin: bytes = b""
) -> subprocess.CompletedProcess[bytes] | None:
    """A read-only git command run in `repo`; None when git cannot run."""
    if args[0] not in GIT_READ:
        raise ValueError(f"git {args[0]}: not a read-only command")
    return _git_run(repo, args, stdin)


def _git_teardown(
    repo: Path, args: list[str]
) -> subprocess.CompletedProcess[bytes] | None:
    """One of the git forms rk teardown runs beyond GIT_READ (arch2-r1 I1):
    `worktree list --porcelain -z` (without -z on a git older than 2.36, DB-203),
    `worktree remove <path>` (never --force), `branch -D <name>` (only after R2,
    D-337); anything else raises."""
    ok: bool = args in (
        ["worktree", "list", "--porcelain", "-z"], ["worktree", "list", "--porcelain"]
    ) or (
        len(args) == 3 and args[:2] == ["worktree", "remove"]
        and os.path.isabs(args[2])
    ) or (
        len(args) == 3 and args[:2] == ["branch", "-D"]
        and bool(GITNAME_RE.match(args[2]))
    )
    if not ok:
        raise ValueError(f"git {' '.join(args)}: not a teardown command")
    return _git_run(repo, args)


def _git_run(
    repo: Path, args: list[str], stdin: bytes = b""
) -> subprocess.CompletedProcess[bytes] | None:
    """git `args` in `repo` (callers check them: _git, _git_teardown); None when
    git cannot run."""
    exe: str | None = shutil.which("git")
    if exe is None:
        return None
    env: dict[str, str] = {  # no index write; this repo, not an inherited GIT_DIR
        **{k: v for k, v in os.environ.items() if k not in GIT_LOCAL_ENV},
        "GIT_OPTIONAL_LOCKS": "0",
        # git's own check before `worktree remove` obeys this setting of the user, and
        # with "no" it deletes files that were never committed (git < 2.31: not read)
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "status.showUntrackedFiles",
        "GIT_CONFIG_VALUE_0": "normal",
    }
    try:
        return subprocess.run(
            [exe, "-C", str(repo), *args],
            input=stdin, capture_output=True, env=env, timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _git_skip(repo: Path) -> str:
    """Why the git checks are skipped; '' when git works in `repo`."""
    if shutil.which("git") is None:
        return "git: no git binary; git checks skipped"
    r: subprocess.CompletedProcess[bytes] | None = _git(
        repo, ["ls-files", "--", LEDGER_REL]
    )
    if r is None or r.returncode != 0:
        return "git: not a git repo; git checks skipped"
    return ""


def git_exclude_file(repo: Path) -> Path | None:
    """Absolute path of git's exclude file for `repo` (a linked worktree: the
    main checkout's); None when git cannot run or `repo` is in no git repo."""
    r: subprocess.CompletedProcess[bytes] | None = _git(
        repo, ["rev-parse", "--git-path", "info/exclude"]
    )
    out: bytes = r.stdout.rstrip(b"\n") if r is not None and r.returncode == 0 else b""
    return (repo / os.fsdecode(out)).resolve() if out else None


def git_prefix(repo: Path) -> str | None:
    """`repo` below the git top level with a trailing slash ("" at the top
    level); None when git cannot run or `repo` is in no git repo."""
    r: subprocess.CompletedProcess[bytes] | None = _git(
        repo, ["rev-parse", "--show-prefix"]
    )
    if r is None or r.returncode != 0:
        return None
    return os.fsdecode(r.stdout.removesuffix(b"\n"))


def git_tracked(repo: Path, rel: str) -> bool:
    """git has a file at or under `rel` in `repo`; False when git cannot run."""
    r: subprocess.CompletedProcess[bytes] | None = _git(repo, ["ls-files", "--", rel])
    return r is not None and r.returncode == 0 and bool(r.stdout)


def _warn_uncommitted(repo: Path, e: Entry) -> None:
    """Close with uncommitted `--ref` files (DB-78): a stderr warning that names
    them and `rk staged`. Reads git only (`status`); silent outside a git repo
    or when git cannot run. Local-only: refs under pm/ are in no git, skipped."""
    try:
        local: bool = read_config(repo)["pm"] == "local"
    except LedgerError:  # a broken config was refused before the write
        local = False
    refs: list[str] = [
        r for r in e.refs
        if _is_path(r) and not _outside(r) and not (local and _under_pm(r))
    ]
    res: subprocess.CompletedProcess[bytes] | None = None
    if refs:
        res = _git(
            repo,
            ["status", "--porcelain", "--untracked-files=normal", "-z", "--no-renames",
             "--", *refs],
        )
    if res is None or res.returncode != 0:
        return
    raw: list[bytes] = [x[3:] for x in res.stdout.split(b"\0") if x[3:]]
    if raw:
        pre: str = git_prefix(repo) or ""  # porcelain paths start at the git top
        names: list[str] = [os.fsdecode(x).removeprefix(pre) for x in raw]
        print(
            f"warning: {e.id} is closed, but its refs are not committed: "
            f"{', '.join(names)}; work on a branch that has not landed: "
            f"rk reopen {e.id}, then rk staged {e.id}, and rk land when it lands",
            file=sys.stderr,
        )


def _diff_tokens(raw: bytes) -> list[str]:
    """NUL-separated `git ... -z` output as text tokens (a leading newline of a
    `git show` record dropped)."""
    return [os.fsdecode(t).lstrip("\n") for t in raw.split(b"\0")]


def _parse_diff(
    name_status: bytes, numstat: bytes, commit: str
) -> list[dict[str, object]]:
    """Files of one `git diff|show --name-status -M -z` and `--numstat -M -z`
    pair, as {path, old, status, add, del, commit}. A binary file has add = del
    = -1; a status other than A/M/D/R (type change, copy) reads as M (A for a
    copy)."""
    counts: dict[str, tuple[int, int]] = {}
    tok: list[str] = _diff_tokens(numstat)
    i: int = 0
    while i < len(tok):
        parts: list[str] = tok[i].split("\t", 2)
        if len(parts) < 3:
            i += 1
            continue
        add, dele, p = parts
        if p == "" and i + 2 < len(tok):  # a rename: the paths follow
            p = tok[i + 2]
            i += 2
        counts[p] = (-1, -1) if add == "-" else (int(add), int(dele))
        i += 1
    out: list[dict[str, object]] = []
    tok = _diff_tokens(name_status)
    i = 0
    while i < len(tok):
        st: str = tok[i]
        if not st:
            i += 1
            continue
        old: str = ""
        if st[0] in "RC" and i + 2 < len(tok):
            old, path = tok[i + 1], tok[i + 2]
            i += 3
        elif i + 1 < len(tok):
            path = tok[i + 1]
            i += 2
        else:
            break
        letter: str = "R" if st[0] == "R" else "A" if st[0] in "AC" else (
            "D" if st[0] == "D" else "M"
        )
        add_n, del_n = counts.get(path, (0, 0))
        out.append({
            "path": path, "old": old if letter == "R" else "", "status": letter,
            "add": add_n, "del": del_n, "commit": commit,
        })
    return out


def _git_ok(
    repo: Path, args: list[str]
) -> subprocess.CompletedProcess[bytes] | None:
    """`_git` result when git ran and exited 0 with output, else None."""
    res: subprocess.CompletedProcess[bytes] | None = _git(repo, args)
    return res if res is not None and res.returncode == 0 and res.stdout else None


def _short(repo: Path, rev: str) -> str:
    """The short hash of commit `rev`, '' when git cannot say or `rev` names a
    blob, tree or tag, not a commit (`^{commit}`: a tag hash is not a commit)."""
    res: subprocess.CompletedProcess[bytes] | None = _git_ok(
        repo, ["rev-parse", "--verify", "--quiet", "--short", f"{rev}^{{commit}}"]
    )
    return res.stdout.decode(errors="replace").split()[0] if res else ""


def _no_commit(repo: Path, h: str) -> str:
    """Why `h` (hex digits) names no commit."""
    r: subprocess.CompletedProcess[bytes] | None = _git_ok(
        repo, ["rev-parse", f"--disambiguate={h}"]
    )
    if r and sum(bool(_short(repo, x)) for x in r.stdout.decode().split()) > 1:
        return "names several commits, give more digits"
    return "no such commit in this repo (a blob or tree hash is no commit)"


def _trace_commits(
    repo: Path, hashes: list[str], known: Iterable[str] = ()
) -> tuple[list[dict[str, object]], list[str]]:
    """(files, short hashes) of `--commit HASH`...: each commit's files, each commit
    once, under the hash it has among those `known` already (git shows more digits as
    a repo grows). A hash git does not know is refused; without git nothing is
    stored."""
    files: list[dict[str, object]] = []
    shorts: list[str] = []
    for h in hashes:
        if not HASH_RE.match(h):
            raise LedgerError(f"--commit {h}: want a commit hash (4 to 40 hex digits)")
        if _git_skip(repo):
            return [], []
        sh: str = _short(repo, h)
        if not sh:
            raise LedgerError(f"--commit {h}: {_no_commit(repo, h)}")
        name: str = next(
            (c for c in known if c.startswith(sh) or sh.startswith(c)), sh
        )
        if name in shorts:
            continue
        # --relative: paths as refs are, below the git top; a merge commit is
        # diffed against its first parent (what it brought into the base)
        opts: list[str] = ["--format=", "--diff-merges=first-parent", "--relative",
                           "-M", "-z"]
        ns: subprocess.CompletedProcess[bytes] | None = _git_ok(
            repo, ["show", "--name-status", *opts, sh, "--"]
        )
        nu: subprocess.CompletedProcess[bytes] | None = _git(
            repo, ["show", "--numstat", *opts, sh, "--"]
        )
        shorts.append(name)
        got: list[dict[str, object]] = []
        if ns is not None and nu is not None and nu.returncode == 0:
            got = _parse_diff(ns.stdout, nu.stdout, name)
        if not got:
            print(
                f"warning: commit {sh} changes no files here (an empty commit, "
                "or a path outside this repo): no files stored for it",
                file=sys.stderr,
            )
        files += got
    return files, shorts


def _task_branch(repo: Path, state: dict[str, Entry], e: Entry) -> str:
    """The branch of `e`: the recorded one, else t/<id> or t/<a number it had before>
    that exists and is not another entry's (trail.py `branch_of`); "" for none. One that
    may be of another entry too is not taken: a stderr warning says what to do."""
    if e.branch or not LOAD:
        return e.branch or f"t/{e.id}"
    for n in (e.id, *numbers_before(e)):
        br: str = f"t/{n}"
        if not _short(repo, f"refs/heads/{br}"):
            continue
        may: list[str] = LOAD[0]("rk_trail", "trail.py").branch_of(repo, state, br)
        if may == [e.id]:
            return br
        if e.id in may:
            new: str = f"t/{e.id}-a" if n == e.id else f"t/{e.id}"
            print(
                f"warning: branch {br} may be of {' or '.join(may)} (both were {n}), "
                f"nothing is recorded from it: git branch -m {br} {new}, or a line "
                f"Task: {e.id} in its commits, says that it is of {e.id}",
                file=sys.stderr,
            )
    return ""


def _warn_unmerged(repo: Path, state: dict[str, Entry], e: Entry) -> None:
    """close without --commit, after the write: a stderr warning when the
    entry's branch (the recorded one, else t/<id>) exists and has commits that
    are not on the base, since close reads no branch: rk staged does; a note
    when it has none and the entry records no files (merged: --commit records
    them, DB-101). Silent otherwise."""
    try:
        bs: str = str(read_config(repo).get("base", "main"))
    except LedgerError:
        return
    br: str = "" if _git_skip(repo) else _task_branch(repo, state, e)
    if not br or _git_ok(
        repo, ["rev-parse", "--verify", "--quiet", f"refs/heads/{br}"]
    ) is None:
        return
    res: subprocess.CompletedProcess[bytes] | None = _git(
        repo, ["show", "-s", "--format=%h", f"{bs}..{br}", "--"]
    )
    if res is None or res.returncode != 0:
        return
    n: int = len(res.stdout.split())
    if n:
        print(
            f"warning: branch {br} has {n} commit{'s' if n > 1 else ''} that "
            f"{'are' if n > 1 else 'is'} not on {bs}, and close records no files "
            f"from it: rk reopen {e.id}, then rk staged {e.id} (it records "
            f"them); once merged, rk set {e.id} --commit <merge commit> records "
            "them too",
            file=sys.stderr,
        )
    elif not e.files:  # T-422: one command records them, no reopen and close
        print(
            f"note: branch {br} has no commits beyond {bs} and {e.id} records no "
            f"files: if its work is merged, rk set {e.id} --commit <commit> "
            "(repeat it for each commit) records them",
            file=sys.stderr,
        )


def _trace_branch(
    repo: Path, state: dict[str, Entry], e: Entry, branch: str | None,
    base: str | None, staging: bool = False,
) -> dict[str, Any]:
    """Fields (files, branch, commits) from `<base>...<branch>` for entry `e`:
    branch = the argument, else that of `_task_branch`; base = the argument, else
    pm/config.json `base`, else main. {} when there is no git or no such branch; a
    stderr note when the branch is there but the diff fails."""
    br: str = branch or ("" if _git_skip(repo) else _task_branch(repo, state, e))
    if not br:
        return {}
    if not GITNAME_RE.match(br):
        raise LedgerError(f"--branch {br}: not a branch name")
    if base is not None and not GITNAME_RE.match(base):
        raise LedgerError(f"--base {base}: not a branch name")
    if _git_skip(repo) or _git_ok(
        repo, ["rev-parse", "--verify", "--quiet", f"refs/heads/{br}"]
    ) is None:
        return {}
    bs: str = base or str(read_config(repo).get("base", "main"))
    rng: str = f"{bs}...{br}"
    res: list[subprocess.CompletedProcess[bytes] | None] = [
        _git(repo, ["diff", "--name-status", "--relative", "-M", "-z", rng, "--"]),
        _git(repo, ["diff", "--numstat", "--relative", "-M", "-z", rng, "--"]),
        _git(repo, ["show", "-s", "--format=%h", f"{bs}..{br}", "--"]),
    ]
    if any(r is None or r.returncode != 0 for r in res):
        print(
            f"note: no files recorded for {e.id}: git cannot diff {rng} (is "
            f"'{bs}' the base branch? set it with --base or pm/config.json "
            '{"base": "..."})',
            file=sys.stderr,
        )
        return {"branch": br} if br != e.branch else {}
    ns, nu, sh = res
    assert ns is not None and nu is not None and sh is not None
    files: list[dict[str, object]] = _parse_diff(ns.stdout, nu.stdout, "")
    shorts: list[str] = sh.stdout.decode(errors="replace").split()[::-1]  # oldest first
    f: dict[str, object] = {"branch": br} if br != e.branch else {}
    if files or shorts:  # a merged branch diffs empty: keep what was recorded
        f.update({"files": files, "commits": shorts})
    elif staging and not e.files:  # the worker forgot to commit, most likely
        print(
            f"note: branch {br} has no commits beyond {bs}: no files recorded for "
            f"{e.id} (is the work committed there?)",
            file=sys.stderr,
        )
    return f


def _warn_reused(
    state: dict[str, Entry], e: Entry, trace: dict[str, object]
) -> None:
    """stderr warning when the branch of `trace` is on another entry (a commit may
    name several tasks: S-11)."""
    br: object = trace.get("branch")
    for x in state.values():
        if br and x.id != e.id and x.branch == br:
            print(
                f"warning: branch {br} is already recorded on {x.id}: two entries "
                "share one piece of work",
                file=sys.stderr,
            )


def trace_fields(
    repo: Path, state: dict[str, Entry], e: Entry, a: argparse.Namespace
) -> dict[str, object]:
    """Event fields for the files of `e` from the options of close, staged or
    land (`--commit` repeated; `--branch`, `--base` on staged and land); without
    --commit also the commits whose Task: line names `e` (trail.py). A commit given by
    --commit leaves its change too (trail.py `changes`). Reads git only; {} when there
    is nothing to record."""
    given: list[str] = getattr(a, "commit", None) or []
    hashes: list[str] = given
    f: dict[str, Any] = {}
    files: list[dict[str, object]] = e.files
    commits: list[str] = e.commits
    again: list[str] = []
    if not hashes and a.cmd in ("staged", "land"):
        f = _trace_branch(
            repo, state, e, getattr(a, "branch", None), getattr(a, "base", None),
            a.cmd == "staged",
        )
        if "commits" in f:
            files, commits = f["files"], f["commits"]
            if LOAD:  # what was settled by hand is not on the branch, and stays
                kept: list[str] = LOAD[0]("rk_trail", "trail.py").given(
                    repo, e, commits, getattr(a, "base", None)
                )
                # its files are read again below: the last trace of the branch may have
                # stored them as its own; a commit gone from git leaves what is stored
                again = [h for h in kept if _short(repo, h)]
                gone: list[str] = [h for h in kept if h not in again]
                here: set[object] = {x["path"] for x in files}
                files = [*files, *(
                    x for x in e.files if x["commit"] in gone and x["path"] not in here
                )]
                commits = _union(commits, gone)
                f.update(files=files, commits=commits)
    if not hashes and LOAD:  # close: _warn_unmerged after the write
        known: list[str] = [*commits, *again]
        left: list[str] = []
        hashes = [*again, *(
            h for h in LOAD[0]("rk_trail", "trail.py").commits_of(
                repo, e.id, a.cmd == "staged", not known, left
            ) if not any(h.startswith(c) or c.startswith(h) for c in known)
        )]
        for line in left:
            print(f"warning: {line}", file=sys.stderr)
    if hashes:
        new: tuple[list[dict[str, object]], list[str]] = _trace_commits(
            repo, hashes, commits
        )
        if new[1]:  # more commits join those already recorded
            keep: list[dict[str, object]] = [
                x for x in files if x["commit"] not in new[1]
            ]
            traced: set[object] = {x["path"] for x in keep if not x["commit"]}
            fresh: list[dict[str, object]] = [  # the branch trace has the file
                x for x in new[0] if x["path"] not in traced
            ]
            f.update({"files": [*keep, *fresh], "commits": _union(commits, new[1])})
            if given and LOAD:
                f.update(LOAD[0]("rk_trail", "trail.py").changes(
                    repo, new[1], str(e.extra.get("changes", ""))
                ))
    if f:
        _warn_reused(state, e, f)
    return f


def _same_commit(a: str, b: str) -> bool:
    """Two short forms of one hash: git shows more digits as a repo grows."""
    return a.startswith(b) or b.startswith(a)


def _drop_fields(repo: Path, e: Entry, given: list[str]) -> dict[str, object]:
    """Event fields that take the commits `given` (hashes or their starts) out of `e`,
    with their files and fingerprints (`changes`). Git need not have them any more.
    A later rk staged, land or close may find one again: on the branch, or by a Task:
    line on the base."""
    out: list[str] = []
    unknown: list[str] = []
    for h in given:
        if not HASH_RE.match(h):
            raise LedgerError(
                f"--commit-drop {h}: want a commit hash (4 to 40 hex digits)"
            )
        hits: list[str] = [c for c in e.commits if _same_commit(c, h.lower())]
        if not all(_same_commit(hits[0], c) for c in hits):
            raise LedgerError(
                f"--commit-drop {h}: names several commits of {e.id} "
                f"({', '.join(hits)}), give more digits"
            )
        out += hits
        unknown += [h] * (not hits)
    if unknown:
        raise LedgerError(
            f"--commit-drop {', '.join(unknown)}: not a commit of {e.id} "
            f"(commits: {', '.join(e.commits) or 'none'})"
        )
    f: dict[str, object] = {
        "commits": [c for c in e.commits if c not in out],
        "files": _files_without(repo, e, out),
    }
    marks: list[str] = [x for x in str(e.extra.get("changes", "")).split(", ") if x]
    left: list[str] = [
        x for x in marks if not any(_same_commit(x.partition(":")[0], c) for c in out)
    ]
    return {**f, "changes": ", ".join(left)} if left != marks else f


def _files_without(repo: Path, e: Entry, out: list[str]) -> list[dict[str, object]]:
    """The files of `e` without what its commits `out` did. A row without a commit is of
    the whole branch (rk staged): then the files of all other commits are read again.
    When git no longer has one of these, the branch's rows stay, and stderr says so."""
    files: list[dict[str, object]] = [x for x in e.files if x["commit"] not in out]
    own: set[object] = {x["commit"] for x in e.files}
    if "" not in own or own.issuperset(out):
        return files
    kept: list[str] = [c for c in e.commits if c not in out]
    here: list[str] = [c for c in kept if _short(repo, c)]
    lost: list[str] = [c for c in kept if c not in here and c not in own]
    if lost:
        print(
            f"warning: git does not have {', '.join(lost)}: the files that {e.id} has "
            f"from its branch stay, with what {', '.join(out)} did in them",
            file=sys.stderr,
        )
        return files
    rows: list[dict[str, object]] = _trace_commits(repo, here, here)[0]
    merges: set[str] = {c for c in here if _short(repo, f"{c}^2")}
    # a merge brought in what the other commits did (no file twice), or the base with
    # the files of other tasks (in no row of the entry so far)
    single: set[object] = {x["path"] for x in rows if x["commit"] not in merges}
    merged: set[object] = {
        x["path"] for x in files if not x["commit"] or x["commit"] in merges
    } - single
    return [
        *(x for x in files if x["commit"] and x["commit"] not in here),
        *(x for x in rows if x["commit"] not in merges or x["path"] in merged),
    ]


def _head_lines(repo: Path, raw: bytes) -> tuple[int, int | None]:
    """(ledger lines that are in HEAD, first line that differs from HEAD or None).

    A ledger not in HEAD counts as 0 lines committed. git on Windows may write \\r\\n
    into the checkout: that is no difference."""
    r: subprocess.CompletedProcess[bytes] | None = _git(
        repo, ["show", f"HEAD:./{LEDGER_REL}"]
    )
    head: bytes = r.stdout if r is not None and r.returncode == 0 else b""
    head, raw = head.replace(b"\r\n", b"\n"), raw.replace(b"\r\n", b"\n")
    tail: bytes = raw[len(head):len(head) + 1]
    if raw.startswith(head) and (not head or head.endswith(b"\n") or tail in b"\n"):
        return head.count(b"\n") + (0 if head.endswith(b"\n") or not head else 1), None
    hl: list[bytes] = head.split(b"\n")
    cl: list[bytes] = raw.split(b"\n")
    same: int = next(
        (i for i, (x, y) in enumerate(zip(hl, cl)) if x != y), min(len(hl), len(cl))
    )
    return same, same + 1


def _close_line(events: list[tuple[int, dict[str, object]]], sid: str) -> int | None:
    """Line of the event that made stage `sid` done (None while it is not)."""
    line: int | None = None
    for n, ev in events:
        f: object = ev.get("f")
        if ev.get("id") == sid and isinstance(f, dict) and "status" in f:
            line = n if f["status"] == "done" else None
    return line


def _until_close(
    events: list[tuple[int, dict[str, object]]], sid: str
) -> list[tuple[int, dict[str, object]]]:
    """The lines up to the one that closed stage `sid`, their last one; [] while it is
    not closed."""
    end: int | None = _close_line(events, sid)
    k: int = next((k for k, (n, _) in enumerate(events, 1) if n == end), 0)
    return events[:k]


def _stage_spans(
    events: list[tuple[int, dict[str, object]]], sids: set[str]
) -> dict[str, list[tuple[int, int | None]]]:
    """For each stage in `sids`: (open line, close line or None) of each time it
    was open, from its add or a reopen to the next close."""
    out: dict[str, list[tuple[int, int | None]]] = {s: [] for s in sids}
    for n, ev in events:
        f: object = ev.get("f")
        sp: list[tuple[int, int | None]] | None = out.get(str(ev.get("id")))
        if sp is None or not isinstance(f, dict):
            continue
        if f.get("status") == "open" and (not sp or sp[-1][1] is not None):
            sp.append((n, None))
        elif f.get("status") == "done" and sp and sp[-1][1] is None:
            sp[-1] = (sp[-1][0], n)
    return out


def _with_add_span(
    found: list[tuple[int, int | None]], add: int
) -> list[tuple[int, int | None]]:
    """A stage's spans as its record and doctor count them: `found` (from
    `_stage_spans`), and for a stage added not open (imported done) its add line
    as span 0, closed on that line, so a later reopen counts as one."""
    return found if found and found[0][0] == add else [(add, add), *found]


def _record_spans(
    events: list[tuple[int, dict[str, object]]], sid: str, add: int
) -> list[tuple[int, int | None]]:
    """A stage's spans as its record counts them: a stage added planned starts
    at its stage-open (the planned add is no close, the open no reopen); any
    other stage as `_with_add_span`."""
    found: list[tuple[int, int | None]] = _stage_spans(events, {sid})[sid]
    f: object = dict(events)[add].get("f")
    if isinstance(f, dict) and f.get("status") == "planned":
        return found
    return _with_add_span(found, add)


def _ignored(repo: Path, refs: list[str]) -> set[str]:
    """Those of `refs` git ignores (`check-ignore`; works for missing files too;
    tracked files are never ignored). Empty set when git cannot tell."""
    paths: list[str] = list(dict.fromkeys(refs))
    if not paths:
        return set()
    res: subprocess.CompletedProcess[bytes] | None = _git(
        repo, ["check-ignore", "--stdin", "-z"], "\0".join(paths).encode() + b"\0"
    )
    if res is None or res.returncode not in (0, 1):  # 1: none ignored
        return set()
    return set(res.stdout.decode(errors="replace").split("\0")) - {""}


def _waste(ref: str) -> bool:
    return (posixpath.normpath(ref) + "/").startswith(WASTE_DIRS)


def _ignored_claims(
    events: list[tuple[int, dict[str, object]]],
) -> list[tuple[int, str]]:
    """(ledger line, stage id) of each claim line the fold ignores (the stage is
    not open when the line comes). `events` must fold."""
    state: dict[str, Entry] = {}
    out: list[tuple[int, str]] = []
    for n, ev in _by_time(events):
        e: Entry | None = state.get(str(ev.get("id")))
        if ev.get("ev") == "claim" and e is not None and e.status != "open":
            out.append((n, e.id))
        _fold([(n, ev)], state)
    return out


def _findings(
    repo: Path,
    raw: bytes,
    events: list[tuple[int, dict[str, object]]],
    state: dict[str, Entry],
    only: str | None,
    ledger_wide: bool,
    local: bool = False,
) -> tuple[list[Finding], list[str]]:
    """(findings, notes) for the whole ledger, or for stage `only` and its entries.

    `ledger_wide`: also the checks that are not about one stage (ledger against
    HEAD, rule stamps). `local`: pm/ is local only (design R5, R6): no git check
    on a path under pm/; a missing ref there or stage folder is HARD; nothing
    against HEAD. Read-only: writes nothing, git read-only commands only."""
    out: list[Finding] = []
    skip: str = _git_skip(repo)
    notes: list[str] = [_LOCAL_NOTICE] * local + ([skip] if skip else [])
    entries: list[Entry] = sorted(
        (e for e in state.values() if only is None or only in (e.id, e.stage)),
        key=lambda e: e.lines[0],
    )
    at: dict[int, int] = {n: k for k, (n, _) in enumerate(events, 1)}  # by time
    spans: dict[str, list[tuple[int, int | None]]] = {  # as in the record, all
        sid: _with_add_span(sp, at[state[sid].lines[0]])
        for sid, sp in _stage_spans(
            [(at[n], ev) for n, ev in events],
            {x.id for x in state.values() if x.type == "stage"},
        ).items()
    }
    # folder and not-in-HEAD checks (scope unchanged): an imported stage only
    # once it was reopened here (a span that does not start at its import line);
    # not a dropped stage: its folder goes to pm/waste
    stages: list[Entry] = [
        e for e in entries
        if e.type == "stage"
        and e.status != "dropped"
        and (not _imported(e) or any(lo != at[e.lines[0]] for lo, _ in spans[e.id]))
    ]
    present: list[tuple[str, str]] = []  # (id, ref) of refs that exist
    imp: list[tuple[str, str]] = []
    gone: list[tuple[str, str]] = []  # missing, not imported, not in waste
    for e in entries:
        own: str = _stage_dir(e) if e.type == "stage" else ""
        for r in e.refs:
            if not _is_path(r) or r == own:  # own folder: the folder check
                continue
            if _outside(r):  # absolute or ../: breaks in a clone, never checked
                out.append((False, G_OUTSIDE, _clip(f"{e.id} {r}", TITLE_MAX)))
            elif _there(repo / r):
                present.append((e.id, r))
            elif _imported(e):
                imp.append((e.id, r))
            elif _waste(r):  # an older kit put reports there; the user empties it
                out.append((False, G_WASTE_GONE, _clip(f"{e.id} {r}", TITLE_MAX)))
            else:
                gone.append((e.id, r))
    # a clone has no git-ignored files: such a missing ref is no damage; a
    # local pm/ is in no clone, so a missing ref there is (D-67)
    def local_pm(r: str) -> bool:
        return local and _under_pm(r)

    ign: set[str] = set() if skip else _ignored(
        repo, [r for _, r in gone if not local_pm(r)]
    )
    for i, r in gone:
        txt: str = _clip(f"{i} {r}", TITLE_MAX)
        if local_pm(r):
            out.append((True, G_REF, txt))
        elif r in ign or KIT_IGNORED_RE.match(posixpath.normpath(r)):
            out.append((False, G_IGNORED_GONE, txt))
        else:
            out.append((True, G_REF, txt))
    out += [
        (False, G_IGNORED, _clip(f"{i} {r} (waste)", TITLE_MAX))
        for i, r in present if _waste(r)
    ]
    cand: list[tuple[str, str]] = [  # the kit's own ignored places: by design
        (i, r) for i, r in present
        if not _waste(r) and not KIT_IGNORED_RE.match(posixpath.normpath(r))
        and not local_pm(r)
        # local-only: the kit's own exclude block hides the rule files (DB-64)
        and not (local and posixpath.normpath(r) in RULE_FILES)
    ]
    if not skip and cand:
        ignored: set[str] = _ignored(repo, [r for _, r in cand])
        out += [(False, G_IGNORED, _clip(f"{i} {r} (ignored)", TITLE_MAX))
                for i, r in cand
                if r in ignored]
    if imp:
        n: int = len({i for i, _ in imp})
        out.append((False, G_IMPORTED, f"{len(imp)} refs of {n} imported entries "
                    f"missing, e.g. {imp[0][0]} {imp[0][1]}"))
    imported: list[Entry] = [e for e in entries if _imported(e)]
    lost: list[tuple[str, str]] = []  # DB-94: (id, source file) that is not here
    for e in imported:
        src: str = re.sub(r":\d[\d,-]*$", "", str(e.extra.get("source", "")))
        if src and _is_path(src) and not _outside(src) and not _there(repo / src):
            lost.append((e.id, src))
    if lost:  # history, not damage: one soft line, whatever the count
        out.append((False, G_SOURCES, f"{len(lost)} sources of {len(imported)} "
                    f"imported entries point at missing files, e.g. "
                    f"{lost[0][0]} {lost[0][1]}"))
    for st in stages:
        folder: str = _stage_dir(st)
        if (repo / folder).is_dir():
            continue
        tracked: subprocess.CompletedProcess[bytes] | None = (
            None if skip or local else _git(repo, ["ls-files", "--", folder])
        )  # local: no clone lacks it, so missing is HARD (D-67)
        if tracked is not None and tracked.returncode == 0 and not tracked.stdout:
            # git keeps no empty folder: a clone of a stage with no files yet
            out.append((False, G_FOLDER_EMPTY, f"{st.id} {folder}"))
        else:
            out.append((True, G_FOLDER, f"{st.id} {folder}"))
    done: list[Entry] = [st for st in stages if st.status == "done"]
    if not skip and not local and (done or ledger_wide):
        committed, differs = _head_lines(repo, raw)
        if ledger_wide and differs is not None:
            out.append((True, G_HEAD, f"{LEDGER_REL}:{differs} differs from HEAD: "
                        "lines were changed or removed, not only appended"))
        for st in done:
            close: int | None = _close_line(events, st.id)
            lines: int = sum(1 for k, _ in events if committed < k <= (close or 0))
            st_r: subprocess.CompletedProcess[bytes] | None = _git(
                repo,
                ["status", "--porcelain", "--untracked-files=all", "--",
                 _stage_dir(st)],
            )
            files: int = (
                len(st_r.stdout.splitlines()) if st_r and st_r.returncode == 0 else 0
            )
            if lines or files:
                out.append((False, G_UNCOMMITTED, f"{st.id} {st.title}: {lines} "
                            f"ledger lines and {files} folder files not in HEAD"))
    # "late" = made after a close made in this ledger (a set to done) and before
    # the next open made in it (an add as open, or a reopen); this holds for
    # every stage. The import line of a stage imported closed (its span 0,
    # (add, add), kept for the record) is neither: it starts and ends no gap.
    opens: list[int] = sorted(
        lo for sp in spans.values() for lo, hi in sp if hi is None or lo < hi
    )
    loose: list[Entry] = [  # not from `entries`: these carry no stage
        e for e in state.values()
        if e.type != "stage" and not e.stage and not _imported(e)
    ]
    # every stage of the ledger, also under `only` (stage-close pre-check,
    # doctor --stage): each entry gets one hint, the same line either way, and
    # `only` keeps just the hints that name it
    mine: list[tuple[int, int | None, Entry]] = sorted(
        (
            (lo, hi, st)
            for st in state.values() if st.type == "stage"  # imported too: the
            for lo, hi in spans[st.id]  # record's spans, no exception
        ),
        key=lambda x: -x[0],  # opened most recently first
    )
    seen: set[str] = set()
    for e in loose:  # made while stages were open: every one of them is named
        first: int = at[e.lines[0]]
        open_at: list[str] = list(dict.fromkeys(
            st.id for lo, hi, st in mine if lo < first and (hi is None or first < hi)
        ))
        if not open_at:
            continue
        seen.add(e.id)
        if only is None or only in open_at:
            out.append((False, G_NOSTAGE,
                        _clip(f"{e.id} ({', '.join(open_at)}) {e.title}")))
    by_close: list[tuple[int, int | None, Entry]] = sorted(  # gaps: the stage
        (x for x in mine if x[1] is not None and x[0] < x[1]),  # closed last
        key=lambda x: -(x[1] or 0),  # before an entry, by a real close (above)
    )
    for _, end, st in by_close:  # then the gaps
        after: int | None = next((k for k in opens if k > (end or 0)), None)
        for e in loose:
            first = at[e.lines[0]]
            if e.id in seen or first <= (end or 0) or (
                after is not None and first >= after
            ):
                continue
            seen.add(e.id)
            if only is None or st.id == only:
                out.append((False, G_LATE, _clip(f"{e.id} (after {st.id}) {e.title}")))
    now: datetime = datetime.now().astimezone()
    for e in entries:
        if e.type != "task" or e.status != "running" or not e.started:
            continue
        try:
            then: datetime = datetime.fromisoformat(e.started).astimezone()
        except ValueError:
            continue
        if (now - then).total_seconds() > RUNNING_MAX_H * 3600:
            line: str = f"{e.id} ({e.owner}, {age(e.started, now)}) {e.title}"
            out.append((False, G_RUNNING, _clip(line)))
    for e in entries:  # a title that still carries the old system's state
        if e.status in ("dropped", "superseded"):
            continue
        if _imported(e) and STATUS_WORD_RE.match(e.title):
            out.append((False, G_STATUS_WORD, _clip(f"{e.id} ({e.status}) {e.title}")))
        elif e.status == "done" and DONE_OPEN_RE.match(e.title):
            out.append((False, G_DONE_OPEN, _clip(f"{e.id} {e.title}")))
    out += [(False, G_CLAIM_IGNORED, f"{sid} line {n}")  # DB-113 F1
            for n, sid in _ignored_claims(events) if only in (None, sid)]
    if ledger_wide:
        out += [(False, _g_stamps(), line) for line in rules_behind(repo)]
        if LOAD:
            hook: list[str] = LOAD[0]("rk_trail", "trail.py").doctor_lines(repo)
            out += [(False, G_HOOK, line) for line in hook]
        rows: list[tuple[int, dict[str, object]]] = _rows(raw)
        keys: set[str] = {
            line_key(ev)[:ON_HEX] for _, ev in rows if ev.get("ev") == "add"
        }
        out += [(False, G_ON, f"{x} line {n}") for n, ev in rows
                for x, key in _on(ev).items() if key not in keys]
        guessed: list[Guess] = []
        _renumbered(rows, guessed)
        out += [(False, G_GUESS, x) for x in _guess_lines(state, guessed)]
        if HALF_LINE_RE.search(raw):
            for e in fold(_renumbered(rows)).values():  # the texts as written
                texts: dict[str, object] = {**e.extra, **asdict(e)}
                out += [(False, G_HALF, f"{e.id} {k}: rk set {e.id} {fix}")
                        for k, fix in HALF_FIX.items() if _has_half(texts.get(k, ""))]
        out += [(False, G_COPY, x) for x in _left_files(repo, raw)]
        if vanished := _gone_lines(repo, raw):
            out.append((
                False,
                G_GONE,
                f"{len(vanished)} line{'s' * (len(vanished) != 1)} "
                f"({_ids_in(vanished)}), text: {_wrote_file(repo, raw)}",
            ))
    if only is not None:
        for e in entries:
            if not (e.type == "decision" and e.stage == only and e.status == "done"
                    and e.owner != "user"):
                continue
            users: list[str] = [  # the user decisions it links (narrowed?)
                x for x in e.links
                if (d := state.get(x)) is not None and d.type == "decision"
                and d.owner == "user"
            ]
            by: str = f"{e.owner}; links {', '.join(users)}" if users else e.owner
            out.append((False, G_DECISIONS, _clip(f"{e.id} ({by}) {e.title}")))
    return out, notes


def _print_findings(
    found: list[Finding], notes: list[str], what: str, cap: int = GROUP_CAP
) -> int:
    """Notes, then HARD groups, then SOFT groups, one line per finding (at most
    `cap` per group, 0 = all), then a count line. Returns the number of hard ones."""
    for note in notes:
        print(note)
    for hard in (True, False):
        groups: dict[str, list[str]] = {}
        for h, g, line in found:
            if h == hard:
                groups.setdefault(g, []).append(line)
        for g, lines in groups.items():
            print(f"{'HARD' if hard else 'SOFT'} {g} ({len(lines)})")
            shown: list[str] = lines[:cap] if cap else lines
            for line in shown:
                print(f"  {line}")
            if len(shown) < len(lines):
                print(f"  +{len(lines) - len(shown)} more (all: --limit 0)")
    n_hard: int = sum(1 for h, _, _ in found if h)
    print(f"{what}: {n_hard} hard, {len(found) - n_hard} soft" if found
          else f"{what}: no findings")
    return n_hard


def _doctor_start(a: argparse.Namespace) -> int:
    """Session start. The kit part, at most 3 lines (the hook cuts it at 3): kit
    line, then up to two rule files behind the kit; with more than two, one and
    '+N more'. A local or broken pm/config.json takes line 2, leaving one line
    (D-71). Then the claim lines (`_claim_lines`) and, unless the repo is in light
    mode, the `spec: ` lines (`_spec_lines`)."""
    print(f"kit {kit_version()}")
    try:
        repo: Path = _repo(a)
        behind: list[str] = rules_behind(repo)
    except (LedgerError, OSError):
        return 0
    room: int = 2
    try:
        if read_config(repo)["pm"] == "local":
            print("pm: local only")
            room = 1
    except LedgerError:
        print(_G_CONFIG)
        room = 1
    shown: list[str] = behind[:room] if len(behind) <= room else behind[:room - 1]
    for line in shown:
        print(f"{line}: run {_sync_hint()}")
    if len(shown) < len(behind):
        print(f"+{len(behind) - len(shown)} more: rk doctor")
    try:  # after the kit part; the hook passes every `spec: ` line (D1)
        state: dict[str, Entry] = load(repo)
    except (LedgerError, OSError):
        return 0
    light: bool = core_values(repo)["mode"] == "light"  # its AGENTS.md has no 3.3
    for line in _claim_lines(state, session_id()) + (
        [] if light else _spec_lines(state)
    ):
        print(line)
    return 0


def _claim_lines(state: dict[str, Entry], sess: str) -> list[str]:
    """R4: the stage this session claims, or none, then each open stage another
    session claims with its take-over command, and each one rk stage-unclaim
    freed with its reason (D-214); [] when no stage is open and without a
    session id (it can claim nothing)."""
    if not sess or not any(
        x.type == "stage" and x.status == "open" for x in state.values()
    ):
        return []
    mine: Entry | None = _claimed(state, sess)
    out: list[str] = [
        f"stage: {mine.id} {_stage_dir(mine)} (claimed by this session)"
        if mine is not None else "stage: none claimed by this session"
    ]
    for st in sorted(state.values(), key=lambda x: x.lines[0]):
        if st.claim and st.claim != sess:
            out.append(
                f"{st.id} claimed by {sid_token(st.claim)}; take over: rk "
                f"stage-claim {st.id}"
            )
        elif st.unclaimed:
            why: str = _cut(str(st.extra.get("reason") or "-"))
            out.append(
                f"{st.id} unclaimed by {sid_token(st.unclaimed)}: {why}; take it: rk "
                f"stage-claim {st.id}"
            )
    return out


def _spec_lines(state: dict[str, Entry]) -> list[str]:
    """One line per open stage with an NN title and no done user decision
    labelled `<stage code>/SPEC` (design-debt-batch I1, I2), in ledger order.
    A superseded holder counts when its chain of replacements ends in a done
    user decision (DB-67); its own owner does not matter."""

    def held(e: Entry) -> bool:
        seen: set[str] = set()
        while e.status == "superseded" and e.id not in seen:  # a cycle: False
            seen.add(e.id)
            nxt: Entry | None = state.get(str(e.extra.get("superseded_by")))
            if nxt is None:
                return False
            e = nxt
        return e.status == "done" and e.owner == "user"

    labels: set[object] = {
        e.extra.get("legacy_id")
        for e in state.values()
        if e.type == "decision" and held(e)
    }
    out: list[str] = []
    for st in sorted(state.values(), key=lambda x: x.lines[0]):
        if st.type != "stage" or st.status != "open" or not STAGE_RE.match(st.title):
            continue
        code: str = st.title.split("-", 1)[0]
        if f"{code}/SPEC" not in labels:
            out.append(
                f"spec: {st.id} {st.title} has no user decision labelled "
                f"{code}/SPEC (AGENTS.md 3.3)"
            )
    return out


def _cmd_doctor(a: argparse.Namespace) -> int:
    if a.start:
        return _doctor_start(a)
    repo: Path = _repo(a)
    cfg: list[Finding] = []  # broken config: listed first, checked as tracked
    local: bool = False
    try:
        local = read_config(repo)["pm"] == "local"
    except LedgerError as e:
        cfg = [(True, _G_CONFIG, str(e).removeprefix(f"{_CONFIG_REL}: "))]
    try:
        events: list[tuple[int, dict[str, object]]] = read_events(repo)
        state: dict[str, Entry] = fold(events)
    except LedgerError as e:
        found: list[Finding] = [*cfg, (True, G_PARSE, str(e))]
        return 1 if _print_findings(found, [_LOCAL_NOTICE] * local, "doctor") else 0
    only: str | None = resolve(state, a.stage, stage=True) if a.stage else None
    raw: bytes = (repo / LEDGER_REL).read_bytes()  # after a repair (`mended`)
    found, notes = _findings(repo, raw, events, state, only, True, local)
    what: str = f"doctor {only or ''}".strip()
    return (
        1 if _print_findings(cfg + found, notes, what, _nonneg(a.limit, "--limit"))
        else 0
    )


# ---- teardown (T-303, arch2-r1 I1, R1 to R7; D-335 to D-338) ----------------

FINISHED: tuple[str, ...] = ("done", "dropped", "superseded")
UNFINISHED: tuple[str, ...] = ("open", "running", "staged", "shelved", "planned")
RUN_ASKED: str = "   (the user is asked once)"
RUN_ADVISORY: str = "   (no guard asks here: get the user's yes first)"
RUN_USER: dict[str, str] = {  # its hook cannot ask, so it refuses the lead's --run
    "codex": "   (Codex cannot ask: the user runs this line)",
    "vibe": "   (Vibe cannot ask: the user runs this line)",
}


def _detected() -> str:
    """The detected harness (caps.detect); '' when there is no loader or `caps.load`
    refuses its capability file (ValueError). Callers read '' as unknown: the
    advisory teardown tail, the plain `rk sync` hint, no CLAUDE.md made by rk init
    or rk sync. A caps.py that fails to import is an install fault and raises."""
    if not LOAD:
        return ""
    caps: ModuleType = LOAD[0]("rk_caps", "caps.py")
    harness: str = caps.detect()
    try:
        caps.load(harness)
    except ValueError:
        return ""
    return harness


def _sync_hint() -> str:
    """What the doctor tells the user to run for a rule file behind the kit
    (DB-227): the /rk-sync skill under Claude Code, else the plain command."""
    return "/rk-sync" if _detected() == "claude-code" else "rk sync"


def _g_stamps() -> str:
    return f"rule file behind the kit (run {_sync_hint()})"


def _run_suffix() -> str:
    """The tail of the `run it:` line (DB-238), who gives the yes: RUN_USER where the
    hook cannot ask (Codex, Vibe), RUN_ASKED where the guard that asks before a
    teardown --run is enforced (the hook asks once), RUN_ADVISORY where it is
    advisory and nothing asks. None of the five guards names teardown; `delete`
    (the guard on removing things) stands for it. No loader, or a capability file
    `caps.load` refuses (ValueError), gets the advisory text: no ask is proven; a
    caps.py that fails to import is an install fault and raises."""
    harness: str = _detected()
    if harness in RUN_USER:
        return RUN_USER[harness]
    if not harness:
        return RUN_ADVISORY
    caps: ModuleType = LOAD[0]("rk_caps", "caps.py")
    guards: dict[str, dict[str, str | None]] = caps.load(harness)["guards"]
    return RUN_ASKED if guards["delete"]["event"] else RUN_ADVISORY


@dataclass
class _Tree:
    """One block of `git worktree list --porcelain -z`."""

    path: Path
    branch: str = ""  # refs/heads/ dropped; '' when detached or bare
    locked: bool = False
    prunable: bool = False


@dataclass
class _Row:
    """One teardown row: a task (label = its id) or a --branch name (label =
    the name). why '' = REMOVE."""

    label: str
    branch: str
    task: bool
    tip: str = ""
    tree: _Tree | None = None
    ignored: list[str] = field(default_factory=list)
    why: str = ""


def _git_says(res: subprocess.CompletedProcess[bytes] | None) -> str:
    """The first line git printed (stderr first), for a failed step."""
    if res is None:
        return "git cannot run"
    text: str = os.fsdecode(res.stderr or res.stdout).strip()
    return text.splitlines()[0] if text else f"exit {res.returncode}"


def _worktrees(repo: Path) -> list[_Tree]:
    """The worktrees git knows, the main checkout first. -z keeps a path with a
    newline whole. A git older than 2.36 refuses -z with its usage error (exit
    129, crit8 m1): only then `_plain_worktrees` reads the plain list (DB-203)."""
    res: subprocess.CompletedProcess[bytes] | None = _git_teardown(
        repo, ["worktree", "list", "--porcelain", "-z"]
    )
    if res is not None and res.returncode == 129:
        return _plain_worktrees(repo)
    if res is None or res.returncode != 0:
        raise LedgerError(f"teardown: git worktree list failed: {_git_says(res)}")
    trees: list[_Tree] = []
    for ln in os.fsdecode(res.stdout).split("\0"):
        key, _, val = ln.partition(" ")
        if key == "worktree":
            trees.append(_Tree(Path(val)))
        elif trees and key == "branch":
            trees[-1].branch = val.removeprefix("refs/heads/")
        elif trees and key == "locked":
            trees[-1].locked = True
        elif trees and key == "prunable":
            trees[-1].prunable = True
    return trees


def _plain_worktrees(repo: Path) -> list[_Tree]:
    """git < 2.36 (DB-203, crit8 B1): the plain list prints each path raw, so a
    newline in one can cut its block and name another worktree. The list is used
    only when every block parses (worktree; HEAD with branch or detached, or
    bare; then locked, prunable; a blank line), no path comes twice, and its
    paths are exactly the main checkout and the paths git keeps whole in
    <common dir>/worktrees/*/gitdir, none with a newline. Any doubt refuses the
    whole run: no row is judged on it."""

    def doubt(why: str) -> LedgerError:
        return LedgerError(
            f"teardown: git older than 2.36 and its worktree list is in doubt ({why});"
            " nothing removed: git 2.36+ reads every worktree path whole"
        )

    res: subprocess.CompletedProcess[bytes] | None = _git_teardown(
        repo, ["worktree", "list", "--porcelain"]
    )
    if res is None or res.returncode != 0:
        raise LedgerError(f"teardown: git worktree list failed: {_git_says(res)}")
    text: str = os.fsdecode(res.stdout)
    if not text.endswith("\n\n"):
        raise doubt("the list does not end in a blank line")
    trees: list[_Tree] = []
    paths: list[str] = []
    for block in text[:-2].split("\n\n"):
        lines: list[str] = block.split("\n")
        head, _, path = lines[0].partition(" ")
        if head != "worktree" or not path:
            raise doubt("a block does not start with its worktree line")
        t: _Tree = _Tree(Path(path))
        rest: list[str] = lines[1:]
        if rest[:1] == ["bare"]:
            rest = rest[1:]
        elif len(rest) > 1 and rest[0].startswith("HEAD ") and (
            rest[1] == "detached" or rest[1].startswith("branch refs/")
        ):
            if rest[1] != "detached":
                t.branch = rest[1][7:].removeprefix("refs/heads/")
            rest = rest[2:]
        else:
            raise doubt("a block holds no HEAD and branch")
        if rest and rest[0].partition(" ")[0] == "locked":
            t.locked, rest = True, rest[1:]
        if rest and rest[0].partition(" ")[0] == "prunable":
            t.prunable, rest = True, rest[1:]
        if rest:
            raise doubt("a block holds a line the list does not have")
        trees.append(t)
        paths.append(path)
    real: set[str] = {os.path.realpath(p) for p in paths}
    if len(real) != len(paths):
        raise doubt("a worktree path is listed twice")
    cd: subprocess.CompletedProcess[bytes] | None = _git(
        repo, ["rev-parse", "--git-common-dir"]
    )
    common: str = (
        os.fsdecode(cd.stdout) if cd is not None and cd.returncode == 0 else ""
    )
    common = common[:-1] if common.endswith("\n") else ""
    git_dir: Path = repo / common  # an absolute answer stays as it is
    if not common or "\n" in common or git_dir.name != ".git":
        raise doubt("the main checkout's .git folder is not found")
    main: str = os.path.realpath(git_dir.parent)
    known: set[str] = {main}
    try:
        admin: Path = git_dir / "worktrees"
        for a in sorted(admin.iterdir()) if admin.is_dir() else []:
            if not a.is_dir():  # a .DS_Store: git skips it too (DB-214)
                continue
            g: str = os.fsdecode((a / "gitdir").read_bytes())
            if "\n" in g[:-1]:
                raise doubt("a worktree path holds a newline")
            if not g.endswith("/.git\n"):
                raise doubt("a worktree record is no path")
            known.add(os.path.realpath(g[:-6]))
    except OSError:
        raise doubt("a worktree record cannot be read") from None
    if os.path.realpath(paths[0]) != main or known != real:
        raise doubt("the list does not match git's worktree records")
    return trees


def _off_base(repo: Path, base: str, branch: str) -> str:
    """R2: '' when `git show -s --format=%h <base>..<branch>` prints nothing (the
    tip is on the base), else why not."""
    res: subprocess.CompletedProcess[bytes] | None = _git(
        repo, ["show", "-s", "--format=%h", f"{base}..refs/heads/{branch}", "--"]
    )
    if res is None or res.returncode != 0:
        return f"git cannot compare it with {base}"
    n: int = len(res.stdout.split())
    return f"{n} commit{'s' if n > 1 else ''} not on {base}" if n else ""


def _why_keep(
    repo: Path, state: dict[str, Entry], row: _Row, e: Entry | None,
    trees: list[_Tree], bases: set[str], base: str,
) -> str:
    """Fill row.tip, tree and ignored; the first reason to keep the row, in the
    order R1, R4, R2, R3, R5 (I1; `no branch` before R2), or '' (REMOVE)."""
    br: str = row.branch
    if not GITNAME_RE.match(br):
        return f"{br}: not a branch name"
    row.tip = _short(repo, f"refs/heads/{br}")
    mine: list[_Tree] = [t for t in trees if t.branch == br]
    row.tree = mine[0] if mine else None
    if e is not None and e.status not in FINISHED:  # R1
        return f"{e.id} is {e.status}"
    for x in sorted(state.values(), key=lambda y: y.lines[0]):
        if x is e or x.status not in UNFINISHED:
            continue
        if x.branch == br:  # the recorded branch, else a task's implied t/<id>
            return f"{x.id} ({x.status}) records branch {br}"
        if not x.branch and x.type == "task" and br in (
            f"t/{n}" for n in (x.id, *numbers_before(x))
        ):
            return f"{x.id} ({x.status}) works on branch {br}"
    if br in bases:  # R4
        return "the base branch"
    if trees and any(t is trees[0] for t in mine):
        return "checked out in the main checkout"
    if len(mine) > 1:
        return "checked out in more than one worktree"
    cwd: Path = Path.cwd().resolve()
    if row.tree is not None and (
        cwd == row.tree.path.resolve() or row.tree.path.resolve() in cwd.parents
    ):
        return "your cwd is in its worktree"
    if not row.tip:
        return f"no branch {br}"
    off: str = _off_base(repo, base, br)  # R2
    if off:
        return off
    t: _Tree | None = row.tree
    if t is None:
        return ""
    if t.locked:  # R3
        return "worktree is locked"
    if t.prunable or not t.path.is_dir():
        return "worktree folder is missing"
    top: Path = t.path.resolve()  # crit5 B1: remove would take a nested worktree
    inner: list[Path] = [
        o.path for o in trees if o is not t and top in o.path.resolve().parents
    ]
    if inner:
        main: Path = trees[0].path.resolve()
        return f"worktree holds another worktree: {_rel(inner[0], main)}"
    # the options, not the user's git settings, say what counts as a change
    st: subprocess.CompletedProcess[bytes] | None = _git(
        t.path,
        ["status", "--porcelain", "--ignored", "--untracked-files=normal",
         "--ignore-submodules=none", "--no-renames", "-z"],
    )
    if st is None or st.returncode != 0:
        return "git status fails in its worktree"
    toks: list[str] = [x for x in os.fsdecode(st.stdout).split("\0") if x]
    row.ignored = [x[3:] for x in toks if x.startswith("!! ")]
    n: int = len(toks) - len(row.ignored)
    if n:
        return f"worktree not clean: {n} uncommitted path{'s' if n > 1 else ''}"
    for w in WASTE_DIRS:  # R5 (D-335: other ignored files go with it)
        p: Path = t.path / w
        if p.is_dir() and any(p.iterdir()):
            return f"worktree holds waste in {w}"
    return ""


def _teardown_rows(
    repo: Path, state: dict[str, Entry], a: argparse.Namespace
) -> tuple[str, list[_Row], Path]:
    """(base, judged rows, main checkout) of rk teardown's selectors: the named
    tasks, the finished tasks of --stage, the --branch names; none of them =
    every finished task with an existing branch (R1)."""
    if a.base is not None and not GITNAME_RE.match(a.base):
        raise LedgerError(f"--base {a.base}: not a branch name")
    for b in a.branch:
        if not GITNAME_RE.match(b):
            raise LedgerError(f"--branch {b}: not a branch name")
    cfg_base: str = str(read_config(repo).get("base", "main"))
    base: str = a.base or cfg_base
    skip: str = _git_skip(repo)
    if skip:
        raise LedgerError(f"teardown needs git: {skip.split(';')[0]}")
    named, bad = _ids(state, a.ids)
    bad += [
        f"{i} is a {state[i].type}: teardown takes task ids"
        for i in named if state[i].type != "task"
    ]
    if bad:
        raise _refuse(bad)
    tasks: list[Entry] = sorted(
        (e for e in state.values() if e.type == "task" and e.status in FINISHED),
        key=lambda x: x.lines[0],
    )
    picks: list[Entry] = [state[i] for i in named]
    if a.stage:
        sid: str = resolve(state, a.stage, stage=True)
        picks += [e for e in tasks if e.stage == sid and e.id not in named]
    elif not named and not a.branch:
        picks = tasks
    trees: list[_Tree] = _worktrees(repo)
    main: Path = trees[0].path.resolve() if trees else repo.resolve()
    bases: set[str] = {base, cfg_base}
    rows: list[_Row] = []
    seen: set[str] = set()
    for e in picks:
        row: _Row = _Row(e.id, e.branch or f"t/{e.id}", True)
        if row.branch in seen:
            continue
        seen.add(row.branch)
        row.why = _why_keep(repo, state, row, e, trees, bases, base)
        if row.tip or e.id in named:  # unnamed: only a branch that exists
            rows.append(row)
    for b in a.branch:
        if b not in seen:
            seen.add(b)
            row = _Row(b, b, False)
            row.why = _why_keep(repo, state, row, None, trees, bases, base)
            rows.append(row)
    return base, rows, main


def _rel(path: Path, main: Path) -> str:
    """`path` relative to the main checkout (I1), else as it is."""
    try:
        return Path(os.path.relpath(path.resolve(), main)).as_posix()
    except ValueError:  # Windows: another drive
        return str(path)


def _row_text(verdict: str, r: _Row, main: Path) -> str:
    wt: str = _rel(r.tree.path, main) if r.tree is not None else "-"
    text: str = (
        f"{verdict:<6} {r.label}  branch {r.branch} {r.tip or '-'}  worktree {wt}"
    )
    if r.why:
        return f"{text}  why: {r.why}"
    return f"{text}  ignored: {' '.join(r.ignored)}" if r.ignored else text


def _teardown_one(repo: Path, r: _Row, base: str, main: Path) -> str:
    """Remove row `r` (judged REMOVE just now): its worktree, then, after R2 is
    read again (D-337), its branch; prints the receipt. '' or why it failed."""
    gone: str = ""
    if r.tree is not None:
        res: subprocess.CompletedProcess[bytes] | None = _git_teardown(
            repo, ["worktree", "remove", str(r.tree.path)]
        )
        if res is None or res.returncode != 0:
            return f"git worktree remove failed: {_git_says(res)}; branch kept"
        gone = f"worktree {_rel(r.tree.path, main)}, "
    tip: str = _short(repo, f"refs/heads/{r.branch}")
    off: str = _off_base(repo, base, r.branch) if tip else f"no branch {r.branch}"
    if off:
        return f"{gone and 'worktree removed; '}branch kept: {off}"
    res = _git_teardown(repo, ["branch", "-D", r.branch])
    if res is None or res.returncode != 0:
        return f"{gone and 'worktree removed; '}git branch -D failed: {_git_says(res)}"
    print(f"removed {r.label}: {gone}branch {r.branch} (was {tip})")
    return ""


def _cmd_teardown(a: argparse.Namespace) -> int:
    """rk teardown (arch2-r1 I1): the plan, one row per task or branch; with
    --run every row is judged again and the REMOVE rows are removed. Writes no
    ledger event; exit 1 when a step of a run failed."""
    repo: Path = _repo(a)
    base, rows, main = _teardown_rows(repo, load(repo), a)
    if not a.run:
        rem: list[_Row] = [r for r in rows if not r.why]
        print(f"teardown plan, base {base}: {len(rem)} remove, "
              f"{len(rows) - len(rem)} keep")
        for r in rows:
            print(_row_text("KEEP" if r.why else "REMOVE", r, main))
        if rem:
            ids: str = "".join(f" {r.label}" for r in rem if r.task)
            brs: list[str] = [r.branch for r in rem if not r.task]
            more: str = f" --branch {' '.join(brs)}" if brs else ""
            print(f"run it: rk teardown{ids}{more} --base {base} --run{_run_suffix()}")
        return 0
    n: dict[str, int] = {"removed": 0, "kept": 0, "failed": 0}
    for r in rows:
        if r.why:
            print(_row_text("kept", r, main))
            n["kept"] += 1
            continue
        r.why = _teardown_one(repo, r, base, main)
        if r.why:
            print(_row_text("failed", r, main))
        n["failed" if r.why else "removed"] += 1
    print(f"teardown run, base {base}: {n['removed']} removed, {n['kept']} kept, "
          f"{n['failed']} failed")
    return 1 if n["failed"] else 0


SHELL_FENCE_RE: re.Pattern[str] = re.compile(r"[ \t]*```[ \t]*([^`\s]*)")
# `<path>`, `...`: a line to fill in (`sort <in >out` is none: a space before `>`)
FILL_IN_RE: re.Pattern[str] = re.compile(r"<\w(?:[^<>]*[^<>\s])?>|\.\.\.|…")


def _leads_own(line: str) -> bool:
    """`line` says the lead runs it; "tell the lead what it prints" does not."""
    said: str = r"\blead (?:will |then )?runs?\b|\brun by the lead\b|\bto the lead as\b"
    return re.search(said, line, re.I) is not None


def _brief_commands(text: str) -> list[list[str]]:
    """What a brief orders to run, as blocks of lines: each shell block (or one
    without a mark) and, of each CHECK: line, the `inline code` of more than one
    word (a line without any: its words up to where prose goes on); not a block
    below a line, or a `;` clause of a CHECK: line, that says the lead runs it."""
    blocks: list[list[str]] = []
    fenced: bool = False
    judged: bool = False
    above: str = ""  # the last line with text outside a block
    for line in text.splitlines():
        m: re.Match[str] | None = SHELL_FENCE_RE.match(line)
        if fenced:
            if m and not m[1]:
                fenced = False
            elif judged:
                blocks[-1].append(line.strip().removeprefix("$ "))
        elif m:
            fenced = True
            marks: tuple[str, ...] = ("", "sh", "bash", "zsh", "shell", "console")
            judged = m[1].lower() in marks and not _leads_own(above)
            if judged:
                blocks.append([])
        elif line.strip():
            above = line
            if not line.startswith("CHECK:"):
                continue
            # clauses, cut at a `;` that is not inside code
            for n, clause in enumerate(re.findall(r"(?:`[^`]*`|[^;])+", line[6:])):
                if _leads_own(clause):
                    continue
                found: list[str] = re.findall(r"`([^`]+)`", clause)
                if not n and "`" not in line:
                    prose: str = r" \(|: |(?<![.\s])[.,](?: |$)"
                    found = re.split(prose, clause.strip())[:1]
                blocks.extend([c] for c in found if len(c.split()) > 1)
    return blocks


def _guard_notes(text: str, repo: Path) -> list[str]:
    """T-604: a note for each command of the brief that the teammate-line guard
    would refuse, judged by the guard's own function (hook._team_why); three at
    most, then their count. A warning only: whatever fails, there is none."""
    hits: dict[str, str] = {}
    try:
        if sandbox_off(repo):
            return []
        hook: ModuleType = LOAD[0]("rk_hook", "hook.py")
        for block in _brief_commands(text):
            for line in block:
                words: list[str] = line.split()
                while words and hook.ASSIGN.match(words[0]):
                    del words[0]
                # prose, output, comments: no program (or cd) comes first
                if (
                    not words
                    or FILL_IN_RE.search(line)
                    or not (words[0] == "cd" or shutil.which(words[0]))
                ):
                    if "<<" in line or line.endswith("\\"):
                        break  # what follows belongs to this line
                    continue
                part: str = hook._team_why(line, str(repo), str(repo))
                if part == "a part the guard cannot read":
                    break  # an open quote or heredoc: what follows may be inside it
                if part:
                    hits[hook._team_cut(line.split())] = part
                if line.endswith("\\"):
                    break  # what follows belongs to this line
    except Exception:  # a warning never makes the brief check fail
        return []
    notes: list[str] = [
        "note: a teammate's guard will refuse this line of the brief: "
        f"{cut}{'' if part == cut else f' ({part})'}; see `rk guide helper`"
        for cut, part in list(hits.items())[:3]
    ]
    if len(hits) > 3:
        notes.append(f"note: +{len(hits) - 3} more")
    return notes


def _cmd_brief_check(a: argparse.Namespace) -> int:
    """Hook gate: rc 0 pass (open tasks named on TASK: lines -> running), 2 refuse.

    Only a brief (a line starting with DELIVERABLE:) is checked; no ledger = pass.
    --follow-up (a message to a worker, DB-242, D-499): the same refusals; an open
    task starts as usual, a staged or running one is checked and not moved.
    T-422: `rk brief-check FILE` reads the brief from FILE, else from stdin.
    T-601: a brief that passes gets the notes of _guard_notes.
    """
    if a.file is not None:
        try:
            text: str = Path(a.file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as err:
            why: str = getattr(err, "strerror", None) or str(err)
            raise LedgerError(f"brief-check {a.file}: {why}") from None
    else:
        text = sys.stdin.read()
    if not BRIEF_RE.search(text):
        return 0
    try:
        repo: Path = _repo(a)
    except LedgerError:
        return 0
    who: str = _name(a.who, "--who")
    lines: list[str] = [m.group(1) for m in TASK_LINE_RE.finditer(text)]
    ids: list[str] = []
    problems: list[str] = []
    out: list[str] = []
    starts: tuple[str, ...] = ("open",) if a.follow_up else ("open", "staged")

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        labels: dict[str, list[Entry]] = {}  # --label labels; legacy ids never
        for x in state.values():
            lab: str | bool | None = x.extra.get("legacy_id")
            if isinstance(lab, str) and not _imported(x):
                labels.setdefault(lab, []).append(x)
        for line in lines:
            ids.extend(ANY_ID_RE.findall(line))  # ids by form anywhere, as before
            for w in TOKEN_SEP_RE.split(line.strip()):  # leading refs only: the
                w = w.strip("(),:;.")  # first token neither id nor label ends
                if ANY_ID_RE.fullmatch(w):
                    continue
                hits: list[Entry] = labels.get(w, [])
                if not hits:
                    break
                if len(hits) > 1:  # only via hand edits: --label is unique
                    problems.append(str(_ambiguous(w, hits)))
                else:
                    ids.append(hits[0].id)
        ids[:] = dict.fromkeys(ids)
        if not ids and not problems:
            problems.append("no TASK: line naming a task")
        for eid in ids:
            e: Entry | None = state.get(eid)
            if e is None:
                problems.append(f"{eid} unknown")
            elif e.type != "task":
                problems.append(f"{eid} is not a task")
            elif not _is_open(e):
                problems.append(f"{eid} is {e.status}")
            elif e.status in starts:  # the one this call would start
                try:
                    _check_stage_startable(state, e)
                except LedgerError as err:
                    problems.append(f"{eid}: {err}")
        if problems:
            return []
        started: list[Entry] = [state[i] for i in ids if state[i].status in starts]
        out.extend(f"started {e.id}: {e.title}" for e in started)
        return [make_event(who, "set", e.id, {"status": "running"}) for e in started]

    try:
        append(repo, build)
    except LedgerError as e:
        print(f"refused: {e}")
        return 2
    if problems:
        print(
            f"refused: {'; '.join(problems)}. A brief (a message with a "
            "DELIVERABLE: line) needs a TASK: line naming an open task by its id "
            "or by its label, first on the line (TASK: T-<n> or TASK: 03b/W2). "
            "A work item that already has a task is reused, not added again: "
            "rk set <label> --owner <teammate>. Else open one: "
            f'rk add task "<work item>" --owner <teammate> {NOTE_KEYS} '
            '--desc "<text>" --label '
            "<stage code>/<item> [--stage S-n]. Messages without a DELIVERABLE: "
            "line are not checked."
        )
        return 2
    for line in out + _guard_notes(text, repo):
        print(line)
    return 0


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
    f"finished entry shows as `{NOT_CHECKED}` (land and close keep what staged stored)"
)


def _decision_args(p: argparse.ArgumentParser) -> None:
    """The options of a decision (D-636), shared by add, set and supersede."""
    p.add_argument(
        "--then", action="append", default=[], metavar="WHAT",
        help=f"a decision needs it, what follows (repeatable): {THEN_FORMS}",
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
    pa.add_argument("--status", choices=STATUSES, default=None)
    pa.add_argument(
        "--checked", default=None, metavar="TEXT",
        help="with --status done: how we know it worked (a test, a run, or the user "
        f"looked at it); without it the entry shows as `{NOT_CHECKED}`",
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
    pt.add_argument("--status", choices=STATUSES, default=None)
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
    pl.add_argument("--status", choices=STATUSES, default=None)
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
        f"the stage it claims, else the first 8 characters of {SID_NAMES} (an "
        "opencode id, ses_..., gives its last 8); nothing "
        "without one), for handoff-<date>-<token>.md, auto-<stamp>-<token>.md and "
        "pm/logs/team/<run>-<token>/.",
    ).add_argument(
        "--stages", action="store_true",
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
        "`supported`. A closed stage takes what it lacks, its why too, with "
        "--afterwards.",
    )
    prs.add_argument("id")
    drafts = prs.add_mutually_exclusive_group()
    drafts.add_argument(
        "--file", default=None, metavar="DRAFT",
        help=f"a text file: at most {RESULT_MAX} lines, one sentence each, its "
        "records at the end, as in `... released (T-5, D-3)`; clears the verdicts",
    )
    drafts.add_argument(
        "--verdicts", default=None, metavar="FILE",
        help="a text file, one line per sentence: supported, too strong: WHY, or "
        "wrong: WHY; --who names who checked, not the author of the draft",
    )
    prs.add_argument(
        "--turns", action="append", default=[], metavar="ID[,ID...]",
        help=f"the turning points of the stage, at most {TURNS_MAX} (repeatable)",
    )
    prs.add_argument(
        "--afterwards", action="store_true",
        help="on a closed stage: stores what it lacks, in any order; a checked result, "
        "a why, an origin and turns that are there stay; --from also takes events",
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
        description=f"The calling session ({SID_NAMES}) claims open stage ID, also "
        "one another session claims; its claim on another stage ends.",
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
        f"at its start ({SESSIONS_REL}): path, exists, size, a flag over 100 MB; "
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
        "--limit", type=int, default=GROUP_CAP,
        help=f"lines per group (default {GROUP_CAP}; 0 = all)",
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
        description=IMPORT_DESCRIPTION,
        epilog=IMPORT_EPILOG,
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
    "add": _cmd_add,
    "start": _cmd_start,
    "close": _close_drop_reopen,
    "drop": _close_drop_reopen,
    "shelve": _close_drop_reopen,
    "reopen": _close_drop_reopen,
    "staged": _cmd_staged_land,
    "land": _cmd_staged_land,
    "set": _cmd_set,
    "supersede": _cmd_supersede,
    "list": _cmd_list,
    "show": _cmd_show,
    "search": _cmd_search,
    "recent": _cmd_recent,
    "render": _cmd_render,
    "stage-close": _cmd_stage_close,
    "stage-result": _cmd_stage_result,
    "brief-check": _cmd_brief_check,
    "import": _cmd_import,
    "doctor": _cmd_doctor,
    "reref": _cmd_reref,
    "stage-open": _cmd_stage_open,
    "stage-claim": _cmd_stage_claim,
    "stage-unclaim": _cmd_stage_unclaim,
    "stage-sessions": _cmd_stage_sessions,
    "token": _cmd_token,
    "stage-rename": _cmd_stage_rename,
    "teardown": _cmd_teardown,
}


def main(argv: list[str]) -> int:
    a: argparse.Namespace = _parser().parse_args(argv)
    try:
        return HANDLERS[a.cmd](a)
    except LedgerError as e:
        print(HALF_RE.sub("?", f"error: {e}"))  # it may quote a text that was refused
        return 1
    except BrokenPipeError:  # who read the output is gone: no line reaches anyone
        raise
    except OSError as e:
        print(
            f"error: {_file_error(e)}; before you run the command again, look with rk "
            "recent whether it logged something"
        )
        return 1

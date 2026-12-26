"""rk session-start and rk pointers: the text the plugin's hooks print (I4, I5).

The hooks reach the ledger only through the rk command (D-288), and start it once for
all they need at a start (T-716): their time limit can end a program that hangs, not a
part of their own process. The start block (the list of the user's corrections, each
open stage's newest handoff file, the doctor --start lines, rk list, after a compaction
the compare line and the newest entries, then recall's session block) is composed here,
and so are the decision pointers. Moved from the hooks' rk_hook.py, now hook/ (T-275);
the rules are those of 0.2.10 plus design 3.7. Neither command ever fails a hook: exit
0, at most `--budget` characters.
"""

from __future__ import annotations

import argparse
import io
import os
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from research_kit.scripts import constants, harness, hook, ledger
from research_kit.scripts.ledger import git, persistence, project, search
from research_kit.scripts.ledger.persistence import importing, jsonl, sqlite

COMMANDS: tuple[str, ...] = ("session-start", "pointers")  # rk.py dispatches them
POINTER_KINDS: tuple[str, ...] = ("prompt", "ask", "file")

BUILD_MAX: int = 50_000_000  # bytes of weekly files that a session start may index
NOT_BUILT: str = "[rk] the ledger's index is not built yet: run rk list"
BROKEN: str = "[rk] the ledger cannot be read: rk list says what to do"
MOVE: str = (  # behind the refusal of a ledger of an older form
    " (the user decides on the move: ask before you run it; until then every rk "
    "command that needs the ledger stops)"
)
BEHIND: str = "[rk] no time to take in the ledger's new lines: run rk list"
RUN_ROW_RE: re.Pattern[str] = re.compile(r"(?!S-)([A-Z]+-\d+)\s+running\s")  # rk list
EVENT_ROW_RE: re.Pattern[str] = re.compile(  # rk recent
    r"\d{4}-\d\d-\d\dT\d\d:\d\d \S+ \S+ ([A-Z]+-\d+) running: "
)
RECENT_N: int = 15  # rows of rk recent after a compact
# rk recent is asked for RECENT_SPARE more: the rows _once drops (at most the running
# part's lines, search.focus.LIST_MAX = 8) are filled from older events (DB-157)
RECENT_SPARE: int = 15
RECENT_ROW_RE: re.Pattern[str] = re.compile(  # any rk recent row
    r"\d{4}-\d\d-\d\dT\d\d:\d\d \S+ \S+ [A-Z]+-\d+ "
)
LIST_HEAD_RE: re.Pattern[str] = re.compile(  # rk list's first line
    r"open (\d+) \(running (\d+)(, staged \d+)?\)(?:: (.*))?"
)
COMPARE: str = (
    'Compare the summary\'s "Decisions and done work" section with these newest '
    "entries; log what is missing (rk add decision ... --desc T --then WHAT --because "
    "TEXT / rk close ... --checked TEXT) and show the user each receipt:"
)

# `rk <argv>` run in this process: (exit code, stdout, with stderr when merged)
Run = Callable[[list[str], bool], tuple[int, str]]
# marks a printed text as shown
Confirm = Callable[[], None]


# ---- recall, held to a wait and a budget --------------------------------------------


def _fit(text: str, budget: int) -> str:
    """`text` cut at a line end to `budget` characters, its printed newline counted."""
    text = text.rstrip("\n")
    if len(text) < budget:
        return text
    cut: str = text[:max(budget - 1, 0)]
    return cut[:cut.rfind("\n")] if "\n" in cut else ""


def _wait() -> float:
    """The seconds rk waits for recall, then it says nothing: RECALL_WAIT, or
    RK_RECALL_WAIT, cut as in the hook that waits for this rk: a stalled lookup must
    not get the hook stopped before the start block is printed."""
    return hook.base.seconds("RK_RECALL_WAIT", hook.constants.RECALL_WAIT)


class Lookup(threading.Thread):
    """One call of search/hook_texts.py in a thread of its own, so that rk can go on
    without it. `text` stays None when nothing came back (failure, too slow)."""

    def __init__(self, func: str, given: tuple[object, ...]) -> None:
        """Will call hook_texts.<func>(*given, later=shown)."""
        super().__init__(daemon=True)
        self.func: str = func
        self.given: tuple[object, ...] = given
        self.text: object = None
        self.shown: search.hook_texts.Shown | None = None  # None until `run` loads it

    def run(self) -> None:
        """Makes the call; whatever it raises, SystemExit and KeyboardInterrupt too,
        only leaves `text` at None."""
        try:
            # the first use loads hook_texts.py: here, since that may fail or hang
            self.shown = search.hook_texts.Shown()
            self.text = getattr(search.hook_texts, self.func)(
                *self.given, later=self.shown
            )
        except BaseException:  # noqa: BLE001 - recall never fails rk (R12)
            pass


def _recall(func: str, budget: int, *args: object) -> tuple[str, Confirm | None]:
    """(recall.<func>(*args, budget) fit to `budget`, the confirm that marks it
    shown); ('', None) when hook_texts.py is missing, raises, exits, returns no str or
    takes over the wait (R12: rk never fails or changes the hook's output because
    of recall). Its stdout and stderr are held while it runs. Recall marks what it
    showed only when told (DB-131): the caller runs the confirm once the text is
    written out; it is None when the text was cut (not all of it is shown)."""
    if (
        budget <= 1
        or not (Path(__file__).parents[1] / "ledger/search/hook_texts.py").is_file()
    ):
        return "", None
    # the printed newline counts: recall may fill up to budget - 1 characters
    call: Lookup = Lookup(func, (*args, budget - 1))
    out, err = sys.stdout, sys.stderr
    sys.stdout = sys.stderr = io.StringIO()
    # ponytail: a call over the wait is abandoned, not killed (Python cannot kill a
    # thread); main() then leaves with os._exit. What it prints after that is lost.
    try:
        call.start()
        call.join(_wait())
    finally:
        sys.stdout, sys.stderr = out, err
    if call.is_alive() or not isinstance(call.text, str):
        return "", None
    text: str = _fit(call.text, budget)
    whole: bool = text == call.text.rstrip("\n")  # only a text printed whole counts
    return text, call.shown.mark if whole and call.shown is not None else None


def _gave_up() -> bool:
    """A call of recall took longer than the wait and still runs, maybe inside an
    import."""
    return any(isinstance(t, Lookup) for t in threading.enumerate())


def _confirm(confirm: Confirm | None) -> None:
    """Runs `confirm` when there is one; that it fails is no fault of the hook."""
    if confirm is not None:
        try:
            confirm()
        except Exception:  # noqa: BLE001 - a lost mark only repeats a pointer
            pass


# ---- each thing said once -----------------------------------------------------------


def _once(today: str, text: str, repo: Path) -> tuple[str, str]:
    """(today, text) with nothing said twice (DB-129, DB-130): a task that the session
    block's `running` part lists leaves today's open list and newest entries, and the
    session block's own `stage:` line goes when today's block names the stage. The
    open list's header then counts what is left, and the newest entries keep RECENT_N
    rows from older ones (DB-157)."""
    lines: list[str] = text.split("\n")
    listed: set[str] = _running(lines)
    rows: list[str] = today.split("\n")
    gone: list[str] = [
        m[1] for m in map(RUN_ROW_RE.match, rows) if m is not None and m[1] in listed
    ]
    old: list[str] = [
        _recount(ln, gone, repo) for ln in rows if _runs(ln) not in listed
    ]
    if any(ln.startswith("stage: ") for ln in old):
        for i, ln in enumerate(lines[:3]):
            if ln.startswith("stage: "):
                del lines[i]
                break
    return _cut_recent(old), "\n".join(lines)


def _running(lines: list[str]) -> set[str]:
    """The ids that the `running` part of a session block lists."""
    listed: set[str] = set()
    inside: bool = False
    for ln in lines:
        m: re.Match[str] | None = re.match(r"- ([A-Z]+-\d+) ", ln)
        if ln.startswith("running ("):
            inside = True
        elif inside and m is not None:
            listed.add(m.group(1))
        else:
            inside = False
    return listed


def _runs(row: str) -> str:
    """The id of the entry that a row of rk list or rk recent shows as running, else
    ''."""
    m: re.Match[str] | None = RUN_ROW_RE.match(row) or EVENT_ROW_RE.match(row)
    return m[1] if m is not None else ""


def _recount(head: str, gone: list[str], repo: Path) -> str:
    """rk list's header `head` without the running entries `gone` (DB-157): open and
    running less len(gone), each type's count less its entries (a type at 0 leaves).
    Any other line stays as it is."""
    m: re.Match[str] | None = LIST_HEAD_RE.fullmatch(head)
    if m is None or not gone:
        return head
    kinds: dict[str, str] = _prefix_types(repo)
    less: list[str] = [kinds.get(i.split("-")[0], "") for i in gone]
    parts: list[str] = []
    for p in m.group(4).split(", ") if m.group(4) else []:
        t, _, c = p.rpartition(" ")
        if t and c.isdigit():
            left: int = int(c) - less.count(t)
            if left == 0:
                continue
            p = f"{t} {left}"
        parts.append(p)
    out: str = (
        f"open {int(m.group(1)) - len(gone)} "
        f"(running {int(m.group(2)) - len(gone)}{m.group(3) or ''})"
    )
    return out + (": " + ", ".join(parts) if parts else "")


def _prefix_types(repo: Path) -> dict[str, str]:
    """{id prefix: type} of the repo (rk's own table, pm/kinds included); {} when it
    cannot be read."""
    try:
        types: dict[str, str] = project.config.known_types(repo)
    except Exception:  # noqa: BLE001 - the header then keeps rk's own counts
        return {}
    return {p: t for t, p in types.items()}


def _cut_recent(lines: list[str]) -> str:
    """`lines` joined, with the rk recent rows after the first RECENT_N left out."""
    rows: list[int] = [i for i, ln in enumerate(lines) if RECENT_ROW_RE.match(ln)]
    spare: set[int] = set(rows[RECENT_N:])
    return "\n".join(ln for i, ln in enumerate(lines) if i not in spare)


def _fit_recent(today: str, room: int) -> str:
    """`today` with its last rk recent rows (the oldest) left out while it is longer
    than `room` (DB-161: a refilled row can be longer than the one it replaced);
    unchanged when it fits or holds no such row."""
    lines: list[str] = today.split("\n")
    size: int = len(today)
    while size > room:
        rows: list[int] = [i for i, ln in enumerate(lines) if RECENT_ROW_RE.match(ln)]
        if not rows:
            break
        size -= len(lines.pop(rows[-1])) + 1
    return "\n".join(lines)


# ---- the start block ----------------------------------------------------------------


def _ledger_lines(run: Run, post: bool, repo: list[str]) -> str:
    """doctor --start's first 3 kit lines (the rest: not "spec: ", "stage: ", "S-n
    claimed by ", "S-n unclaimed by "), then every claim line (S-6 R4, D-214), then
    every "spec: " line, only on exit 0; rk list; after a compact the compare line and
    rk recent (its rows beyond RECENT_N are spares, DB-157). `repo`: the --repo
    words each command gets ([] = rk's own lookup from the current folder)."""
    out: list[str] = []
    rc, d = run(["doctor", "--start", *repo], False)
    d = d.rstrip("\n")
    if rc == 0 and d:
        lines: list[str] = d.split("\n")
        claim: list[str] = [
            ln for ln in lines
            if ln.startswith("stage: ") or re.match(r"S-[0-9]+ (un)?claimed by ", ln)
        ]
        spec: list[str] = [ln for ln in lines if ln.startswith("spec: ")]
        kit: list[str] = [ln for ln in lines if ln not in claim and ln not in spec]
        out.append("\n".join(kit[:3] + claim + spec) + "\n")
    out.append(run(["list", *repo], True)[1])
    if post:
        out.append(COMPARE + "\n")
        out.append(run(["recent", "-n", str(RECENT_N + RECENT_SPARE), *repo], True)[1])
    return "".join(out)


def start_block(
    run: Run, repo: Path, sid: str, mode: str, clear: bool, budget: int,
    given: bool = True,
) -> tuple[str, Confirm | None]:
    """(the start block (I4) within `budget` characters, the confirm of its session
    block): the ledger lines, then the session block (mode post: after a compact;
    clear: a /clear start), each thing said once. `given`: --repo was named (the
    ledger commands get it too)."""
    today: str = _ledger_lines(
        run, mode == "post", ["--repo", str(repo)] if given else []
    )
    how: str = "compact" if mode == "post" else "clear" if clear else "start"
    text, confirm = _recall(
        "session_block", budget - len(_cut_recent(today.split("\n"))), repo, sid, how
    )
    today, text = _once(today, text, repo)  # what the session block says, once
    today = _fit_recent(today, budget - (len(text) + 1 if text else 0))
    block: str = today + (text + "\n" if text else "")
    if len(block) > budget:  # a budget under the ledger lines: cut at a line end
        block = _fit(block, budget)
        return block + "\n" if block else "", None  # the session block was cut
    return block, confirm


def _verb_line() -> str:
    """The verb line of the detected harness (harness.py, I3), the first line of the
    start block; '' when harness.py cannot say (a start block never fails for it)."""
    try:
        return str(harness.verb_line(harness.detect()))
    except Exception:  # noqa: BLE001 - no line rather than no start block
        return ""


def _rules_line(repo: Path) -> str:
    """Where the rule files of ledger repo `repo` are that the current folder's linked
    worktree lacks, when pm/ is local only: AGENTS.md and pm/kinds/ are not in git
    then. '' elsewhere, when it lacks none, and when it cannot be told."""
    try:
        top: Path | None = project.place.checkout(Path.cwd().resolve())
        if top is None:
            return ""
        main: Path = project.place.main_checkout(top)
        if (main == top or main != repo.resolve()
                or project.config.read_config(main)["pm"] != "local"):
            return ""
        files: list[Path] = [
            main / "AGENTS.md", *sorted((main / "pm" / "kinds").glob("*.md"))
        ]
        names: str = ", ".join(
            str(p) for p in files
            if p.is_file() and not (top / p.relative_to(main)).is_file()
        )
    except Exception:  # noqa: BLE001 - no line rather than no start block
        return ""
    return f"rules (not in this worktree, read them there): {names}" if names else ""


def _hook_line(repo: Path) -> str:
    """That this clone lacks the commit hook (git brings it into none) and what installs
    it; '' when it is there, when the hook is the user's own, and when it cannot be
    told."""
    try:
        if git.commit_hook.hook_state(repo).state != "missing":
            return ""
    except Exception:  # noqa: BLE001 - no line rather than no start block
        return ""
    return (
        "commit hook missing in this clone, so commits do not name their task: rk sync "
        "--write"
    )


# ---- the commands -------------------------------------------------------------------


def _moved(repo: Path, budget: int) -> tuple[str, Confirm]:
    """(the lines on entries whose number changed (T-501) that this computer's user was
    not told yet, as many as fit in `budget` characters; the call that counts them
    told)."""
    said: dict[str, str] = importing.notices.untold(repo)
    text: str = _fit("\n".join(said), budget)
    keys: list[str] = [said[x] for x in text.split("\n")] if text else []
    return text and text + "\n", lambda: importing.notices.told(repo, keys)


def _sid() -> str:
    """The id of the calling session, '' for none (the one lookup)."""
    return str(project.session.session_id())


def _repo(given: str | None) -> Path | None:
    """--repo as given (recall gets the path the hook names), else rk's own lookup;
    None outside a ledger repo."""
    if given:
        repo: Path = Path(given)
    else:
        try:
            repo = project.place.find_repo(Path.cwd())
        except Exception:  # noqa: BLE001 - no ledger: nothing to say
            return None
    return repo if project.place.has_ledger(repo) else None


def _parser(cmd: str) -> argparse.ArgumentParser:
    """The options of rk session-start or rk pointers."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog=f"rk {cmd}", allow_abbrev=False
    )
    p.add_argument("--repo", help="dir holding pm/ledger.jsonl (default: found from "
                   "the current folder)")
    p.add_argument("--budget", type=int, default=constants.CEILING,
                   help=f"most characters printed (default {constants.CEILING})")
    if cmd == "session-start":
        p.description = (
            "Print the session start block: the list of the user's corrections (rk pin "
            "--correction), the verb line (rk caps), in a worktree "
            "without the rule files where they are, doctor --start, rk list, after a "
            "compaction (--mode post) the newest entries, then the session's focus. "
            "Nothing outside a ledger repo; exit 0."
        )
        p.add_argument("--mode", choices=("start", "post", "helper"), default="start",
                       help="post: after a compact; helper: after a compact of a "
                       "helper, only the user's corrections and, in a worktree "
                       "without the rule files, where they are (DB-367)")
        p.add_argument("--clear", action="store_true",
                       help="a start after /clear: the session block forgets what "
                       "this session was shown")
    else:
        p.description = (
            "Print the decision pointers for a prompt read on stdin (it starts the "
            "session's turn, also when it is empty) or for a file (--kind file, its "
            "path in --path or on stdin), or, once per turn, the line that stops a "
            "question to the user until the session searched the ledger (--kind ask); "
            "at most --budget characters, or nothing; exit 0."
        )
        p.add_argument("--kind", choices=POINTER_KINDS, required=True)
        p.add_argument("--path", default="", help="the file, relative to the repo")
    return p


def _session_start(
    a: argparse.Namespace, repo: Path, run: Run
) -> tuple[str, list[Confirm | None]]:
    """What rk session-start prints, and what marks it as shown."""
    lines: tuple[str, ...] = (_verb_line(), _rules_line(repo), _hook_line(repo))
    head: str = "".join(f"{x}\n" for x in lines if x)
    room: int = a.budget - len(head)
    if room <= 0:  # a budget the lines do not fit in: none, the block as ever
        head, room = "", a.budget
    found, confirm = start_block(
        run, repo, _sid(), a.mode, a.clear, room, bool(a.repo)
    )
    news, told = _moved(repo, room // 4)  # after the block: its rk list repairs
    if len(news) + len(found) > room:
        found, confirm = _fit(found, room - len(news)) + "\n", None
    return head + news + found, [confirm, told]


def _at_once(text: str) -> int:
    """Writes `text` out, so that the hook has it even when what follows hangs; its
    length."""
    sys.stdout.write(text)
    sys.stdout.flush()
    return len(text)


def _corrections(repo: Path, budget: int) -> str:
    """The list of the user's corrections, the first thing at a start and after a
    compact. While the index is held or not built yet they come from the lines, less
    than a second later. '' when the list is empty, one line when it cannot be read.
    """
    text: str = persistence.reading.read(repo, budget - 1)
    return text and text + "\n"


def _handoffs(a: argparse.Namespace, run: Run) -> str:
    """At a start that a hook asks for (RK_HOOK_CALL, the hook's folder): the lines on
    the newest handoff file of each open stage. '' for anyone else, and when they
    cannot be told: the start block comes all the same."""
    root: str = os.environ.get("RK_HOOK_CALL", "")
    if not root or a.mode != "start" or not _sid():
        return ""
    try:
        rc, stages = run(["token", "--stages", *(["--repo", a.repo] * bool(a.repo))],
                         False)
        lines: list[str] = hook.handoff_files.stage_handoffs(
            stages if rc == 0 else "", root, _sid()
        )
    except Exception:  # noqa: BLE001 - no line rather than no start block
        return ""
    return "".join(f"{x}\n" for x in lines)


def _pointers(a: argparse.Namespace, repo: Path) -> tuple[str, list[Confirm | None]]:
    """What rk pointers prints, and what marks it as shown."""
    if a.kind == "ask":
        found, confirm = _recall("ask_first", a.budget, repo, _sid())
    elif a.kind == "file":  # the hook sends the path on stdin (DB-173)
        path: str = a.path or _stdin().rstrip("\r\n")
        found, confirm = _recall("file_pointers", a.budget, repo, _sid(), path)
    else:
        found, confirm = _recall("prompt_pointers", a.budget, repo, _sid(), _stdin())
    found = found and found + "\n"
    if a.kind != "prompt":
        return found, [confirm]
    if not found and sqlite.current.is_behind(repo) and (why := _not_read(repo)):
        return (why + "\n") * (len(why) < a.budget), []
    news, told = _moved(repo, a.budget)
    if len(news) + len(found) > a.budget:  # the pointers wait for the next one
        found, confirm = "", None
    return news + found, [confirm, told]


def _not_read(repo: Path) -> str:
    """The line on why the index still lacks lines after a prompt has looked, "" when
    another session is just taking them in."""
    if _gave_up():  # what was read is lost, and the next prompt would begin anew
        return BEHIND
    try:
        jsonl.weekly.form_of(repo)
    except ledger.errors.LedgerError:
        return BROKEN
    return ""


def _in_the_way(repo: Path, cmd: str) -> str:
    """The line on what keeps this hook from the ledger, "" for nothing. It is kept in
    weekly files and has no index yet, and to build it takes longer than the hook may: a
    prompt or an edit never does it, a session start up to BUILD_MAX bytes. Or the
    ledger is refused: a session start says that with all the rest. `Unmoved` for one of
    an older form."""
    try:
        if sqlite.current.is_built(repo, jsonl.weekly.weekly(repo)):
            return ""
        sizes: list[int] = [size for size, _ in jsonl.weekly.week_files(repo).values()]
    except jsonl.weekly.Unmoved:
        raise
    except ledger.errors.LedgerError:
        return BROKEN if cmd == "pointers" else ""
    return NOT_BUILT if cmd == "pointers" or sum(sizes) > BUILD_MAX else ""


def _stdin() -> str:
    """Stdin to its end, as UTF-8 text."""
    return sys.stdin.buffer.read().decode("utf-8", "replace")


def _answer(
    a: argparse.Namespace, cmd: str, repo: Path, run: Run
) -> tuple[str, list[Confirm | None]]:
    """What the ledger of `repo` has for the hook, and what marks it as shown. `Unmoved`
    for a ledger of an older form."""
    if why := _in_the_way(repo, cmd):
        # not for a question to the user, which any text would stop, nor at each edit
        tells: bool = cmd == "session-start" or a.kind == "prompt"
        return why + "\n" if tells and _fit(why + "\n", a.budget) else "", []
    if cmd != "session-start":
        return _pointers(a, repo)
    a.budget -= _at_once(_corrections(repo, a.budget))
    if a.mode == "helper":  # its brief can cite the rule files
        rules: str = _rules_line(repo)
        return rules + "\n" if 0 < len(rules) < a.budget else "", []
    a.budget -= _at_once(_handoffs(a, run))
    return _session_start(a, repo, run)


def main(argv: list[str], run: Run) -> int:
    """`rk session-start ...` / `rk pointers ...`; `run` runs another rk command in
    this process (rk.py's)."""
    a: argparse.Namespace = _parser(argv[0]).parse_args(argv[1:])
    repo: Path | None = _repo(a.repo)
    found: str = ""
    marks: list[Confirm | None] = []
    try:
        if repo is not None:
            found, marks = _answer(a, argv[0], repo, run)
    except jsonl.weekly.Unmoved as err:  # the start says it once, a prompt nothing
        if argv[0] == "session-start":
            found = _fit(f"[rk] {err}{MOVE}", a.budget)
            found = found and found + "\n"
    if found:
        sys.stdout.write(found)
        sys.stdout.flush()
    for mark in marks:  # R9 (DB-131): it counts as shown once it is written out
        _confirm(mark)
    if _gave_up():  # do not wait for it
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)
    return 0

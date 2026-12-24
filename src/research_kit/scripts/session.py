"""rk session-start and rk pointers: the text the plugin's hooks print (I4, I5).

The hooks reach the core only through the rk command (D-288): the start block (the
doctor --start lines, rk list, after a compaction the compare line and the newest
entries, then recall's session block) is composed here, and so are the decision
pointers. Moved from the hooks' rk_hook.py, now hook.py (T-275); the rules are those
of 0.2.10 plus design 3.7. Neither command ever fails a hook: exit 0, at most `--budget`
characters.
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
from types import ModuleType

COMMANDS: tuple[str, ...] = ("session-start", "pointers")  # rk.py dispatches them
CEILING: int = 9500  # characters of one hook's output (Claude Code cuts at 10,000)
RECALL_WAIT: float = 3.0  # seconds rk waits for recall; then it says nothing
# RK_RECALL_WAIT is cut here: a stalled lookup must not get the hook stopped before
# the start block is printed (the hook module's cap; hooks.json gives a hook 30 s)
RECALL_WAIT_MAX: float = 12.0
_LATE: list[bool] = [False]  # a recall call still runs: main() leaves with os._exit
POINTER_KINDS: tuple[str, ...] = ("prompt", "ask", "file")

RUN_ROW_RE: re.Pattern[str] = re.compile(r"(?!S-)([A-Z]+-\d+)\s+running\s")  # rk list
EVENT_ROW_RE: re.Pattern[str] = re.compile(  # rk recent
    r"\d{4}-\d\d-\d\dT\d\d:\d\d \S+ \S+ ([A-Z]+-\d+) running: "
)
RECENT_N: int = 15  # rows of rk recent after a compact
# rk recent is asked for RECENT_SPARE more: the rows _once drops (at most the running
# part's lines, recall.LIST_MAX = 8) are filled from older events (DB-157)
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


# rk.py's loader of a file next to it (`_load_sibling`); rk.py's `_session` puts it
# here when it loads this file (DB-172: one copy of the load-by-path code)
LOAD: list[Callable[[str, str], ModuleType]] = []


def _sibling(name: str, file: str) -> ModuleType:
    """`file` next to this file, as module `name`, through rk.py's loader; a clear
    ImportError when this file was loaded some other way (crit5 m2)."""
    if not LOAD:
        raise ImportError(
            f"session.py needs rk.py's loader for {file}: load it with rk._session()"
        )
    return LOAD[0](name, file)


# ---- recall, held to a wait and a budget ---------------------------------------


def _fit(text: str, budget: int) -> str:
    """`text` cut at a line end to `budget` characters, its printed newline counted."""
    text = text.rstrip("\n")
    if len(text) < budget:
        return text
    cut: str = text[:max(budget - 1, 0)]
    return cut[:cut.rfind("\n")] if "\n" in cut else ""


def _wait() -> float:
    """RECALL_WAIT, or RK_RECALL_WAIT (seconds, at most RECALL_WAIT_MAX) when that
    is a finite number above zero (nan, inf, 0, a negative number or text:
    RECALL_WAIT)."""
    try:
        wait: float = float(os.environ.get("RK_RECALL_WAIT", ""))
    except ValueError:
        return RECALL_WAIT
    return min(wait, RECALL_WAIT_MAX) if 0 < wait < float("inf") else RECALL_WAIT


def _recall(
    func: str, budget: int, *args: object
) -> tuple[str, Callable[[], None] | None]:
    """(recall.<func>(*args, budget) fit to `budget`, the confirm that marks it
    shown); ('', None) when recall.py is missing, raises, exits, returns no str or
    takes over the wait (R12: rk never fails or changes the hook's output because
    of recall). Its stdout and stderr are held while it runs. Recall marks what it
    showed only when told (DB-131): the caller runs the confirm once the text is
    written out; it is None when the text was cut (not all of it is shown)."""
    if budget <= 1 or not Path(__file__).with_name("recall.py").is_file():
        return "", None
    # [text, the module's confirm]; text None: nothing came back (failure, too slow)
    box: list[object] = [None, None]

    def run() -> None:
        try:
            mod: ModuleType = _sibling("rk_recall", "recall.py")
            mod.DEFER = True  # pyrefly: ignore[missing-attribute] -- loaded by path
            getattr(mod, "PENDING", []).clear()  # a stub recall has none
            box[1] = getattr(mod, "confirm", None)
            # the printed newline counts: recall may fill up to budget - 1 characters
            box[0] = getattr(mod, func)(*args, budget - 1)
        except BaseException:  # SystemExit and KeyboardInterrupt in recall too
            box[0] = None

    out, err = sys.stdout, sys.stderr
    sys.stdout = sys.stderr = io.StringIO()
    # ponytail: a call over the wait is abandoned, not killed (Python cannot kill a
    # thread); main() then leaves with os._exit. What it prints after that is lost.
    t: threading.Thread = threading.Thread(target=run, daemon=True)
    try:
        t.start()
        t.join(_wait())
    finally:
        sys.stdout, sys.stderr = out, err
    if t.is_alive():
        _LATE[0] = True
        return "", None
    res: object = box[0]
    if not isinstance(res, str):
        return "", None
    text: str = _fit(res, budget)
    confirm: object = box[1]  # of the module this call loaded
    whole: bool = text == res.rstrip("\n")  # only a text printed whole counts
    return text, confirm if whole and callable(confirm) else None


def _confirm(confirm: Callable[[], None] | None) -> None:
    if confirm is not None:
        try:
            confirm()
        except Exception:  # noqa: BLE001 - a lost mark only repeats a pointer
            pass


# ---- the start block -----------------------------------------------------------


def _cut_recent(lines: list[str]) -> str:
    """`lines` joined, with the rk recent rows after the first RECENT_N left out."""
    out: list[str] = []
    n: int = 0
    for ln in lines:
        if RECENT_ROW_RE.match(ln):
            n += 1
            if n > RECENT_N:
                continue
        out.append(ln)
    return "\n".join(out)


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


def _prefix_types(repo: Path) -> dict[str, str]:
    """{id prefix: type} of the repo (rk's own table, pm/kinds included); {} when it
    cannot be read."""
    try:
        types: dict[str, str] = _sibling("rk_ledger", "ledger.py").known_types(repo)
    except Exception:  # noqa: BLE001 - the header then keeps rk's own counts
        return {}
    return {p: t for t, p in types.items()}


def _recount(head: str, gone: list[str], repo: Path) -> str:
    """rk list's header `head` without the running entries `gone` (DB-157): open and
    running less len(gone), each type's count less its entries (a type at 0 leaves)."""
    m: re.Match[str] | None = LIST_HEAD_RE.fullmatch(head)
    if m is None or not gone:
        return head
    kinds: dict[str, str] = _prefix_types(repo)
    less: dict[str, int] = {}
    for i in gone:
        t: str = kinds.get(i.split("-")[0], "")
        less[t] = less.get(t, 0) + 1
    parts: list[str] = []
    for p in m.group(4).split(", ") if m.group(4) else []:
        t, _, c = p.rpartition(" ")
        if t and c.isdigit():
            c = str(int(c) - less.get(t, 0))
            if c == "0":
                continue
            p = f"{t} {c}"
        parts.append(p)
    out: str = (
        f"open {int(m.group(1)) - len(gone)} "
        f"(running {int(m.group(2)) - len(gone)}{m.group(3) or ''})"
    )
    return out + (": " + ", ".join(parts) if parts else "")


def _once(today: str, text: str, repo: Path) -> tuple[str, str]:
    """(today, text) with nothing said twice (DB-129, DB-130): a task that the session
    block's `running` part lists leaves today's open list and newest entries, and the
    session block's own `stage:` line goes when today's block names the stage. The
    open list's header then counts what is left, and the newest entries keep RECENT_N
    rows from older ones (DB-157)."""
    lines: list[str] = text.split("\n")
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

    def dup(ln: str) -> bool:
        found: list[re.Match[str] | None] = [
            rx.match(ln) for rx in (RUN_ROW_RE, EVENT_ROW_RE)
        ]
        return any(x is not None and x.group(1) in listed for x in found)

    old: list[str] = [ln for ln in today.split("\n") if not dup(ln)]
    gone: list[str] = [
        m.group(1) for ln in today.split("\n") if dup(ln)
        for m in [RUN_ROW_RE.match(ln)] if m is not None
    ]
    old = [ln if LIST_HEAD_RE.fullmatch(ln) is None else _recount(ln, gone, repo)
           for ln in old]
    if any(ln.startswith("stage: ") for ln in old):
        for i, ln in enumerate(lines[:3]):
            if ln.startswith("stage: "):
                del lines[i]
                break
    return _cut_recent(old), "\n".join(lines)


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
) -> tuple[str, Callable[[], None] | None]:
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


# ---- numbers that changed (T-501) ------------------------------------------------


def _moved(repo: Path, budget: int) -> tuple[str, Callable[[], None]]:
    """(the lines on entries whose number changed that this computer's user was not
    told yet, as many as fit in `budget` characters; the call that counts them told)."""
    led: ModuleType = _sibling("rk_ledger", "ledger.py")
    said: dict[str, str] = led.untold(repo)
    text: str = _fit("\n".join(said), budget)
    keys: list[str] = [said[x] for x in text.split("\n")] if text else []
    return text and text + "\n", lambda: led.told(repo, keys)


# ---- the commands ---------------------------------------------------------------


def _verb_line() -> str:
    """The verb line of the detected harness (caps.py, I3), the first line of the
    start block; '' when caps.py cannot say (a start block never fails for it)."""
    try:
        caps: ModuleType = _sibling("rk_caps", "caps.py")
        return str(caps.verb_line(caps.detect()))
    except Exception:  # noqa: BLE001 - no line rather than no start block
        return ""


def _rules_line(repo: Path) -> str:
    """Where the rule files of ledger repo `repo` are that the current folder's linked
    worktree lacks, when pm/ is local only: AGENTS.md and pm/kinds/ are not in git
    then. '' elsewhere, when it lacks none, and when it cannot be told."""
    try:
        led: ModuleType = _sibling("rk_ledger", "ledger.py")
        here: Path = Path.cwd().resolve()
        top: Path = next(
            d for d in (here, *here.parents) if os.path.lexists(d / ".git")
        )
        main: Path = led._main_checkout(top)
        if (main == top or main != repo.resolve()
                or led.read_config(main)["pm"] != "local"):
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


def _sid() -> str:
    return str(_sibling("rk_ledger", "ledger.py").session_id())  # the one lookup


def _repo(given: str | None) -> Path | None:
    """--repo as given (recall gets the path the hook names), else rk's own lookup;
    None outside a ledger repo."""
    if given:
        repo: Path = Path(given)
    else:
        try:
            repo = _sibling("rk_ledger", "ledger.py").find_repo(Path.cwd())
        except Exception:  # noqa: BLE001 - no ledger: nothing to say
            return None
    return repo if (repo / "pm" / "ledger.jsonl").is_file() else None


def _parser(cmd: str) -> argparse.ArgumentParser:
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog=f"rk {cmd}", allow_abbrev=False
    )
    p.add_argument("--repo", help="dir holding pm/ledger.jsonl (default: found from "
                   "the current folder)")
    p.add_argument("--budget", type=int, default=CEILING,
                   help=f"most characters printed (default {CEILING})")
    if cmd == "session-start":
        p.description = (
            "Print the session start block: the verb line (rk caps), in a worktree "
            "without the rule files where they are, doctor --start, rk list, after a "
            "compaction (--mode post) the newest entries, then the session's focus. "
            "Nothing outside a ledger repo; exit 0."
        )
        p.add_argument("--mode", choices=("start", "post"), default="start")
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


def main(argv: list[str], run: Run) -> int:
    """`rk session-start ...` / `rk pointers ...`; `run` runs another rk command in
    this process (rk.py's)."""
    a: argparse.Namespace = _parser(argv[0]).parse_args(argv[1:])
    repo: Path | None = _repo(a.repo)
    found: str = ""
    confirm: Callable[[], None] | None = None
    news: str = ""
    told: Callable[[], None] | None = None
    if repo is not None and argv[0] == "session-start":
        head: str = "".join(
            f"{x}\n" for x in (_verb_line(), _rules_line(repo)) if x
        )
        room: int = a.budget - len(head)
        if room <= 0:  # a budget the lines do not fit in: none, the block as ever
            head, room = "", a.budget
        found, confirm = start_block(
            run, repo, _sid(), a.mode, a.clear, room, bool(a.repo)
        )
        news, told = _moved(repo, room // 4)  # after the block: its rk list repairs
        if len(news) + len(found) > room:
            found, confirm = _fit(found, room - len(news)) + "\n", None
        found = head + news + found
    elif repo is not None:
        if a.kind == "ask":
            found, confirm = _recall("ask_first", a.budget, repo, _sid())
        else:
            found, confirm = (  # the hook sends the path on stdin (DB-173)
                _recall("file_pointers", a.budget, repo, _sid(), a.path or (
                    sys.stdin.buffer.read().decode("utf-8", "replace").rstrip("\r\n")
                ))
                if a.kind == "file" else _recall(
                    "prompt_pointers", a.budget, repo, _sid(),
                    sys.stdin.buffer.read().decode("utf-8", "replace"),
                )
            )
        found = found and found + "\n"
        if a.kind == "prompt":
            news, told = _moved(repo, a.budget)
            if len(news) + len(found) > a.budget:  # the pointers wait for the next one
                found, confirm = "", None
            found = news + found
    if found:
        sys.stdout.write(found)
        sys.stdout.flush()
    _confirm(confirm)  # R9 (DB-131): it counts as shown once it is written out
    _confirm(told)
    if _LATE[0]:  # a recall call still runs (maybe inside an import): do not wait
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)
    return 0

"""The handoff and state files of a session, and `rk handoff snapshot`.

A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import contextlib
import os
import re
import signal
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from research_kit.scripts import hook, ledger

# rk in this process (rk.py `_inproc`): argv, merge its stderr -> code, output
Run = Callable[[list[str], bool], tuple[int, str]]
WALK_TIME: float = 2.0  # seconds find_files looks through a project without pm/
# handoff-<date>[-<token>].md, auto-<UTC stamp>[-<token>].md (S-6 R7: token = the code
# of the session's claimed stage, else its short token, `sid_token`; no token: an
# older kit's file)
HANDOFF_RE: re.Pattern[str] = re.compile(
    r"handoff-[0-9]{4}-[0-9]{2}-[0-9]{2}(?:-([A-Za-z0-9_.-]+))?\.md"
)
AUTO_RE: re.Pattern[str] = re.compile(
    r"auto-[0-9]{8}T[0-9]{6}Z(?:-([A-Za-z0-9_.-]+))?\.md"
)
PRUNE: frozenset[str] = frozenset(
    {".git", "node_modules", ".build", ".worktrees", ".venv", "WASTE"}
)

# ---- handoff and state files --------------------------------------------------------


def compact_dir(root: str) -> Path:
    """The folder of the handoff and state files of the session's project; in a linked
    worktree the main checkout's, also of a project with a pm/ but without a ledger."""
    repo: Path | None = hook.base.repo_of(root)
    top: Path | None = ledger.project.place.checkout(Path(os.path.abspath(root)))
    if repo is None and top is not None:
        main: Path | None = ledger.project.place.main_of(top)
        repo = main if main and os.path.isdir(main / "pm") else None
    return _compact_in(repo or root)


def _compact_in(folder: str | Path) -> Path:
    """The folder of the handoff and state files below `folder`."""
    return Path(folder) / "pm" / "handoffs" / "compact"


def has_pm(root: str) -> bool:
    """The session's project has a pm/ folder."""
    return os.path.isdir(compact_dir(root).parents[1])


def file_token(call: hook.base.Call, root: str, sid: str) -> str:
    """This session's file token (`rk token`: its claimed stage's code, else its
    short token, `sid_token`); the short token when rk cannot tell (no ledger, an
    older rk); '' without an id."""
    if not sid:
        return ""
    return _token_of(*call.rk(["token"], root, merge=False, sid=sid), sid)


def _token_of(rc: int, out: str, sid: str) -> str:
    """The token that `rk token` answered for session `sid`, else its short token."""
    tok: str = out.strip() if rc == 0 else ""
    return tok if re.fullmatch(r"[A-Za-z0-9_.-]+", tok) else hook.base.sid_token(sid)


def find_files(root: str, pat: re.Pattern[str]) -> list[tuple[str, str, float]]:
    """(path, token or '', mtime) of each file whose name fully matches `pat`, in
    pm/handoffs/compact/ only when the project has pm/ (DB-95), else anywhere near
    `root` (`_walk`). In a linked worktree also in its own pm/: an agent may have
    written its file there. Symlinks skipped."""
    found: list[str] = []
    if has_pm(root):
        for d in dict.fromkeys((compact_dir(root), _compact_in(root))):
            with contextlib.suppress(OSError):
                found += [str(d / n) for n in os.listdir(d)]
    else:
        found = _walk(root)
    out: list[tuple[str, str, float]] = []
    for p in found:
        m: re.Match[str] | None = pat.fullmatch(os.path.basename(p))
        if m is None or os.path.islink(p):
            continue
        with contextlib.suppress(OSError):
            out.append((p, m.group(1) or "", os.stat(p).st_mtime))
    return out


def _walk(root: str) -> list[str]:
    """The files within 4 levels of `root` (the folder the project names), outside
    PRUNE; it ends after WALK_TIME with what it has found (a huge project, a slow
    disk)."""
    found: list[str] = []
    by: float = time.monotonic() + WALK_TIME
    for w, dirs, names in os.walk(root):
        if time.monotonic() > by:
            break
        depth: int = 0 if w == root else os.path.relpath(w, root).count(os.sep) + 1
        dirs[:] = [] if depth >= 3 else [x for x in dirs if x not in PRUNE]
        found += [os.path.join(w, n) for n in names]
    return found


def pick(
    files: list[tuple[str, str, float]], mine: set[str], legacy: bool = True
) -> tuple[str, float]:
    """The newest (mtime; a tie: the later name) file tagged with a token in
    `mine`; none: when `legacy`, the newest without a token (an older kit's);
    ('', 0) when neither."""
    hits: list[tuple[str, str, float]] = [x for x in files if x[1] in mine]
    if not hits and legacy:
        hits = [x for x in files if x[1] == ""]
    if not hits:
        return "", 0.0
    best: tuple[str, str, float] = max(hits, key=lambda x: (x[2], x[0]))
    return best[0], best[2]


def minute(t: float) -> str:
    """Time `t` as a text names it, to the minute."""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def auto_head(data: dict[str, object]) -> str:
    """What the post lines need to know of a PreCompact input: `trigger: auto|manual`
    and, for a teammate's compact, `agent: <its id>`; '' when it names neither."""
    trigger: str = hook.base.field(data, "trigger")
    agent: str = hook.base.field(data, "agent_id")
    return (f"trigger: {trigger}\n" if trigger in ("auto", "manual") else "") + (
        f"agent: {agent}\n" if re.fullmatch(r"[A-Za-z0-9_-]+", agent) else ""
    )


def newest_auto(root: str, mine: set[str]) -> tuple[str, bool]:
    """The newest auto-*.md of this session (`pick`), only if written within the
    hour (by this compact's pre), and whether that compact was automatic; else
    ("", False). A session with an id takes only a file with its token: a token-less
    one is a session without an id's (DB-113 F4). A teammate's compact writes under
    the lead's token: a file that names its agent does not count."""
    fresh: list[tuple[str, str, float]] = []
    auto: set[str] = set()
    for f in find_files(root, AUTO_RE):
        if time.time() - f[2] >= 3600:
            continue
        try:
            with open(f[0], encoding="utf-8", errors="replace") as fh:
                head: list[str] = [fh.readline().rstrip("\n") for _ in range(3)][1:]
        except OSError:
            continue
        if not any(ln.startswith("agent: ") for ln in head):
            fresh.append(f)
            auto |= {f[0]} if "trigger: auto" in head else set()
    p, _ = pick(fresh, mine, legacy=not mine)
    return p, p in auto


def brief_of(root: str, name: str) -> str:
    """The newest brief that rk task-brief wrote for teammate `name`, '' for none: in
    the report folder of a stage or, for a task without one, of a session (`reports_dir`
    in agents/brief.py)."""
    pm: Path = Path(hook.base.repo_of(root) or root) / "pm"
    found: list[tuple[float, str]] = []
    for folder in ("stages/*/notes/team", "logs/team/*"):
        for p in pm.glob(f"{folder}/{name}-brief-*.md"):
            with contextlib.suppress(OSError):
                found.append((p.stat().st_mtime, str(p)))
    return max(found)[1] if found else ""


def stage_handoffs(stages: str, root: str, sid: str) -> list[str]:
    """Start of a session that claims no stage (S-6 R8): for each open stage with
    a handoff file of its code, one line naming the newest and the take-over. `stages`:
    what `rk token --stages` prints. rk session-start calls this (start_text.py)."""
    rows: list[list[str]] = [ln.split() for ln in stages.splitlines()]
    rows = [r for r in rows if len(r) == 3]  # stage, its code, who claims it
    if any(who == hook.base.sid_token(sid) for _, _, who in rows):
        return []  # it has a claim: its own files are found by its token
    files: list[tuple[str, str, float]] = find_files(root, HANDOFF_RE)
    lines: list[str] = []
    for stage, code, _ in rows:
        p, m = pick(files, {code}, legacy=False)
        if p:
            lines.append(
                f"handoff {stage} {code}: {p} (modified {minute(m)}); take over: "
                f"rk stage-claim {stage}"
            )
    return lines


# ---- the state file: rk handoff snapshot --------------------------------------------

# Its parts are made and written one after the other, so that a hang or a fault costs
# one part and never the file, which is all that is left of a session without a handoff
# file. What one part may take of RK_TIMEOUT:
PART_SHARE: float = 0.4


class _Late(BaseException):
    """A part ran out of its time; no `except Exception` of rk keeps it."""


@contextlib.contextmanager
def _bounded() -> Iterator[None]:
    """Ends the block with _Late after PART_SHARE of RK_TIMEOUT. Windows has no such
    alarm: there the hook's limit ends rk, and the hook writes what is missing."""
    if not hasattr(signal, "SIGALRM"):
        yield
        return

    def late(signum: int, frame: object) -> None:
        """Ends the part."""
        raise _Late

    before = signal.signal(signal.SIGALRM, late)
    signal.setitimer(signal.ITIMER_REAL, PART_SHARE * hook.base.RK_TIMEOUT)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


def _add(f: Path, text: str) -> None:
    """Appends `text` to the state file `f`, which is then on disk."""
    with f.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _new_file(root: str, tok: str, head: str) -> Path:
    """pm/handoffs/compact/auto-<UTC stamp>[-<token>].md with its title and `head`,
    lines for `newest_auto` (`auto_head`)."""
    d: Path = compact_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    now: time.struct_time = time.gmtime()
    tail: str = f"-{tok}" if tok else ""
    f: Path = d / f"auto-{time.strftime('%Y%m%dT%H%M%SZ', now)}{tail}.md"
    f.write_text("", encoding="utf-8")
    _add(f, f"# Auto state {time.strftime('%Y-%m-%d %H:%M:%S', now)} UTC (written by "
            f"rk handoff snapshot, not hand-kept)\n{head}")
    return f


def _fill(f: Path, parts: list[tuple[str, str, Callable[[], str]]]) -> None:
    """Adds each part (title, the program it is from, what makes its text) to `f`."""
    for title, who, make in parts:
        _add(f, f"## {title}\n")  # first: a killed rk shows how far it came
        try:
            with _bounded():
                text: str = make()
        except _Late:
            text = f"({who} did not answer in time: nothing from {who} here)\n"
        except Exception:  # noqa: BLE001 - the fault of one part, not of the file
            text = f"({who} failed: nothing from {who} here)\n"
        _add(f, text)


def _rk_part(run: Run, args: list[str]) -> str:
    """`rk <args>` output for the state file, with a line when it failed."""
    rc, out = run(args, True)
    return f"{out}(rk {args[0]} failed, exit {rc})\n" if rc else out


def _git_part(root: str) -> str:
    """`git status --short` for the state file, or a line that says why there is
    none, not git's text."""
    # LC_ALL=C: the "not a git repository" test below reads git's English text
    rc, out = hook.base.Call().run(
        ["git", "-C", root, "status", "--short"],
        root,
        env={**os.environ, "LC_ALL": "C"},
    )
    if rc == 0:
        return out
    if rc == 124:
        return "(git did not answer in time: nothing from git here)\n"
    if rc == 127:
        return "(git not found: nothing from git here)\n"
    if "not a git repository" in out:
        return "(no git repository here: nothing from git)\n"
    return f"(git status failed, exit {rc}: nothing from git here)\n"


def state_file(call: hook.base.Call, root: str, sid: str, head: str) -> str:
    """For `rk hook pre-compact`: one `rk handoff snapshot` writes the state file; its
    path, '' when none could be written (any failure is silent). What a hung or broken
    rk left out, the hook says in the file, which it writes itself when rk wrote
    none."""
    rc, out = call.rk(
        ["handoff", "snapshot"], root, merge=False, sid=sid, stdin=head,
        most=2 * hook.base.RK_TIMEOUT,
    )
    told: list[str] = [x for x in out.splitlines(True) if x.endswith("\n")]
    path: str = told[-1].rstrip("\n") if told else ""
    if rc == 0:
        return path
    if not os.path.isfile(path):  # what a failing rk says is no path
        path = ""
    why: str = {
        124: "did not answer in time", 127: "could not be started",  # DB-199, DB-233
    }.get(rc, f"failed, exit {rc}")
    git: tuple[str, str, Callable[[], str]] = (
        "git status --short", "git", lambda: _git_part(root)
    )
    try:
        if path:
            f: Path = Path(path)
            _add(f, f"(rk {why}: nothing more from rk here)\n")
            if f"## {git[0]}\n" not in f.read_text(encoding="utf-8", errors="replace"):
                _fill(f, [git])
        else:
            f = _new_file(root, hook.base.sid_token(sid), head)
            note: str = f"(rk {why}: nothing from rk here)\n"
            _fill(f, [
                ("rk list", "rk", lambda: note),
                ("rk recent -n 30", "rk", lambda: note), git,
            ])
    except OSError:
        return ""
    return str(f)


def snapshot_main(argv: list[str], run: Run) -> int:
    """`rk handoff snapshot [--token TOK]`: write the state file of this repo (the
    ledger repo found from CLAUDE_PROJECT_DIR or the current folder; in a Codex,
    opencode or Vibe session, `harness_name(cli=True)`, from the current folder only)
    with rk list, rk recent -n 30 (`run`: rk in this process) and git status --short,
    and print its path. TOK defaults to this session's token (`rk token` for the first
    of RK_SESSION_ID, OPENCODE_SESSION_ID, CODEX_THREAD_ID, CLAUDE_CODE_SESSION_ID),
    none without a session id. A hook (RK_HOOK_CALL) gives the lines under the title
    on stdin and reads the path as soon as there is a file. Exit 1 when there is no
    ledger or the file cannot be written, 2 for a bad call."""
    if argv != ["snapshot"] and not (
        len(argv) == 3 and argv[:2] == ["snapshot", "--token"]
    ):
        print("usage: rk handoff snapshot [--token TOK]", file=sys.stderr)
        return 2
    if argv[2:] and not re.fullmatch(  # not --help
        r"[A-Za-z0-9_.][A-Za-z0-9_.-]*", argv[2]
    ):
        print("error: --token takes letters, digits, . _ - (not first)",
              file=sys.stderr)
        return 2
    # a Codex, opencode or Vibe tool shell inherits a Claude Code shell's
    # CLAUDE_PROJECT_DIR (F5, S31)
    root: str | None = hook.base.ledger_root(
        os.getcwd() if hook.base.harness_name(cli=True) in hook.constants.STDIN_CWD
        else os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    )
    if root is None:
        print("error: no ledger here (pm/ledger.jsonl): nothing written",
              file=sys.stderr)
        return 1
    hooked: bool = bool(os.environ.get("RK_HOOK_CALL"))
    sid: str = hook.base.env_sid()
    repo: list[str] = ["--repo", str(hook.base.repo_of(root))]
    try:
        # under the short token at first: rk token reads the ledger and may hang
        f: Path = _new_file(
            root, argv[2] if argv[2:] else hook.base.sid_token(sid),
            sys.stdin.read() if hooked else "",
        )
        if hooked:
            print(f, flush=True)
        if sid and not argv[2:]:
            tok: str = hook.base.sid_token(sid)
            with contextlib.suppress(_Late, Exception), _bounded():
                tok = _token_of(*run(["token", *repo], False), sid)
            f = f.replace(f.with_name(f"{f.name[:21]}-{tok}.md"))  # 21: auto-<stamp>
            if hooked:
                print(f, flush=True)
        _fill(f, [
            ("rk list", "rk", lambda: _rk_part(run, ["list", *repo])),
            ("rk recent -n 30", "rk",
             lambda: _rk_part(run, ["recent", "-n", "30", *repo])),
            ("git status --short", "git", lambda: _git_part(root)),
        ])
    except OSError:
        print("error: the state file could not be written", file=sys.stderr)
        return 1
    if not hooked:
        print(f)
    return 0

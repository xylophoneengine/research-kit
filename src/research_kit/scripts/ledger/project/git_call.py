"""One call of git, and the few questions that the lower levels ask it."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from research_kit.scripts import ledger, windows

GIT_READ: frozenset[str] = frozenset(  # the only git subcommands the tool runs
    {"status", "diff", "ls-files", "check-ignore", "show", "rev-parse", "log",
     "patch-id", "grep", "check-attr"}
)

# git environment that would point git at another repo or index (crit6 m1);
# the list of `git rev-parse --local-env-vars`
GIT_LOCAL_ENV: tuple[str, ...] = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT", "GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE",
    "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE", "GIT_INDEX_FILE",
    "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE", "GIT_PREFIX",
    "GIT_SHALLOW_FILE", "GIT_COMMON_DIR",
)


# ---- running git --------------------------------------------------------------------
def run_git(
    repo: Path, args: list[str], stdin: bytes = b""
) -> subprocess.CompletedProcess[bytes] | None:
    """A read-only git command run in `repo`; None when git cannot run."""
    if args[0] not in GIT_READ:
        raise ValueError(f"git {args[0]}: not a read-only command")
    return _git_run(repo, args, stdin)


def git_teardown(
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
        and bool(ledger.constants.GITNAME_RE.match(args[2]))
    )
    if not ok:
        raise ValueError(f"git {' '.join(args)}: not a teardown command")
    return _git_run(repo, args)


def git_commit(
    repo: Path, args: list[str], stdin: bytes = b""
) -> subprocess.CompletedProcess[bytes] | None:
    """One of the git forms rk commit runs beyond GIT_READ: the commit of what is
    staged, or of the files named after --, with the message `stdin`, the weekly files
    into the index and out of it again, the index of named files (never of all) as HEAD
    has them, and git's own word on which lines of a message are trailers; anything else
    raises. The commit takes as long as the project's hooks need."""
    ok: bool = args == ["interpret-trailers", "--no-divider", "--parse"] or (
        args[:5] == ["commit", "-q", "-F", "-", "--"]
        and all(x.startswith(":(literal)") for x in args[5:])
    ) or (
        args[:3] == ["reset", "-q", "--"] and len(args) > 3
        and all(re.match(r":\(top,literal\)[\s\S]", x) for x in args[3:])
    ) or (
        args[:-1] in (["add", "--"], ["reset", "-q", "--"])
        and args[-1].startswith(f"{ledger.constants.DIR_REL}/")
    )
    if not ok:
        raise ValueError(f"git {' '.join(args)}: not a command of rk commit")
    return _git_run(repo, args, stdin, None if args[0] == "commit" else 60)


def _git_exe() -> str | None:
    """The git to run; None without one. On Windows never one of the project
    (windows.exe)."""
    if ledger.constants.WINDOWS:
        return windows.exe("git") or None
    return shutil.which("git")


def _git_run(
    repo: Path, args: list[str], stdin: bytes = b"", seconds: int | None = 60
) -> subprocess.CompletedProcess[bytes] | None:
    """git `args` in `repo` (callers check them: run_git, git_teardown, git_commit);
    None when git cannot run, or needs more than `seconds`."""
    exe: str | None = _git_exe()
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
            input=stdin, capture_output=True, env=env, timeout=seconds,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def skip_reason(repo: Path) -> str:
    """Why the git checks are skipped; '' when git works in `repo`."""
    if _git_exe() is None:
        return "git: no git binary; git checks skipped"
    r: subprocess.CompletedProcess[bytes] | None = run_git(
        repo, ["ls-files", "--", ledger.constants.LEDGER_REL]
    )
    if r is None or r.returncode != 0:
        return "git: not a git repo; git checks skipped"
    return ""


# ---- the repo -----------------------------------------------------------------------
def git_exclude_file(repo: Path) -> Path | None:
    """Absolute path of git's exclude file for `repo` (a linked worktree: the
    main checkout's); None when git cannot run or `repo` is in no git repo."""
    r: subprocess.CompletedProcess[bytes] | None = run_git(
        repo, ["rev-parse", "--git-path", "info/exclude"]
    )
    out: bytes = r.stdout.rstrip(b"\n") if r is not None and r.returncode == 0 else b""
    return (repo / os.fsdecode(out)).resolve() if out else None


def git_prefix(repo: Path) -> str | None:
    """`repo` below the git top level with a trailing slash ("" at the top
    level); None when git cannot run or `repo` is in no git repo."""
    r: subprocess.CompletedProcess[bytes] | None = run_git(
        repo, ["rev-parse", "--show-prefix"]
    )
    if r is None or r.returncode != 0:
        return None
    return os.fsdecode(r.stdout.removesuffix(b"\n"))


def add_line(repo: Path, *rels: str) -> str:
    """The command that takes the paths `rels` of `repo` into the next commit, new and
    deleted files too, to be typed in any folder of the git repo."""
    top: str = f":/{git_prefix(repo) or ''}"
    return " ".join(["git add -A", *(f'"{top}{x}"' for x in rels)])


def git_tracked(repo: Path, rel: str) -> bool:
    """git has a file at or under `rel` in `repo`; False when git cannot run."""
    r: subprocess.CompletedProcess[bytes] | None = run_git(
        repo, ["ls-files", "--", rel]
    )
    return r is not None and r.returncode == 0 and bool(r.stdout)


def git_added_lines(repo: Path, rels: list[str]) -> set[bytes]:
    """Every line that a commit outside the history of HEAD, on another branch or in a
    stash, has put into one of the files `rels`; none when git cannot run. What HEAD had
    and has no more was taken out (git revert, git rm), not left on a branch."""
    # --all knows the last stash only; there is no refs/stash without one
    stashes: subprocess.CompletedProcess[bytes] | None = git_ok(
        repo, ["log", "-g", "--format=%H", "refs/stash", "--"]
    )
    r: subprocess.CompletedProcess[bytes] | None = run_git(repo, [
        "log", "-m", "-p", "--unified=0", "--format=", "--text", "--no-color",
        "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-missing", "--all",
        *(stashes.stdout.decode("ascii").split() if stashes else []),
        "--not", "HEAD", "--", *rels,
    ])
    if r is None or r.returncode != 0:
        return set()
    return {x[1:].strip() for x in r.stdout.split(b"\n") if x.startswith(b"+")}


def ledger_at(
    repo: Path, commit: str, rel: str = ledger.constants.LEDGER_REL
) -> bytes:
    """pm/ledger.jsonl, or another file `rel` of the ledger, as `commit` holds it; b""
    without one."""
    r: subprocess.CompletedProcess[bytes] | None = run_git(
        repo, ["show", f"{commit}:./{rel}"]
    )
    return r.stdout if r is not None and r.returncode == 0 else b""


# ---- commits and branches -----------------------------------------------------------
def git_ok(
    repo: Path, args: list[str]
) -> subprocess.CompletedProcess[bytes] | None:
    """`run_git` result when git ran and exited 0 with output, else None."""
    res: subprocess.CompletedProcess[bytes] | None = run_git(repo, args)
    return res if res is not None and res.returncode == 0 and res.stdout else None

"""Everything that asks git.

A part of the ledger store: __init__.py lists all of them.

Every git command of rk runs through `run_git`, which takes only commands that read, or
through `git_teardown`, which takes the few of rk teardown. What an entry stores of its
work comes from `trace_fields` and `branch_fields`.
"""

from __future__ import annotations

import os
import posixpath
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

from research_kit.scripts import ledger, windows
from research_kit.scripts.ledger import core, git

GIT_READ: frozenset[str] = frozenset(  # the only git subcommands the tool runs
    {"status", "diff", "ls-files", "check-ignore", "show", "rev-parse", "log",
     "patch-id", "grep"}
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
NON_PATH_RE: re.Pattern[str] = re.compile(r"^(doi|arxiv):", re.I)


# ---- what a ref is ------------------------------------------------------------------


def is_path(ref: str) -> bool:
    """A ref that names a file or folder (not a URL, not doi:...)."""
    return "://" not in ref and not NON_PATH_RE.match(ref)


def is_outside(ref: str) -> bool:
    """A stored path ref that breaks in a clone: absolute, or above the root.
    On Windows also /x (rooted, no drive) and C:x (a drive prefix): `repo / ref`
    leaves the repo for both, though Path.is_absolute() is False for them."""
    return is_path(ref) and (
        Path(ref).is_absolute()
        or ref.startswith("/")
        or (ledger.constants.WINDOWS and re.match(r"[A-Za-z]:", ref) is not None)
        or posixpath.normpath(ref).split("/")[0] == ".."
    )


def under_pm(ref: str) -> bool:
    """`ref` lies under pm/ (design I7)."""
    p: str = posixpath.normpath(ref)
    return p == "pm" or p.startswith("pm/")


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


def _git_exe() -> str | None:
    """The git to run; None without one. On Windows never one of the project
    (windows.exe)."""
    if ledger.constants.WINDOWS:
        return windows.exe("git") or None
    return shutil.which("git")


def _git_run(
    repo: Path, args: list[str], stdin: bytes = b""
) -> subprocess.CompletedProcess[bytes] | None:
    """git `args` in `repo` (callers check them: run_git, git_teardown); None when
    git cannot run."""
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
            input=stdin, capture_output=True, env=env, timeout=60,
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


def git_tracked(repo: Path, rel: str) -> bool:
    """git has a file at or under `rel` in `repo`; False when git cannot run."""
    r: subprocess.CompletedProcess[bytes] | None = run_git(
        repo, ["ls-files", "--", rel]
    )
    return r is not None and r.returncode == 0 and bool(r.stdout)


def ledger_at(repo: Path, commit: str) -> bytes:
    """pm/ledger.jsonl as `commit` holds it; b"" without one."""
    r: subprocess.CompletedProcess[bytes] | None = run_git(
        repo, ["show", f"{commit}:./{ledger.constants.LEDGER_REL}"]
    )
    return r.stdout if r is not None and r.returncode == 0 else b""


def moves_at(repo: Path, commit: str, numbers: Iterable[str]) -> bytes:
    """The ledger as `commit` holds it, or of weekly files at least the lines that add
    or move an entry with one of `numbers`: reading all files of each commit takes too
    long."""
    raw: bytes = ledger_at(repo, commit)
    if core.parts.marker_of(raw) is None:
        return raw
    r: subprocess.CompletedProcess[bytes] | None = run_git(repo, [
        "grep", "-a", "-h", "-E", "--no-color",
        f'"ev": "(add|renumber)", "id": "({"|".join(numbers)})"', commit, "--",
        f"./{ledger.constants.LEDGER_REL}", f"./{core.parts.DIR_REL}",
    ])  # fmt: skip
    # a setting of the user may put the number of the line before it
    return b"\n".join(
        x[x.find(b"{"):] for x in (r.stdout if r else b"").split(b"\n"))


def warn_uncommitted(repo: Path, e: core.model.Entry) -> None:
    """Close with uncommitted `--ref` files (DB-78): a stderr warning that names
    them and `rk staged`. Reads git only (`status`); silent outside a git repo
    or when git cannot run. Local-only: refs under pm/ are in no git, skipped."""
    try:
        local: bool = core.config.read_config(repo)["pm"] == "local"
    except core.model.LedgerError:  # a broken config was refused before the write
        local = False
    refs: list[str] = [
        r for r in e.refs
        if is_path(r) and not is_outside(r) and not (local and under_pm(r))
    ]
    res: subprocess.CompletedProcess[bytes] | None = None
    if refs:
        res = run_git(
            repo,
            ["status", "--porcelain", "--untracked-files=normal", "-z", "--no-renames",
             "--", *(f":(literal){r}" for r in refs)],  # a[1].md is no pattern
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


# ---- the files of a diff ------------------------------------------------------------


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
    counts: dict[str, tuple[int, int]] = _line_counts(numstat)
    out: list[dict[str, object]] = []
    tokens: Iterator[str] = iter(_diff_tokens(name_status))
    for status in filter(None, tokens):
        old: str = next(tokens, "") if status[0] in "RC" else ""
        path: str = next(tokens, "")
        if not path:  # cut off
            break
        letter: str = {"R": "R", "A": "A", "C": "A", "D": "D"}.get(status[0], "M")
        added, deleted = counts.get(path, (0, 0))
        out.append({
            "path": path, "old": old if letter == "R" else "", "status": letter,
            "add": added, "del": deleted, "commit": commit,
        })
    return out


def _line_counts(numstat: bytes) -> dict[str, tuple[int, int]]:
    """(added, deleted) lines of each path in `--numstat -M -z` output; -1 twice for a
    binary file."""
    counts: dict[str, tuple[int, int]] = {}
    tokens: Iterator[str] = iter(_diff_tokens(numstat))
    for token in tokens:
        parts: list[str] = token.split("\t", 2)
        if len(parts) < 3:
            continue
        added, deleted, path = parts
        if not path:  # a rename: the old and the new path follow
            next(tokens, "")
            path = next(tokens, "")
        counts[path] = (-1, -1) if added == "-" else (int(added), int(deleted))
    return counts


# ---- commits and branches -----------------------------------------------------------


def git_ok(
    repo: Path, args: list[str]
) -> subprocess.CompletedProcess[bytes] | None:
    """`run_git` result when git ran and exited 0 with output, else None."""
    res: subprocess.CompletedProcess[bytes] | None = run_git(repo, args)
    return res if res is not None and res.returncode == 0 and res.stdout else None


def _has_branch(repo: Path, branch: str) -> bool:
    """Whether git has a branch of that name here."""
    ref: str = f"refs/heads/{branch}"
    return git_ok(repo, ["rev-parse", "--verify", "--quiet", ref]) is not None


def short_hash(repo: Path, rev: str) -> str:
    """The short hash of commit `rev`, '' when git cannot say or `rev` names a
    blob, tree or tag, not a commit (`^{commit}`: a tag hash is not a commit)."""
    res: subprocess.CompletedProcess[bytes] | None = git_ok(
        repo, ["rev-parse", "--verify", "--quiet", "--short", f"{rev}^{{commit}}"]
    )
    return res.stdout.decode(errors="replace").split()[0] if res else ""


def no_commit(repo: Path, h: str) -> str:
    """Why `h` (hex digits) names no commit."""
    r: subprocess.CompletedProcess[bytes] | None = git_ok(
        repo, ["rev-parse", f"--disambiguate={h}"]
    )
    if r and sum(bool(short_hash(repo, x)) for x in r.stdout.decode().split()) > 1:
        return "names several commits, give more digits"
    return "no such commit in this repo (a blob or tree hash is no commit)"


def trace_commits(
    repo: Path, hashes: list[str], known: Iterable[str] = ()
) -> tuple[list[dict[str, object]], list[str]]:
    """(files, short hashes) of `--commit HASH`...: each commit's files, each commit
    once, under the hash it has among those `known` already (git shows more digits as
    a repo grows). A hash git does not know is refused; without git nothing is
    stored."""
    files: list[dict[str, object]] = []
    shorts: list[str] = []
    for h in hashes:
        if not ledger.constants.HASH_RE.match(h):
            raise core.model.LedgerError(
                f"--commit {h}: want a commit hash (4 to 40 hex digits)"
            )
        if skip_reason(repo):
            return [], []
        sh: str = short_hash(repo, h)
        if not sh:
            raise core.model.LedgerError(f"--commit {h}: {no_commit(repo, h)}")
        name: str = next(
            (c for c in known if c.startswith(sh) or sh.startswith(c)), sh
        )
        if name not in shorts:
            shorts.append(name)
            files += _commit_files(repo, sh, name)
    return files, shorts


def _commit_files(repo: Path, sh: str, name: str) -> list[dict[str, object]]:
    """The files of commit `sh`, stored under the hash `name`; a merge commit is
    diffed against its first parent (what it brought into the base). None, with a
    warning on stderr, when it changes none here or git cannot say."""
    # git before 2.31 has no --diff-merges; -m --first-parent says the same there
    for merges in (["--diff-merges=first-parent"], ["-m", "--first-parent"]):
        # --relative: paths as refs are, below the git top
        opts: list[str] = ["--format=", *merges, "--relative", "-M", "-z", sh, "--"]
        names: subprocess.CompletedProcess[bytes] | None = run_git(
            repo, ["show", "--name-status", *opts]
        )
        if names is not None and names.returncode == 0:
            break
    counts: subprocess.CompletedProcess[bytes] | None = run_git(
        repo, ["show", "--numstat", *opts]
    )
    for r in (names, counts):
        if r is None or r.returncode != 0:
            said: list[str] = (
                r.stderr.decode(errors="replace").strip().splitlines() if r else []
            )
            print(
                f"warning: git could not list the files of commit {sh}"
                f"{f' ({said[0]})' if said else ''}: no files stored for it",
                file=sys.stderr,
            )
            return []
    assert names is not None and counts is not None
    files: list[dict[str, object]] = _parse_diff(names.stdout, counts.stdout, name)
    if not files:
        print(
            f"warning: commit {sh} changes no files here (an empty commit, "
            "or a path outside this repo): no files stored for it",
            file=sys.stderr,
        )
    return files


def _task_branch(repo: Path, state: core.model.State, e: core.model.Entry) -> str:
    """The branch of `e`: the recorded one, else t/<id> or t/<a number it had before>
    that exists and is not another entry's (git/commits.py `branch_of`); "" for none.
    One that may be of another entry too is not taken: a stderr warning says what to
    do."""
    if e.branch:
        return e.branch
    for n in (e.id, *core.model.numbers_before(e)):
        br: str = f"t/{n}"
        if not short_hash(repo, f"refs/heads/{br}"):
            continue
        may: list[str] = git.commits.branch_of(repo, state, br)
        if may == [e.id]:
            return br
        # a branch of an entry that is no task has no commits with an id to look at
        if not may and n.startswith("T-"):
            print(
                f"warning: branch {br} has commits of another {n}, which is not in "
                f"this ledger, so its name makes no commit one of {e.id}: "
                f"rk set {e.id} --commit <commit> records one",
                file=sys.stderr,
            )
        if e.id in may:
            new: str = f"t/{e.id}-a" if n == e.id else f"t/{e.id}"
            print(
                f"warning: branch {br} may be of {' or '.join(may)} (both were {n}), "
                f"nothing is recorded from it: git branch -m {br} {new}, or a line "
                f"Task: {e.id} in its commits, says that it is of {e.id}",
                file=sys.stderr,
            )
    return ""


def warn_unmerged(repo: Path, state: core.model.State, e: core.model.Entry) -> None:
    """close without --commit, after the write: a stderr warning when the
    entry's branch (the recorded one, else t/<id>) exists and has commits that
    are not on the base, since close reads no branch: rk staged does; a note
    when it has none and the entry records no files (merged: --commit records
    them, DB-101). Silent otherwise."""
    try:
        bs: str = git.commits.base_branch(repo)
    except core.model.LedgerError:
        return
    br: str = "" if skip_reason(repo) else _task_branch(repo, state, e)
    if not br or not _has_branch(repo, br):
        return
    res: subprocess.CompletedProcess[bytes] | None = run_git(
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


# ---- the work of an entry -----------------------------------------------------------


def _branch_of_work(
    repo: Path,
    state: core.model.State,
    e: core.model.Entry,
    branch: str | None,
    base: str | None,
) -> str:
    """The branch that holds the work of `e`: the one given, else that of
    `_task_branch`; "" when there is none, or no git. Refuses a `branch` or `base` that
    can be no branch name."""
    br: str = branch or ("" if skip_reason(repo) else _task_branch(repo, state, e))
    if not br:
        return ""
    if not ledger.constants.GITNAME_RE.match(br):
        raise core.model.LedgerError(f"--branch {br}: not a branch name")
    if base is not None and not ledger.constants.GITNAME_RE.match(base):
        raise core.model.LedgerError(f"--base {base}: not a branch name")
    return br if not skip_reason(repo) and _has_branch(repo, br) else ""


def _branch_diff(
    repo: Path, base: str, branch: str
) -> tuple[list[dict[str, object]], list[str]] | None:
    """(files, short hashes with the oldest first) of what `branch` has beyond `base`;
    None when git cannot say."""
    rng: str = f"{base}...{branch}"
    out: list[bytes] = []
    for args in (
        ["diff", "--name-status", "--relative", "-M", "-z", rng, "--"],
        ["diff", "--numstat", "--relative", "-M", "-z", rng, "--"],
        ["show", "-s", "--format=%h", f"{base}..{branch}", "--"],
    ):
        r: subprocess.CompletedProcess[bytes] | None = run_git(repo, args)
        if r is None or r.returncode != 0:
            return None
        out.append(r.stdout)
    names, counts, hashes = out
    return (
        _parse_diff(names, counts, ""), hashes.decode(errors="replace").split()[::-1]
    )


def _warn_reused(
    state: core.model.State,
    e: core.model.Entry,
    trace: dict[str, object],
) -> None:
    """stderr warning, one line, when the branch of `trace` is on other entries (a
    commit may name several tasks: S-11)."""
    br: object = trace.get("branch")
    if not br:
        return
    others: list[str] = [
        x.id for x in state.values() if x.id != e.id and x.branch == br
    ]
    if others:
        more: str = f" and {len(others) - 3} more" if len(others) > 3 else ""
        print(
            f"warning: branch {br} is already recorded on {', '.join(others[:3])}"
            f"{more}: they share one piece of work with {e.id}",
            file=sys.stderr,
        )


def trace_fields(
    repo: Path, state: core.model.State, e: core.model.Entry, commits: list[str]
) -> dict[str, object]:
    """Event fields for the files of `e` from `commits` (--commit), which leave their
    change too (git/commits.py `changes`); without any, from the commits whose Task:
    line names `e`. Reads git only; {} when there is nothing to record."""
    trace: _Trace = _Trace(repo, state, e)
    if not commits:  # no branch is read: close says so (`warn_unmerged`)
        trace.add(trace.named([], False))
    elif trace.add(commits):
        old: str = str(e.extra.get("changes", ""))
        trace.f.update(git.commits.changes(repo, trace.last, old))
    return trace.f


def branch_fields(
    repo: Path,
    state: core.model.State,
    e: core.model.Entry,
    branch: str | None,
    base: str | None,
    staging: bool,
) -> dict[str, object]:
    """Event fields for the files of `e` from its branch (`_branch_of_work`) and from
    the commits whose Task: line names it. `base`: what the branch is compared with,
    else pm/config.json `base`, else main. `staging`: the work has not landed. Reads
    git only; {} when there is nothing to record."""
    trace: _Trace = _Trace(repo, state, e)
    again: list[str] = trace.branch(branch, base, staging)
    trace.add([*again, *trace.named(again, staging)])
    _warn_reused(state, e, trace.f)
    return trace.f


class _Trace:
    """The files and commits of one entry while they are put together: `f` is what the
    event sets, `files` and `commits` are those the entry has so far."""

    def __init__(
        self, repo: Path, state: core.model.State, e: core.model.Entry
    ) -> None:
        """Starts with what `e` has."""
        self.repo: Path = repo
        self.state: core.model.State = state
        self.e: core.model.Entry = e
        self.f: dict[str, object] = {}
        self.files: list[dict[str, object]] = e.files
        self.commits: list[str] = e.commits
        self.last: list[str] = []  # the commits of the last `add`

    def branch(self, branch: str | None, base: str | None, staging: bool) -> list[str]:
        """Takes the files and commits of the branch in place of those there. The
        commits settled by hand are not on it, and stay: gives back those whose files
        must be read again, since the last trace of the branch may have stored them as
        its own; one gone from git leaves what is stored."""
        if not self._read_branch(branch, base, staging):
            return []
        kept: list[str] = git.commits.given(self.repo, self.e, self.commits, base)
        again: list[str] = [h for h in kept if short_hash(self.repo, h)]
        gone: list[str] = [h for h in kept if h not in again]
        here: set[object] = {x["path"] for x in self.files}
        self.files = [*self.files, *(
            x for x in self.e.files if x["commit"] in gone and x["path"] not in here
        )]
        self.commits = core.model.union(self.commits, gone)
        self.f.update(files=self.files, commits=self.commits)
        return again

    def _read_branch(self, branch: str | None, base: str | None, staging: bool) -> bool:
        """Puts the name of the branch into `f`, and what it has beyond the base into
        `files` and `commits`; False when it has nothing. A stderr note says when git
        cannot tell, or the work is not committed there."""
        e: core.model.Entry = self.e
        br: str = _branch_of_work(self.repo, self.state, e, branch, base)
        if not br:
            return False
        bs: str = base or git.commits.base_branch(self.repo)
        if br != e.branch:
            self.f["branch"] = br
        diff: tuple[list[dict[str, object]], list[str]] | None = _branch_diff(
            self.repo, bs, br
        )
        if diff is None:
            print(
                f"note: no files recorded for {e.id}: git cannot diff {bs}...{br} (is "
                f"'{bs}' the base branch? set it with --base or pm/config.json "
                '{"base": "..."})',
                file=sys.stderr,
            )
        elif any(diff):
            self.files, self.commits = diff
            return True
        elif staging and not e.files:  # the worker forgot to commit, most likely
            print(
                f"note: branch {br} has no commits beyond {bs}: no files recorded for "
                f"{e.id} (is the work committed there?)",
                file=sys.stderr,
            )
        return False  # a merged branch has nothing: what was recorded stays

    def named(self, again: list[str], branches: bool) -> list[str]:
        """The commits whose Task: line names the entry, without those it has and those
        in `again`; a stderr warning for each that may mean another entry."""
        known: list[str] = [*self.commits, *again]
        left: list[str] = []
        found: list[str] = git.commits.commits_of(
            self.repo, self.e.id, branches, not known, left
        )
        for line in left:
            print(f"warning: {line}", file=sys.stderr)
        return [
            h for h in found
            if not any(h.startswith(c) or c.startswith(h) for c in known)
        ]

    def add(self, hashes: list[str]) -> bool:
        """Joins these commits to those there; False when there is nothing to join. A
        file that the trace of the branch has is not stored twice."""
        files, self.last = trace_commits(self.repo, hashes, self.commits)
        if not self.last:
            return False
        keep: list[dict[str, object]] = [
            x for x in self.files if x["commit"] not in self.last
        ]
        traced: set[object] = {x["path"] for x in keep if not x["commit"]}
        self.f.update(
            files=[*keep, *(x for x in files if x["path"] not in traced)],
            commits=core.model.union(self.commits, self.last),
        )
        return True

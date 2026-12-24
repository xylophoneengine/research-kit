"""Everything that asks git.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core

GIT_READ: frozenset[str] = frozenset(  # the only git subcommands the tool runs
    {"status", "diff", "ls-files", "check-ignore", "show", "rev-parse", "log",
     "patch-id"}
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


def _is_path(ref: str) -> bool:
    """A ref that names a file or folder (not a URL, not doi:...)."""
    return "://" not in ref and not NON_PATH_RE.match(ref)


def _outside(ref: str) -> bool:
    """A stored path ref that breaks in a clone: absolute, or above the root.
    On Windows also /x (rooted, no drive) and C:x (a drive prefix): `repo / ref`
    leaves the repo for both, though Path.is_absolute() is False for them."""
    return _is_path(ref) and (
        Path(ref).is_absolute()
        or ref.startswith("/")
        or (ledger.constants.WINDOWS and re.match(r"[A-Za-z]:", ref) is not None)
        or posixpath.normpath(ref).split("/")[0] == ".."
    )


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
        and bool(ledger.constants.GITNAME_RE.match(args[2]))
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
        repo, ["ls-files", "--", ledger.constants.LEDGER_REL]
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


def _warn_uncommitted(repo: Path, e: core.model.Entry) -> None:
    """Close with uncommitted `--ref` files (DB-78): a stderr warning that names
    them and `rk staged`. Reads git only (`status`); silent outside a git repo
    or when git cannot run. Local-only: refs under pm/ are in no git, skipped."""
    try:
        local: bool = core.config.read_config(repo)["pm"] == "local"
    except core.model.LedgerError:  # a broken config was refused before the write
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
        if not ledger.constants.HASH_RE.match(h):
            raise core.model.LedgerError(
                f"--commit {h}: want a commit hash (4 to 40 hex digits)"
            )
        if _git_skip(repo):
            return [], []
        sh: str = _short(repo, h)
        if not sh:
            raise core.model.LedgerError(f"--commit {h}: {_no_commit(repo, h)}")
        name: str = next(
            (c for c in known if c.startswith(sh) or sh.startswith(c)), sh
        )
        if name in shorts:
            continue
        # --relative: paths as refs are, below the git top; a merge commit is
        # diffed against its first parent (what it brought into the base)
        # git before 2.31 has no --diff-merges; -m --first-parent says the same there
        for merges in (["--diff-merges=first-parent"], ["-m", "--first-parent"]):
            opts: list[str] = ["--format=", *merges, "--relative", "-M", "-z"]
            ns: subprocess.CompletedProcess[bytes] | None = _git(
                repo, ["show", "--name-status", *opts, sh, "--"]
            )
            if ns is not None and ns.returncode == 0:
                break
        nu: subprocess.CompletedProcess[bytes] | None = _git(
            repo, ["show", "--numstat", *opts, sh, "--"]
        )
        shorts.append(name)
        got: list[dict[str, object]] = []
        failed: list[subprocess.CompletedProcess[bytes] | None] = [
            r for r in (ns, nu) if r is None or r.returncode != 0
        ]
        if failed:
            said: list[str] = (
                failed[0].stderr.decode(errors="replace").strip().splitlines()
                if failed[0] is not None else []
            )
            print(
                f"warning: git could not list the files of commit {sh}"
                f"{f' ({said[0]})' if said else ''}: no files stored for it",
                file=sys.stderr,
            )
        else:
            assert ns is not None and nu is not None
            got = _parse_diff(ns.stdout, nu.stdout, name)
        if not got and not failed:
            print(
                f"warning: commit {sh} changes no files here (an empty commit, "
                "or a path outside this repo): no files stored for it",
                file=sys.stderr,
            )
        files += got
    return files, shorts


def _task_branch(
    repo: Path, state: dict[str, core.model.Entry], e: core.model.Entry
) -> str:
    """The branch of `e`: the recorded one, else t/<id> or t/<a number it had before>
    that exists and is not another entry's (git/commits.py `branch_of`); "" for none.
    One that may be of another entry too is not taken: a stderr warning says what to
    do."""
    if e.branch:
        return e.branch
    from research_kit.scripts.ledger import git

    for n in (e.id, *core.model.numbers_before(e)):
        br: str = f"t/{n}"
        if not _short(repo, f"refs/heads/{br}"):
            continue
        may: list[str] = git.commits.branch_of(repo, state, br)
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


def _warn_unmerged(
    repo: Path, state: dict[str, core.model.Entry], e: core.model.Entry
) -> None:
    """close without --commit, after the write: a stderr warning when the
    entry's branch (the recorded one, else t/<id>) exists and has commits that
    are not on the base, since close reads no branch: rk staged does; a note
    when it has none and the entry records no files (merged: --commit records
    them, DB-101). Silent otherwise."""
    try:
        bs: str = str(core.config.read_config(repo).get("base", "main"))
    except core.model.LedgerError:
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
    repo: Path,
    state: dict[str, core.model.Entry],
    e: core.model.Entry,
    branch: str | None,
    base: str | None,
    staging: bool = False,
) -> dict[str, Any]:
    """Fields (files, branch, commits) from `<base>...<branch>` for entry `e`:
    branch = the argument, else that of `_task_branch`; base = the argument, else
    pm/config.json `base`, else main. {} when there is no git or no such branch; a
    stderr note when the branch is there but the diff fails."""
    br: str = branch or ("" if _git_skip(repo) else _task_branch(repo, state, e))
    if not br:
        return {}
    if not ledger.constants.GITNAME_RE.match(br):
        raise core.model.LedgerError(f"--branch {br}: not a branch name")
    if base is not None and not ledger.constants.GITNAME_RE.match(base):
        raise core.model.LedgerError(f"--base {base}: not a branch name")
    if _git_skip(repo) or _git_ok(
        repo, ["rev-parse", "--verify", "--quiet", f"refs/heads/{br}"]
    ) is None:
        return {}
    bs: str = base or str(core.config.read_config(repo).get("base", "main"))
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
    state: dict[str, core.model.Entry],
    e: core.model.Entry,
    trace: dict[str, object],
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
    repo: Path,
    state: dict[str, core.model.Entry],
    e: core.model.Entry,
    a: argparse.Namespace,
) -> dict[str, object]:
    """Event fields for the files of `e` from the options of close, staged or
    land (`--commit` repeated; `--branch`, `--base` on staged and land); without
    --commit also the commits whose Task: line names `e` (git/commits.py). A commit
    given by --commit leaves its change too (git/commits.py `changes`). Reads git only;
    {} when there is nothing to record."""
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
            from research_kit.scripts.ledger import git

            # what was settled by hand is not on the branch, and stays
            kept: list[str] = git.commits.given(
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
            commits = core.model._union(commits, gone)
            f.update(files=files, commits=commits)
    if not hashes:  # close: _warn_unmerged after the write
        from research_kit.scripts.ledger import git

        known: list[str] = [*commits, *again]
        left: list[str] = []
        hashes = [*again, *(
            h for h in git.commits.commits_of(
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
            f.update(
                {
                    "files": [*keep, *fresh],
                    "commits": core.model._union(commits, new[1]),
                }
            )
            if given:
                from research_kit.scripts.ledger import git

                f.update(git.commits.changes(
                    repo, new[1], str(e.extra.get("changes", ""))
                ))
    if f:
        _warn_reused(state, e, f)
    return f

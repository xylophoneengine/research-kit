"""Everything that asks git.

A part of the ledger store: __init__.py lists all of them.

Every git command of rk runs through `run_git`, which takes only commands that read, or
through `git_teardown` and `git_commit`, which take the few of rk teardown and rk
commit. What an entry stores of its work comes from `trace_fields` and `branch_fields`.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git, project
from research_kit.scripts.ledger.persistence import jsonl


def _named(repo: Path, args: list[str]) -> list[str] | None:
    """The files below pm/ledger/ that a git command with -z names, from `repo` on; None
    when it fails."""
    r: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
        repo, [*args, "-z", "--", f"./{ledger.constants.DIR_REL}"]
    )
    if r is None or r.returncode != 0:
        return None
    return [
        x for x in os.fsdecode(r.stdout).split("\0") if x.endswith(".jsonl")
    ]


def untracked_weeks(repo: Path, ignored: bool = True) -> list[str]:
    """The weekly files that git does not track, the oldest first; `ignored`: also those
    that git ignores."""
    top: str = f"{ledger.constants.DIR_REL}/"
    rest: list[str] = [] if ignored else ["--exclude-standard"]
    return sorted(
        x for x in _named(repo, ["ls-files", "--others", *rest]) or []
        if jsonl.weekly.WEEK_RE.fullmatch(x.removeprefix(top))
    )


def changed_weeks(repo: Path) -> list[str]:
    """The files of a weekly ledger that are not here as HEAD has them, also those that
    only one of the two has; every file here when there is no HEAD."""
    changed: list[str] | None = _named(
        repo, ["diff", "--name-only", "--no-renames", "--relative", "HEAD"]
    )
    if changed is None:
        return [f"{ledger.constants.DIR_REL}/{x}" for x in jsonl.weekly.stats(repo)]
    return [*changed, *(_named(repo, ["ls-files", "--others"]) or [])]


def warn_uncommitted(repo: Path, e: core.entry.Entry) -> None:
    """Close with uncommitted `--ref` files (DB-78): a stderr warning that names
    them and says to commit them. Reads git only (`status`); silent outside a git
    repo or when git cannot run. Local-only: refs under pm/ are in no git, skipped."""
    try:
        local: bool = project.config.read_config(repo)["pm"] == "local"
    except ledger.errors.LedgerError:  # a broken config was refused before the write
        local = False
    refs: list[str] = [
        r for r in e.refs
        if core.refs.is_path(r) and not core.refs.is_outside(r)
        and not (local and core.refs.under_pm(r))
    ]
    res: subprocess.CompletedProcess[bytes] | None = None
    if refs:
        res = project.git_call.run_git(
            repo,
            ["status", "--porcelain", "--untracked-files=normal", "-z", "--no-renames",
             "--", *(f":(literal){r}" for r in refs)],  # a[1].md is no pattern
        )
    if res is None or res.returncode != 0:
        return
    raw: list[bytes] = [x[3:] for x in res.stdout.split(b"\0") if x[3:]]
    if raw:
        pre: str = (
            project.git_call.git_prefix(repo) or ""
        )  # porcelain paths start at the git top
        names: list[str] = [os.fsdecode(x).removeprefix(pre) for x in raw]
        print(
            f"warning: {e.id} is closed, but its refs are not committed: "
            f"{', '.join(names)}; next: commit them"
            f"{'' if local else ' together with the ledger (pm/ledger*)'}",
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


def _has_branch(repo: Path, branch: str) -> bool:
    """Whether git has a branch of that name here."""
    ref: str = f"refs/heads/{branch}"
    return (
        project.git_call.git_ok(repo, ["rev-parse", "--verify", "--quiet", ref])
        is not None
    )


def short_hash(repo: Path, rev: str) -> str:
    """The short hash of commit `rev`, '' when git cannot say or `rev` names a
    blob, tree or tag, not a commit (`^{commit}`: a tag hash is not a commit)."""
    res: subprocess.CompletedProcess[bytes] | None = project.git_call.git_ok(
        repo, ["rev-parse", "--verify", "--quiet", "--short", f"{rev}^{{commit}}"]
    )
    return res.stdout.decode(errors="replace").split()[0] if res else ""


def stored_hash(repo: Path, rev: str) -> str:
    """The commit `rev`, or HEAD where the caller stands, as rk writes it: cut here, as
    git shows more digits in a larger repo. '' as `short_hash`."""
    res: subprocess.CompletedProcess[bytes] | None = project.git_call.git_ok(
        own_checkout(repo) if rev == "HEAD" else repo,
        ["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"],
    )
    full: str = res.stdout.decode(errors="replace").split()[0] if res else ""
    return full[:core.change.COMMIT_HEX]


def no_commit(repo: Path, h: str) -> str:
    """Why `h` (hex digits) names no commit."""
    r: subprocess.CompletedProcess[bytes] | None = project.git_call.git_ok(
        repo, ["rev-parse", f"--disambiguate={h}"]
    )
    if r and sum(bool(short_hash(repo, x)) for x in r.stdout.decode().split()) > 1:
        return "names several commits, give more digits"
    return "no such commit in this repo (a blob or tree hash is no commit)"


def own_checkout(repo: Path) -> Path:
    """The linked worktree of `repo` that the caller stands in, since its HEAD is not
    that of the main checkout; else `repo`."""
    top: Path | None = project.place.checkout(Path.cwd().resolve())
    main: Path | None = project.place.linked_main(top) if top else None
    return top if top and main and main.resolve() == repo.resolve() else repo


def trace_commits(
    repo: Path, hashes: list[str], known: Iterable[str] = ()
) -> tuple[list[dict[str, object]], list[str]]:
    """(files, hashes as `stored_hash`) of `--commit HASH`...: each commit's files, each
    commit once; one of those `known` keeps the shorter hash it has there. HEAD is
    stored as the hash it has now; any other name and a hash git does not know are
    refused; without git nothing is stored."""
    files: list[dict[str, object]] = []
    shorts: list[str] = []
    for h in hashes:
        if h != "HEAD" and not ledger.constants.HASH_RE.match(h):
            raise ledger.errors.LedgerError(
                f"--commit {h}: want a commit hash (4 to 40 hex digits), or HEAD for "
                "the commit you are on"
            )
        if project.git_call.skip_reason(repo):
            return [], []
        sh: str = stored_hash(repo, h)
        if not sh:
            raise ledger.errors.LedgerError(f"--commit {h}: {no_commit(repo, h)}")
        name: str = next((c for c in known if core.change.same_commit(c, sh)), sh)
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
        names: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
            repo, ["show", "--name-status", *opts]
        )
        if names is not None and names.returncode == 0:
            break
    counts: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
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


def _task_branch(repo: Path, state: core.entry.State, e: core.entry.Entry) -> str:
    """The branch of `e`: the recorded one, else that of its id or of a number it had
    before: t/<number>, else the only one with such a name (t/<number>-fix). Not one
    that is or may be another entry's (git/commits.py `branch_of`), nor one of several:
    a stderr warning says what to do. "" for none."""
    if e.branch:
        return e.branch
    named: dict[str, list[str]] = git.commits.task_branches(git.commits.heads(repo))
    for n in (e.id, *core.entry.numbers_before(e)):
        own: list[str] = [
            b for b in named.get(n, [])
            if ledger.constants.GITNAME_RE.match(b) and _is_of(repo, state, e, b, n)
        ]
        if len(own) == 1 or f"t/{n}" in own:
            return own[0]
        if own:
            print(
                f"warning: {', '.join(own)} are all branches of {e.id}, nothing is "
                f"recorded from them: rk start {e.id} --branch <name>, then rk staged "
                f"{e.id}, records one (rk reopen {e.id} first when it is closed)",
                file=sys.stderr,
            )
            return ""
    return ""


def _is_of(
    repo: Path, state: core.entry.State, e: core.entry.Entry, br: str, n: str
) -> bool:
    """Whether `br`, a branch with the number `n` in its name, is surely of `e`; a
    stderr warning when only its commits can say so and do not."""
    may: list[str] = git.commits.branch_of(repo, state, br)
    if may != [e.id]:
        if not may:
            print(
                f"warning: branch {br} has commits of another {n}, which is not in "
                f"this ledger, so its name makes no commit one of {e.id}: "
                f"rk set {e.id} --commit <commit> records one",
                file=sys.stderr,
            )
        if e.id in may:
            new: str = f"{br}-a" if n == e.id else f"t/{e.id}"
            print(
                f"warning: branch {br} may be of {' or '.join(may)} (both were {n}), "
                f"nothing is recorded from it: git branch -m {br} {new}, or a line "
                f"Ledger: {e.id} in its commits, says that it is of {e.id}",
                file=sys.stderr,
            )
    return may == [e.id]


def warn_unmerged(repo: Path, state: core.entry.State, e: core.entry.Entry) -> None:
    """close without --commit, after the write: a stderr warning when the
    entry's branch (the recorded one, else t/<id>) exists and has commits that
    are not on the base, since close reads no branch: rk staged does; a note
    when it has none and the entry records no files (merged: --commit records
    them, DB-101). Silent otherwise."""
    try:
        bs: str = git.commits.base_branch(repo)
    except ledger.errors.LedgerError:
        return
    br: str = "" if project.git_call.skip_reason(repo) else _task_branch(repo, state, e)
    if not br or not _has_branch(repo, br):
        return
    res: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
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
    state: core.entry.State,
    e: core.entry.Entry,
    branch: str | None,
    base: str | None,
) -> str:
    """The branch that holds the work of `e`: the one given, else that of
    `_task_branch`; "" when there is none, or no git. Refuses a `branch` or `base` that
    can be no branch name."""
    br: str = branch or (
        "" if project.git_call.skip_reason(repo) else _task_branch(repo, state, e)
    )
    if not br:
        return ""
    if not ledger.constants.GITNAME_RE.match(br):
        raise ledger.errors.LedgerError(f"--branch {br}: not a branch name")
    if base is not None and not ledger.constants.GITNAME_RE.match(base):
        raise ledger.errors.LedgerError(f"--base {base}: not a branch name")
    return (
        br if not project.git_call.skip_reason(repo) and _has_branch(repo, br) else ""
    )


def _branch_diff(
    repo: Path, base: str, branch: str
) -> tuple[list[dict[str, object]], list[str]] | None:
    """(files, hashes as `stored_hash` with the oldest first) of what `branch` has
    beyond `base`; None when git cannot say."""
    rng: str = f"{base}...{branch}"
    out: list[bytes] = []
    for args in (
        ["diff", "--name-status", "--relative", "-M", "-z", rng, "--"],
        ["diff", "--numstat", "--relative", "-M", "-z", rng, "--"],
        ["show", "-s", "--format=%H", f"{base}..{branch}", "--"],
    ):
        r: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
            repo, args
        )
        if r is None or r.returncode != 0:
            return None
        out.append(r.stdout)
    names, counts, hashes = out
    found: list[str] = hashes.decode(errors="replace").split()[::-1]
    return (
        _parse_diff(names, counts, ""), [x[:core.change.COMMIT_HEX] for x in found]
    )


def _warn_reused(
    state: core.entry.State,
    e: core.entry.Entry,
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
    repo: Path, state: core.entry.State, e: core.entry.Entry, commits: list[str]
) -> dict[str, object]:
    """Event fields for the files of `e` from `commits` (--commit), which leave their
    change too (git/commits.py `changes`); without any, from the commits that
    name `e`. Reads git only; {} when there is nothing to record."""
    trace: _Trace = _Trace(repo, state, e)
    if not commits:  # no branch is read: close says so (`warn_unmerged`)
        trace.add(trace.named([], False))
    elif trace.add(commits):
        old: str = str(e.extra.get("changes", ""))
        trace.f.update(git.commits.changes(repo, trace.last, old))
    return trace.f


def branch_fields(
    repo: Path,
    state: core.entry.State,
    e: core.entry.Entry,
    branch: str | None,
    base: str | None,
    staging: bool,
) -> dict[str, object]:
    """Event fields for the files of `e` from its branch (`_branch_of_work`) and from
    the commits that name it. `base`: what the branch is compared with,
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
        self, repo: Path, state: core.entry.State, e: core.entry.Entry
    ) -> None:
        """Starts with what `e` has."""
        self.repo: Path = repo
        self.state: core.entry.State = state
        self.e: core.entry.Entry = e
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
        self.commits = core.entry.union(self.commits, gone)
        self.f.update(files=self.files, commits=self.commits)
        return again

    def _read_branch(self, branch: str | None, base: str | None, staging: bool) -> bool:
        """Puts the name of the branch into `f`, and what it has beyond the base into
        `files` and `commits`; False when it has nothing. A stderr note says when git
        cannot tell, or the work is not committed there."""
        e: core.entry.Entry = self.e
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
        """The commits that name the entry, without those it has and those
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
        files, self.last = trace_commits(self.repo, hashes)
        if not self.last:
            return False
        keep: list[dict[str, object]] = [
            x for x in self.files
            if not any(core.change.same_commit(str(x["commit"]), h) for h in self.last)
        ]
        traced: set[object] = {x["path"] for x in keep if not x["commit"]}
        self.f.update(
            files=[*keep, *(x for x in files if x["path"] not in traced)],
            commits=core.change.joined_value(self.commits, self.last, "commits"),
        )
        return True

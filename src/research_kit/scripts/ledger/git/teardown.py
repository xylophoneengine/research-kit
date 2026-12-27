"""rk teardown: removes the worktrees and branches of finished tasks.

A part of the ledger store: __init__.py lists all of them.

A `_Row` is a branch that may go. `_Judge` says why it must stay: its checks run in
their order, and the first that finds a reason keeps the row. Only a row without a
reason is removed. (T-303, arch2-r1 I1, R1 to R7; D-335 to D-338)
"""

from __future__ import annotations

import argparse
import functools
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from research_kit.scripts import harness, ledger
from research_kit.scripts.ledger import arguments, core, git, persistence, project
from research_kit.scripts.ledger.core import entry_types

FINISHED: tuple[str, ...] = ("done", "dropped", "superseded")
UNFINISHED: tuple[str, ...] = ("open", "running", "staged", "shelved", "planned")
RUN_ASKED: str = "   (the user is asked once)"
RUN_ADVISORY: str = "   (no guard asks here: get the user's yes first)"
RUN_USER: dict[str, str] = {  # its hook cannot ask, so it refuses the lead's --run
    "codex": "   (Codex cannot ask: the user runs this line)",
    "vibe": "   (Vibe cannot ask: the user runs this line)",
}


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
    entry: core.entry.Entry | None = None  # the task
    beside: bool = False  # not the branch of the task, one more with its number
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


def _rel(path: Path, main: Path) -> str:
    """`path` relative to the main checkout (I1), else as it is."""
    try:
        return Path(os.path.relpath(path.resolve(), main)).as_posix()
    except ValueError:  # Windows: another drive
        return str(path)


# ---- the worktrees git knows --------------------------------------------------------


def _worktrees(repo: Path) -> list[_Tree]:
    """The worktrees git knows, the main checkout first. -z keeps a path with a
    newline whole. A git older than 2.36 refuses -z with its usage error (exit
    129, crit8 m1): only then `_plain_worktrees` reads the plain list (DB-203)."""
    res: subprocess.CompletedProcess[bytes] | None = project.git_call.git_teardown(
        repo, ["worktree", "list", "--porcelain", "-z"]
    )
    if res is not None and res.returncode == 129:
        return _plain_worktrees(repo)
    if res is None or res.returncode != 0:
        raise _no_list(res)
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


def _no_list(
    res: subprocess.CompletedProcess[bytes] | None,
) -> ledger.errors.LedgerError:
    """The refusal when git does not list the worktrees."""
    return ledger.errors.LedgerError(
        f"teardown: git worktree list failed: {_git_says(res)}"
    )


def _doubt(why: str) -> ledger.errors.LedgerError:
    """The refusal of a plain list that may not say what is there."""
    return ledger.errors.LedgerError(
        f"teardown: git older than 2.36 and its worktree list is in doubt ({why});"
        " nothing removed: git 2.36+ reads every worktree path whole"
    )


def _plain_worktrees(repo: Path) -> list[_Tree]:
    """git < 2.36 (DB-203, crit8 B1): the plain list prints each path raw, so a
    newline in one can cut its block and name another worktree. The list is used
    only when every block parses (`_plain_tree`; a blank line after each), no path
    comes twice, and its paths are exactly the main checkout and those git keeps whole
    (`_recorded`), none with a newline. Any doubt refuses the whole run: no row is
    judged on it."""
    res: subprocess.CompletedProcess[bytes] | None = project.git_call.git_teardown(
        repo, ["worktree", "list", "--porcelain"]
    )
    if res is None or res.returncode != 0:
        raise _no_list(res)
    text: str = os.fsdecode(res.stdout)
    if not text.endswith("\n\n"):
        raise _doubt("the list does not end in a blank line")
    trees: list[_Tree] = [
        _plain_tree(block.split("\n")) for block in text[:-2].split("\n\n")
    ]
    paths: list[str] = [os.path.realpath(t.path) for t in trees]
    if len(set(paths)) != len(paths):
        raise _doubt("a worktree path is listed twice")
    git_dir: Path = _git_dir(repo)
    main: str = os.path.realpath(git_dir.parent)
    try:
        known: set[str] = {main, *_recorded(git_dir)}
    except OSError:
        raise _doubt("a worktree record cannot be read") from None
    if paths[0] != main or known != set(paths):
        raise _doubt("the list does not match git's worktree records")
    return trees


def _plain_tree(lines: list[str]) -> _Tree:
    """The worktree in one block of the plain list: worktree; HEAD with branch or
    detached, or bare; then locked, prunable. Refuses any other block."""
    head, _, path = lines[0].partition(" ")
    if head != "worktree" or not path:
        raise _doubt("a block does not start with its worktree line")
    tree: _Tree = _Tree(Path(path))
    rest: list[str] = lines[1:]
    if rest[:1] == ["bare"]:
        rest = rest[1:]
    elif len(rest) > 1 and rest[0].startswith("HEAD ") and (
        rest[1] == "detached" or rest[1].startswith("branch refs/")
    ):
        if rest[1] != "detached":
            tree.branch = rest[1][7:].removeprefix("refs/heads/")
        rest = rest[2:]
    else:
        raise _doubt("a block holds no HEAD and branch")
    tree.locked, rest = _flag(rest, "locked")
    tree.prunable, rest = _flag(rest, "prunable")
    if rest:
        raise _doubt("a block holds a line the list does not have")
    return tree


def _flag(lines: list[str], word: str) -> tuple[bool, list[str]]:
    """(whether the first of `lines` is `word`, with or without a reason; the lines
    after it)."""
    there: bool = bool(lines) and lines[0].partition(" ")[0] == word
    return there, lines[1:] if there else lines


def _git_dir(repo: Path) -> Path:
    """The .git folder of the main checkout; refuses when git does not name one."""
    res: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
        repo, ["rev-parse", "--git-common-dir"]
    )
    said: str = (
        os.fsdecode(res.stdout) if res is not None and res.returncode == 0 else ""
    )
    common: str = said[:-1] if said.endswith("\n") else ""
    git_dir: Path = repo / common  # an absolute answer stays as it is
    if not common or "\n" in common or git_dir.name != ".git":
        raise _doubt("the main checkout's .git folder is not found")
    return git_dir


def _recorded(git_dir: Path) -> list[str]:
    """The worktree paths that git keeps whole in <common dir>/worktrees/*/gitdir;
    refuses a record that is no path or holds a newline."""
    admin: Path = git_dir / "worktrees"
    paths: list[str] = []
    for a in sorted(admin.iterdir()) if admin.is_dir() else []:
        if not a.is_dir():  # a .DS_Store: git skips it too (DB-214)
            continue
        said: str = os.fsdecode((a / "gitdir").read_bytes())
        if "\n" in said[:-1]:
            raise _doubt("a worktree path holds a newline")
        if not said.endswith("/.git\n"):
            raise _doubt("a worktree record is no path")
        paths.append(os.path.realpath(said[:-6]))
    return paths


# ---- why a row stays ----------------------------------------------------------------


def _off_base(repo: Path, base: str, branch: str) -> str:
    """R2: '' when `git show -s --format=%h <base>..<branch>` prints nothing (the
    tip is on the base), else why not."""
    res: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
        repo, ["show", "-s", "--format=%h", f"{base}..refs/heads/{branch}", "--"]
    )
    if res is None or res.returncode != 0:
        return f"git cannot compare it with {base}"
    n: int = len(res.stdout.split())
    return f"{n} commit{'s' if n > 1 else ''} not on {base}" if n else ""


@dataclass
class _Judge:
    """What every row is judged against. Each check gives the reason to keep the row,
    or ''."""

    repo: Path
    state: core.entry.State
    trees: list[_Tree]  # the main checkout first
    base: str  # a tip must be on it
    bases: set[str]  # never removed

    def judge(self, row: _Row) -> None:
        """Fills the row's tip, tree, ignored files and why: the first reason to keep
        it, in the order R1, R4, R2, R3, R5 (I1; `no branch` before R2), or ''
        (REMOVE)."""
        if not ledger.constants.GITNAME_RE.match(row.branch):
            row.why = f"{row.branch}: not a branch name"
            return
        row.tip = git.reading.short_hash(self.repo, f"refs/heads/{row.branch}")
        row.tree = next((t for t in self.trees if t.branch == row.branch), None)
        checks: list[Callable[[_Row], str]] = [
            self._unfinished, self._other_entry, self._protected, self._in_use,
            self._unmerged, self._one_of_several,
        ]
        row.why = next(filter(None, (check(row) for check in checks)), "")
        if row.tree is None or row.why:
            return
        in_tree: list[Callable[[_Row, _Tree], str]] = [
            self._unusable, self._nested, self._dirty, self._holds_waste
        ]
        tree: _Tree = row.tree
        row.why = next(filter(None, (check(row, tree) for check in in_tree)), "")

    def _unfinished(self, row: _Row) -> str:
        """R1: its own task is not finished."""
        e: core.entry.Entry | None = row.entry
        if e is None or e.status in FINISHED:
            return ""
        return f"{e.id} is {e.status}"

    @functools.cached_property
    def _going_on(self) -> list[core.entry.Entry]:
        """The entries that are not finished, in ledger order."""
        return sorted(
            (x for x in self.state.values() if x.status in UNFINISHED),
            key=lambda x: x.lines[0],
        )

    def _other_entry(self, row: _Row) -> str:
        """R1: another entry that is not finished works on it: by the branch it
        records, else by the number in its name."""
        number: str = git.commit_hook.task_of(row.branch)
        for x in self._going_on:
            if x is row.entry:
                continue
            if x.branch == row.branch:
                return f"{x.id} ({x.status}) records branch {row.branch}"
            if not x.branch and x.type == "task" and number in (
                x.id, *core.entry.numbers_before(x)
            ):
                return f"{x.id} ({x.status}) works on branch {row.branch}"
        return ""

    def _protected(self, row: _Row) -> str:
        """R4: the base, or a branch in the main checkout or in two worktrees."""
        if row.branch in self.bases:
            return "the base branch"
        mine: list[_Tree] = [t for t in self.trees if t.branch == row.branch]
        if mine and mine[0] is self.trees[0]:
            return "checked out in the main checkout"
        return "checked out in more than one worktree" if len(mine) > 1 else ""

    def _in_use(self, row: _Row) -> str:
        """R4: the caller stands in its worktree."""
        cwd: Path = Path.cwd().resolve()
        if row.tree is None:
            return ""
        top: Path = row.tree.path.resolve()
        inside: bool = cwd == top or top in cwd.parents
        return "your cwd is in its worktree" if inside else ""

    def _unmerged(self, row: _Row) -> str:
        """R2: there is no such branch, or its tip is not on the base."""
        if not row.tip:
            return f"no branch {row.branch}"
        return _off_base(self.repo, self.base, row.branch)

    def _one_of_several(self, row: _Row) -> str:
        """Its task has another branch, or no branch that is surely the one."""
        if not row.beside:
            return ""
        way: str = f"rk teardown --branch {row.branch}"
        return f"one of several branches of {row.label}: {way} takes it"

    def _unusable(self, row: _Row, tree: _Tree) -> str:
        """R3: the worktree is locked or its folder is gone."""
        if tree.locked:
            return "worktree is locked"
        if tree.prunable or not tree.path.is_dir():
            return "worktree folder is missing"
        return ""

    def _nested(self, row: _Row, tree: _Tree) -> str:
        """Another worktree lies inside: git's remove would take it too (crit5 B1)."""
        top: Path = tree.path.resolve()
        for other in self.trees:
            if other is not tree and top in other.path.resolve().parents:
                main: Path = self.trees[0].path.resolve()
                return f"worktree holds another worktree: {_rel(other.path, main)}"
        return ""

    def _dirty(self, row: _Row, tree: _Tree) -> str:
        """R3: files that are not committed. Fills the ignored files, which go with the
        worktree (D-335)."""
        # the options, not the user's git settings, say what counts as a change
        res: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
            tree.path,
            ["status", "--porcelain", "--ignored", "--untracked-files=normal",
             "--ignore-submodules=none", "--no-renames", "-z"],
        )
        if res is None or res.returncode != 0:
            return "git status fails in its worktree"
        paths: list[str] = [x for x in os.fsdecode(res.stdout).split("\0") if x]
        row.ignored = [x[3:] for x in paths if x.startswith("!! ")]
        n: int = len(paths) - len(row.ignored)
        if not n:
            return self._hidden(tree)
        return f"worktree not clean: {n} uncommitted path{'s' if n > 1 else ''}"

    def _hidden(self, tree: _Tree) -> str:
        """R3: files there that git was told not to look at (assume-unchanged,
        skip-worktree): its status says nothing about a change in them."""
        res: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
            tree.path, ["ls-files", "-v", "-z"]
        )
        if res is None or res.returncode != 0:
            return "git ls-files fails in its worktree"
        n: int = sum(  # a small letter: assume-unchanged, S: skip-worktree
            (x[0].islower() or x[0] == "S") and os.path.lexists(tree.path / x[2:])
            for x in os.fsdecode(res.stdout).split("\0") if x
        )
        if not n:
            return ""
        return (
            f"worktree not clean: {n} file{'s' if n > 1 else ''} marked "
            "assume-unchanged or skip-worktree, git does not say whether changed"
        )

    def _holds_waste(self, row: _Row, tree: _Tree) -> str:
        """R5: a waste folder with files, which only the user empties."""
        for w in ledger.constants.WASTE_DIRS:
            p: Path = tree.path / w
            if p.is_dir() and any(p.iterdir()):
                return f"worktree holds waste in {w}"
        return ""


# ---- which rows ---------------------------------------------------------------------


def _teardown_rows(
    repo: Path, state: core.entry.State, a: argparse.Namespace
) -> tuple[str, list[_Row], Path]:
    """(base, judged rows, main checkout) of rk teardown's selectors. A finished task
    that was not named has a row only when its branch exists. Its other branches by
    name have one too, and stay until --branch names them."""
    if a.base is not None and not ledger.constants.GITNAME_RE.match(a.base):
        raise ledger.errors.LedgerError(f"--base {a.base}: not a branch name")
    for b in a.branch:
        if not ledger.constants.GITNAME_RE.match(b):
            raise ledger.errors.LedgerError(f"--branch {b}: not a branch name")
    cfg_base: str = git.commits.base_branch(repo)
    base: str = a.base or cfg_base
    skip: str = project.git_call.skip_reason(repo)
    if skip:
        raise ledger.errors.LedgerError(f"teardown needs git: {skip.split(';')[0]}")
    named, tasks = _picks(state, a)
    trees: list[_Tree] = _worktrees(repo)
    judge: _Judge = _Judge(repo, state, trees, base, {base, cfg_base})
    here: list[str] = git.commits.heads(repo)
    by_name: dict[str, list[str]] = git.commits.task_branches(here)
    asked: list[_Row] = []
    beside: list[_Row] = []
    for e in tasks:
        own: list[str] = by_name.get(e.id, [])
        branch: str = _branch_of(e, own)
        if branch in here or (branch and e.id in named):
            asked.append(_Row(e.id, branch, e))
        beside += [_Row(e.id, b, e, beside=True) for b in own if b != branch]
    asked += [_Row(b, b) for b in a.branch]
    rows: dict[str, _Row] = {}  # by branch: each is judged once
    for row in (*asked, *beside):
        if row.branch not in rows:
            rows[row.branch] = row
            judge.judge(row)
    main: Path = trees[0].path.resolve() if trees else repo.resolve()
    return base, [*rows.values()], main


def _branch_of(e: core.entry.Entry, own: list[str]) -> str:
    """The branch of task `e`: the recorded one, else t/<id>, else the only one of
    `own`, its branches by name; "" when it is one of several."""
    if e.branch or not own or f"t/{e.id}" in own:
        return e.branch or f"t/{e.id}"
    return own[0] if len(own) == 1 else ""


def _picks(
    state: core.entry.State, a: argparse.Namespace
) -> tuple[list[str], list[core.entry.Entry]]:
    """(the ids that were named, all tasks asked for): the named ones and the finished
    ones of --stage; without any selector every finished task (R1). Refuses an id that
    is no task."""
    named, bad = arguments.checks.real_ids(state, a.ids)
    bad += [
        f"{i} is of type {state[i].type}: teardown takes task ids"
        for i in named if state[i].type != "task"
    ]
    if bad:
        raise arguments.checks.refuse(bad)
    finished: list[core.entry.Entry] = sorted(
        (e for e in state.values() if e.type == "task" and e.status in FINISHED),
        key=lambda x: x.lines[0],
    )
    picks: list[core.entry.Entry] = [state[i] for i in named]
    if a.stage:
        sid: str = entry_types.naming.resolve(state, a.stage, stage=True)
        picks += [e for e in finished if e.stage == sid and e.id not in named]
    elif not named and not a.branch:
        picks = finished
    return named, picks


# ---- rk teardown --------------------------------------------------------------------


def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk teardown."""
    p: argparse.ArgumentParser = commands.add_parser(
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
    p.add_argument("ids", nargs="*", metavar="ID", help="task ids (before --branch)")
    p.add_argument("--stage", default=None, help="the finished tasks of this stage")
    p.add_argument(
        "--branch", nargs="+", default=[], metavar="NAME",
        help="branches without a task (lane, stage branches), named explicitly",
    )
    p.add_argument(
        "--base", default=None,
        help="the branch a tip must be on (default: pm/config.json `base`, "
        "else main)",
    )
    p.add_argument(
        "--run", action="store_true",
        help="judge every row again and remove the REMOVE rows; exit 1 when a "
        "step fails",
    )


def cmd_teardown(a: argparse.Namespace) -> int:
    """rk teardown (arch2-r1 I1): the plan, one row per task or branch; with
    --run every row is judged again and the REMOVE rows are removed. Writes no
    ledger event; exit 1 when a step of a run failed."""
    repo: Path = arguments.checks.repo_of(a)
    base, rows, main = _teardown_rows(repo, persistence.reading.load(repo), a)
    if a.run:
        return _remove(repo, rows, base, main)
    _print_plan(rows, base, main)
    return 0


def _print_plan(rows: list[_Row], base: str, main: Path) -> None:
    """The rows, each REMOVE or KEEP, and the line that removes them."""
    rem: list[_Row] = [r for r in rows if not r.why]
    print(f"teardown plan, base {base}: {len(rem)} remove, "
          f"{len(rows) - len(rem)} keep")
    for r in rows:
        print(_row_text("KEEP" if r.why else "REMOVE", r, main))
    if rem:
        ids: str = "".join(f" {r.label}" for r in rem if r.entry is not None)
        brs: list[str] = [r.branch for r in rem if r.entry is None]
        more: str = f" --branch {' '.join(brs)}" if brs else ""
        print(f"run it: rk teardown{ids}{more} --base {base} --run{_run_suffix()}")


def _run_suffix() -> str:
    """The tail of the `run it:` line (DB-238), who gives the yes: RUN_USER where the
    hook cannot ask (Codex, Vibe), RUN_ASKED where the guard that asks before a
    teardown --run is enforced (the hook asks once), RUN_ADVISORY where it is
    advisory and nothing asks. None of the five guards names teardown; `delete`
    (the guard on removing things) stands for it. A capability file that
    `harness.load` refuses (ValueError) gets the advisory text: no ask is proven; a
    harness.py that fails to import is an install fault and raises."""
    tool: str = harness.detect_loadable()
    if tool in RUN_USER:
        return RUN_USER[tool]
    if not tool:
        return RUN_ADVISORY
    guards: dict[str, dict[str, str | None]] = cast(
        "dict[str, dict[str, str | None]]", harness.load(tool)["guards"]
    )
    return RUN_ASKED if guards["delete"]["event"] else RUN_ADVISORY


def _row_text(verdict: str, r: _Row, main: Path) -> str:
    """The line of a row: what becomes of it, its branch and worktree, and why it stays
    or which ignored files go with it."""
    wt: str = _rel(r.tree.path, main) if r.tree is not None else "-"
    text: str = (
        f"{verdict:<6} {r.label}  branch {r.branch} {r.tip or '-'}  worktree {wt}"
    )
    if r.why:
        return f"{text}  why: {r.why}"
    return f"{text}  ignored: {' '.join(r.ignored)}" if r.ignored else text


def _remove(repo: Path, rows: list[_Row], base: str, main: Path) -> int:
    """Removes the rows without a reason to stay, prints what became of each and the
    counts; 1 when a step failed."""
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


def _teardown_one(repo: Path, r: _Row, base: str, main: Path) -> str:
    """Remove row `r` (judged REMOVE just now): its worktree, then, after R2 is
    read again (D-337), its branch; prints the receipt. '' or why it failed."""
    gone: str = ""
    if r.tree is not None:
        res: subprocess.CompletedProcess[bytes] | None = project.git_call.git_teardown(
            repo, ["worktree", "remove", str(r.tree.path)]
        )
        if res is None or res.returncode != 0:
            return f"git worktree remove failed: {_git_says(res)}; branch kept"
        gone = f"worktree {_rel(r.tree.path, main)}, "
    tip: str = git.reading.short_hash(repo, f"refs/heads/{r.branch}")
    off: str = _off_base(repo, base, r.branch) if tip else f"no branch {r.branch}"
    if off:
        return f"{gone and 'worktree removed; '}branch kept: {off}"
    res = project.git_call.git_teardown(repo, ["branch", "-D", r.branch])
    if res is None or res.returncode != 0:
        return f"{gone and 'worktree removed; '}git branch -D failed: {_git_says(res)}"
    print(f"removed {r.label}: {gone}branch {r.branch} (was {tip})")
    return ""

"""The worktrees and branches of finished tasks.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git

# ---- teardown (T-303, arch2-r1 I1, R1 to R7; D-335 to D-338) ----------------

FINISHED: tuple[str, ...] = ("done", "dropped", "superseded")
UNFINISHED: tuple[str, ...] = ("open", "running", "staged", "shelved", "planned")
RUN_ASKED: str = "   (the user is asked once)"
RUN_ADVISORY: str = "   (no guard asks here: get the user's yes first)"
RUN_USER: dict[str, str] = {  # its hook cannot ask, so it refuses the lead's --run
    "codex": "   (Codex cannot ask: the user runs this line)",
    "vibe": "   (Vibe cannot ask: the user runs this line)",
}


def _run_suffix() -> str:
    """The tail of the `run it:` line (DB-238), who gives the yes: RUN_USER where the
    hook cannot ask (Codex, Vibe), RUN_ASKED where the guard that asks before a
    teardown --run is enforced (the hook asks once), RUN_ADVISORY where it is
    advisory and nothing asks. None of the five guards names teardown; `delete`
    (the guard on removing things) stands for it. A capability file that
    `harness.load` refuses (ValueError) gets the advisory text: no ask is proven; a
    harness.py that fails to import is an install fault and raises."""
    tool: str = core.model._detected()
    if tool in RUN_USER:
        return RUN_USER[tool]
    if not tool:
        return RUN_ADVISORY
    from research_kit.scripts import harness

    guards: dict[str, dict[str, str | None]] = cast(
        "dict[str, dict[str, str | None]]", harness.load(tool)["guards"]
    )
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
    res: subprocess.CompletedProcess[bytes] | None = git.reading._git_teardown(
        repo, ["worktree", "list", "--porcelain", "-z"]
    )
    if res is not None and res.returncode == 129:
        return _plain_worktrees(repo)
    if res is None or res.returncode != 0:
        raise core.model.LedgerError(
            f"teardown: git worktree list failed: {_git_says(res)}"
        )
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

    def doubt(why: str) -> core.model.LedgerError:
        return core.model.LedgerError(
            f"teardown: git older than 2.36 and its worktree list is in doubt ({why});"
            " nothing removed: git 2.36+ reads every worktree path whole"
        )

    res: subprocess.CompletedProcess[bytes] | None = git.reading._git_teardown(
        repo, ["worktree", "list", "--porcelain"]
    )
    if res is None or res.returncode != 0:
        raise core.model.LedgerError(
            f"teardown: git worktree list failed: {_git_says(res)}"
        )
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
    cd: subprocess.CompletedProcess[bytes] | None = git.reading._git(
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
    res: subprocess.CompletedProcess[bytes] | None = git.reading._git(
        repo, ["show", "-s", "--format=%h", f"{base}..refs/heads/{branch}", "--"]
    )
    if res is None or res.returncode != 0:
        return f"git cannot compare it with {base}"
    n: int = len(res.stdout.split())
    return f"{n} commit{'s' if n > 1 else ''} not on {base}" if n else ""


def _why_keep(
    repo: Path,
    state: dict[str, core.model.Entry],
    row: _Row,
    e: core.model.Entry | None,
    trees: list[_Tree],
    bases: set[str],
    base: str,
) -> str:
    """Fill row.tip, tree and ignored; the first reason to keep the row, in the
    order R1, R4, R2, R3, R5 (I1; `no branch` before R2), or '' (REMOVE)."""
    br: str = row.branch
    if not ledger.constants.GITNAME_RE.match(br):
        return f"{br}: not a branch name"
    row.tip = git.reading._short(repo, f"refs/heads/{br}")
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
            f"t/{n}" for n in (x.id, *core.model.numbers_before(x))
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
    st: subprocess.CompletedProcess[bytes] | None = git.reading._git(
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
    for w in ledger.constants.WASTE_DIRS:  # R5 (D-335: other ignored files go with it)
        p: Path = t.path / w
        if p.is_dir() and any(p.iterdir()):
            return f"worktree holds waste in {w}"
    return ""


def _teardown_rows(
    repo: Path, state: dict[str, core.model.Entry], a: argparse.Namespace
) -> tuple[str, list[_Row], Path]:
    """(base, judged rows, main checkout) of rk teardown's selectors: the named
    tasks, the finished tasks of --stage, the --branch names; none of them =
    every finished task with an existing branch (R1)."""
    if a.base is not None and not ledger.constants.GITNAME_RE.match(a.base):
        raise core.model.LedgerError(f"--base {a.base}: not a branch name")
    for b in a.branch:
        if not ledger.constants.GITNAME_RE.match(b):
            raise core.model.LedgerError(f"--branch {b}: not a branch name")
    cfg_base: str = str(core.config.read_config(repo).get("base", "main"))
    base: str = a.base or cfg_base
    skip: str = git.reading._git_skip(repo)
    if skip:
        raise core.model.LedgerError(f"teardown needs git: {skip.split(';')[0]}")
    named, bad = ledger.inputs._ids(state, a.ids)
    bad += [
        f"{i} is a {state[i].type}: teardown takes task ids"
        for i in named if state[i].type != "task"
    ]
    if bad:
        raise ledger.inputs._refuse(bad)
    tasks: list[core.model.Entry] = sorted(
        (e for e in state.values() if e.type == "task" and e.status in FINISHED),
        key=lambda x: x.lines[0],
    )
    picks: list[core.model.Entry] = [state[i] for i in named]
    if a.stage:
        sid: str = core.model.resolve(state, a.stage, stage=True)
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
        res: subprocess.CompletedProcess[bytes] | None = git.reading._git_teardown(
            repo, ["worktree", "remove", str(r.tree.path)]
        )
        if res is None or res.returncode != 0:
            return f"git worktree remove failed: {_git_says(res)}; branch kept"
        gone = f"worktree {_rel(r.tree.path, main)}, "
    tip: str = git.reading._short(repo, f"refs/heads/{r.branch}")
    off: str = _off_base(repo, base, r.branch) if tip else f"no branch {r.branch}"
    if off:
        return f"{gone and 'worktree removed; '}branch kept: {off}"
    res = git.reading._git_teardown(repo, ["branch", "-D", r.branch])
    if res is None or res.returncode != 0:
        return f"{gone and 'worktree removed; '}git branch -D failed: {_git_says(res)}"
    print(f"removed {r.label}: {gone}branch {r.branch} (was {tip})")
    return ""


def _cmd_teardown(a: argparse.Namespace) -> int:
    """rk teardown (arch2-r1 I1): the plan, one row per task or branch; with
    --run every row is judged again and the REMOVE rows are removed. Writes no
    ledger event; exit 1 when a step of a run failed."""
    repo: Path = ledger.inputs._repo(a)
    base, rows, main = _teardown_rows(repo, core.store.load(repo), a)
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

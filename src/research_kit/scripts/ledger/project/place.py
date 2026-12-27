"""Where the project lies, its main checkout and the folder of its cache."""

from __future__ import annotations

import contextlib
import os
import re
import sys
import time
from datetime import datetime
from itertools import count
from pathlib import Path, PurePath

from research_kit.scripts import ledger

WIN_REPLACE_TRIES: int = 40  # about 2 s for an editor or scanner to let go


# ---- where the ledger is ------------------------------------------------------------
def _worktree_main(gitdir: PurePath) -> PurePath | None:
    """<main> when `gitdir` is <main>/.git/worktrees/<name>; else None, also for a
    path below <name> (a submodule in a worktree)."""
    trees: PurePath = gitdir.parent
    if trees.name != "worktrees" or trees.parent.name != ".git":
        return None
    return trees.parent.parent


def has_ledger(d: Path) -> bool:
    """`d` is a project: it holds pm/ledger.jsonl, or weekly files that lost it. Those
    must not be passed over: a project further up would get their entries. False too
    for a folder that may not be entered (Path.is_file raises there on Python 3.9)."""
    weeks: Path = d / ledger.constants.DIR_REL
    return os.path.isfile(d / ledger.constants.LEDGER_REL) or (
        os.path.isdir(weeks) and any(weeks.glob(ledger.constants.WEEK_GLOB))
    )


def main_of(d: Path) -> Path | None:
    """The main checkout when `d` is a git worktree (`.git` file ->
    <main>/.git/worktrees/<name>, nothing below it), its path as that file has it; else
    None, e.g. for a submodule, also one inside a worktree. Never runs git."""
    git: Path | None = _git_file(d)
    main: PurePath | None = _worktree_main(git) if git else None
    return Path(main) if main else None


def linked_main(d: Path) -> Path | None:
    """`main_of` when that checkout holds the ledger, else None."""
    main: Path | None = main_of(d)
    return main if main and has_ledger(main) else None


def main_checkout(d: Path) -> Path:
    """The real path of `linked_main`, else `d`."""
    main: Path | None = linked_main(d)
    return main.resolve() if main else d


def _git_file(d: Path) -> Path | None:
    """The git folder that the `.git` file in `d` names, as written there; None without
    such a file. The one reader of that file."""
    git: Path = d / ".git"
    if not git.is_file():
        return None
    try:
        # a path on Linux may hold bytes that are not UTF-8
        text: str = os.fsdecode(git.read_bytes())
    except (OSError, ValueError):
        return None
    m: re.Match[str] | None = re.match(r"gitdir:[ \t]*(\S.*)", text)
    return d / m[1].strip() if m and "\0" not in m[1] else None


def checkout(d: Path) -> Path | None:
    """The top of the git checkout that `d` is in: the nearest folder with a `.git`,
    whatever that is; None outside git."""
    return next((t for t in (d, *d.parents) if os.path.lexists(t / ".git")), None)


def git_folder(repo: Path) -> Path | None:
    """The git folder of the checkout that `repo` is in, also as a folder below its
    top; None outside git. Never runs git."""
    top: Path | None = checkout(repo)
    if top is None or (top / ".git").is_dir():
        return top and top / ".git"
    git: Path | None = _git_file(top)  # a linked worktree or a submodule
    return git and Path(os.path.realpath(git))


def nearest_repo(start: Path, own_git: bool = False) -> Path | None:
    """Dir holding the ledger (`has_ledger`): `start` or a parent, with `own_git` none
    above the git checkout that `start` is in; None without one. The path is as written,
    not resolved.

    In a git worktree, the main checkout's ledger is the one used, also when the
    worktree has no pm/ (local-only: pm/ is not in git).
    """
    top: Path | None = checkout(start)
    folders: list[Path] = [start, *start.parents]
    if own_git and top is not None:
        folders = folders[:folders.index(top) + 1]
    for d in folders:
        if has_ledger(d):
            return linked_main(d) or d
    return top and linked_main(top)


def find_repo(start: Path, explicit: bool = False) -> Path:
    """The real path of the project: `start` itself when `explicit`, else its
    `nearest_repo`; refuses when there is none."""
    start = start.resolve()
    found: Path | None = (
        nearest_repo(start) if not explicit else start if has_ledger(start) else None
    )
    if found is not None:
        return found.resolve()
    where: str = "" if explicit else " or above"
    raise ledger.errors.LedgerError(
        f"no {ledger.constants.LEDGER_REL} in {start}{where}; run rk init or pass "
        "--repo"
    )


def repo_for(given: Path | None) -> Path:
    """The project a command works on: --repo as `given`, else the one around the
    current folder."""
    return find_repo(given, explicit=True) if given else find_repo(Path.cwd())


def cache_folder() -> Path | None:
    """rk's folder in the user's cache: under $XDG_CACHE_HOME when that is absolute,
    else ~/.cache; None without a home."""
    xdg: str = os.environ.get("XDG_CACHE_HOME", "")
    try:
        base: Path = Path(xdg) if os.path.isabs(xdg) else Path.home() / ".cache"
    except RuntimeError:
        return None
    return base / "research-kit"


# ---- writing a file -----------------------------------------------------------------
def free(folder: Path, start: str, end: str = "") -> Path:
    """A path in `folder`, which is made, that nothing has yet: `start`, the time and
    `end`, with a number when there is one of this second."""
    folder.mkdir(parents=True, exist_ok=True)
    name: str = f"{start}{datetime.now():%Y%m%d-%H%M%S}"
    return next(
        x for n in count(1)
        if not os.path.lexists(x := folder / f"{name}{f'-{n}' * (n > 1)}{end}")
    )


def swap(one: Path, two: Path) -> bool:
    """The files `one` and `two` change names in one step, so that neither name is
    without a file at any moment. False, and nothing is changed, when one is missing and
    where that cannot be done: on Windows, on FAT and on some network drives."""
    if ledger.constants.WINDOWS:
        return False
    a, b = os.fsencode(one), os.fsencode(two)
    try:
        import ctypes  # not every Python has it, and only a move needs it

        libc: ctypes.CDLL = ctypes.CDLL(None)
        if sys.platform == "darwin":
            return bool(libc.renamex_np(a, b, 2) == 0)  # RENAME_SWAP
        # AT_FDCWD twice, RENAME_EXCHANGE
        return bool(libc.renameat2(-100, a, -100, b, 2) == 0)
    except (ImportError, AttributeError, OSError):
        return False


def replace_file(src: Path, dst: Path) -> None:
    """os.replace. On Windows it fails while another process has `dst` open (an
    editor, an indexer, a virus scanner): retried for about two seconds."""
    for _ in range(WIN_REPLACE_TRIES if ledger.constants.WINDOWS else 0):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(ledger.constants.WIN_POLL_S)
    os.replace(src, dst)


def write_replacing(path: Path, data: bytes, private: bool = False) -> None:
    """`data` in the place of the file `path`, whole or not at all: written beside it,
    where no link is followed, then put in its place. An error leaves nothing behind.

    Two rk must not do this at once (a lock), unless it is `private`: a file of rk's
    cache, which only the user reads. The one beside it then has a name of this
    process; in the project it is always the same, so that none pile up in git."""
    beside: Path = path.with_name(
        f".{path.name}.{os.getpid()}.tmp" if private else f"{path.name}.tmp")

    def new(name: str, flags: int) -> int:
        """Opens it for the user alone, or with the rights every new file gets."""
        return os.open(name, flags, 0o600 if private else 0o666)

    beside.unlink(missing_ok=True)  # of a killed rk, or a link that somebody put there
    try:
        with open(beside, "xb", opener=new) as fh:
            fh.write(data)
        replace_file(beside, path)
    except BaseException:
        with contextlib.suppress(OSError):
            beside.unlink(missing_ok=True)
        raise


def write_utf8(path: Path, text: str) -> None:
    """`text` as UTF-8 with \\n line ends on every OS. Path.write_text would use
    the Windows code page and \\r\\n there (its newline= needs Python 3.10)."""
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)

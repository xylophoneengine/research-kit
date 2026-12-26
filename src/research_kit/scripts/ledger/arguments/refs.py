"""May an entry name this file?

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import os
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, project

# ---- linked worktrees ---------------------------------------------------------------


def _linked_wt(repo: Path, p: Path) -> Path | None:
    """The linked git worktree of main checkout `repo` that path `p` lies in,
    nested in the repo (pm/worktrees/) or beside it, with or without a pm/ of
    its own: the nearest folder from `p` up with a `.git`, when that `.git`
    points at `repo` (`main_checkout`); else None (bughunt H1, M3)."""
    top: Path = repo.resolve()
    p = p.resolve()
    for d in [p, *p.parents]:
        if d == top:
            return None
        if os.path.lexists(d / ".git"):
            return d if project.place.main_checkout(d).resolve() == top else None
    return None


def _worktree(repo: Path) -> Path | None:
    """The linked worktree of `repo` the cwd is in (find_repo sends its ledger
    calls to `repo`, the main checkout); else None."""
    return _linked_wt(repo, Path.cwd())


def _wt_hint(repo: Path, wt: Path) -> str:
    """Why a file that is only in worktree `wt` does not count, and what to do."""
    return (
        f"a ref is checked against the main checkout {repo}, which holds the "
        f"ledger, not against the worktree {wt}: merge first, or give the path "
        "relative to the repo root once the file is there"
    )


# ---- what was typed, as stored ------------------------------------------------------


def _abs_rel(r: str, roots: list[Path]) -> str | None:
    """Absolute path `r` relative to the first of `roots` it lies under (a
    trailing / kept); None if under none."""
    for root in roots:
        try:
            rel: str = Path(r).resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
        return rel + ("/" if r.endswith("/") and rel != "." else "")
    return None


def _posix_ref(ref: str) -> str:
    """A path ref with Windows separators turned into /, the one form the ledger
    stores. Only on Windows: elsewhere a backslash is a legal file name byte."""
    return (
        ref.replace("\\", "/")
        if ledger.constants.WINDOWS and core.refs.is_path(ref)
        else ref
    )


def rel_refs(
    repo: Path, refs: list[str], flag: str = "--ref", strict: bool = True
) -> list[str]:
    """`refs` with absolute paths under the repo root made repo-relative (the
    ledger is committed: no home paths in it); an absolute path into a linked
    worktree of the repo (`_linked_wt`) relative to that worktree, never as a
    path into it. `strict`: refuse an empty ref and a path outside the repo
    (absolute or ../); else such a ref stays as given (--ref-drop must be able
    to name an old bad ref). Windows separators become / first (_posix_ref)."""
    out: list[str] = []
    for given in refs:
        if strict and not given.strip():
            raise ledger.errors.LedgerError(
                f"{flag} '': empty; give a path, a URL or doi:..."
            )
        r: str = _posix_ref(given)
        rel: str = r
        if core.refs.is_path(r) and Path(r).is_absolute():
            wt: Path | None = _linked_wt(repo, Path(r))
            rel = _abs_rel(r, [repo] if wt is None else [wt]) or r
        rel = core.refs.norm_ref(rel)
        if strict and core.refs.is_outside(rel):
            raise ledger.errors.LedgerError(
                f"{flag} {given}: outside the repo {repo.resolve()}; a ref is a path "
                "relative to the repo root, a URL (://) or doi:..."
            )
        out.append(rel)
    return out


# ---- refs that must exist -----------------------------------------------------------


def exists(p: Path) -> bool:
    """True if p exists; an over-long name is absent, not an error.

    Path.exists() raises OSError for it before Python 3.12.
    """
    return os.path.exists(p)


def check_refs(repo: Path, refs: list[str]) -> list[str]:
    """`refs` made repo-relative (rel_refs); refused if a path does not exist
    in the checkout that holds the ledger. A ref given in or into a linked
    worktree (the cwd's, or an absolute path into one) says so (H1, M3)."""
    out: list[str] = rel_refs(repo, refs)
    here: Path | None = _worktree(repo)
    missing: list[tuple[str, Path | None]] = []  # (ref, the worktree it was given in)
    for r, given in zip(out, map(_posix_ref, refs)):
        into: bool = core.refs.is_path(given) and Path(given).is_absolute()
        wt: Path | None = _linked_wt(repo, Path(given)) if into else here
        if core.refs.is_path(r) and not exists(repo / r):
            missing.append((r, wt))
    if missing:
        raise ledger.errors.LedgerError(_missing_text(repo, missing, here))
    return out


def _missing_text(
    repo: Path, missing: list[tuple[str, Path | None]], here: Path | None
) -> str:
    """The refusal of refs that do not exist; only those that a worktree has when there
    are any. `here`: the worktree the cwd is in."""
    only_wt: list[tuple[str, Path]] = [
        (r, wt) for r, wt in missing if wt is not None and exists(wt / r)
    ]
    if only_wt:
        first: Path = only_wt[0][1]
        this: str = "this" if first == here else "the"
        return (
            f"--ref {', '.join(r for r, _ in only_wt)}: exists in {this} worktree "
            f"{first} but not in the main checkout; {_wt_hint(repo, first)}"
        )
    in_wt: Path | None = next((wt for _, wt in missing if wt is not None), None)
    return (
        f"--ref {', '.join(r for r, _ in missing)}: no such file or folder "
        f"(relative to the repo root {repo}); write it first, or give a URL "
        "(://) or doi:..." + (f"; {_wt_hint(repo, in_wt)}" if in_wt else "")
    )

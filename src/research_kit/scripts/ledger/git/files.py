"""The files an entry names.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import os
import posixpath
from collections.abc import Callable
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git


def _linked_wt(repo: Path, p: Path) -> Path | None:
    """The linked git worktree of main checkout `repo` that path `p` lies in,
    nested in the repo (pm/worktrees/) or beside it, with or without a pm/ of
    its own: the nearest folder from `p` up with a `.git`, when that `.git`
    points at `repo` (`_main_checkout`); else None (bughunt H1, M3)."""
    top: Path = repo.resolve()
    p = p.resolve()
    for d in [p, *p.parents]:
        if d == top:
            return None
        if os.path.lexists(d / ".git"):
            return d if core.model._main_checkout(d).resolve() == top else None
    return None


def _worktree(repo: Path) -> Path | None:
    """The linked worktree of `repo` the cwd is in (find_repo sends its ledger
    calls to `repo`, the main checkout); else None."""
    return _linked_wt(repo, Path.cwd())


def _wt_hint(repo: Path, wt: Path) -> str:
    return (
        f"a ref is checked against the main checkout {repo}, which holds the "
        f"ledger, not against the worktree {wt}: merge first, or give the path "
        "relative to the repo root once the file is there"
    )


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
        if ledger.constants.WINDOWS and git.reading._is_path(ref)
        else ref
    )


def _norm_ref(ref: str) -> str:
    """A path ref in one spelling (`./pm//x/../y/` -> `pm/y/`, a trailing /
    kept); a URL, doi:... or an empty ref as given (bughunt L1)."""
    if not ref or not git.reading._is_path(ref):
        return ref
    n: str = posixpath.normpath(ref)
    return n + "/" if ref.endswith("/") and n not in (".", "/") else n


def _rel_refs(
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
            raise core.model.LedgerError(
                f"{flag} '': empty; give a path, a URL or doi:..."
            )
        r: str = _posix_ref(given)
        rel: str = r
        if git.reading._is_path(r) and Path(r).is_absolute():
            wt: Path | None = _linked_wt(repo, Path(r))
            rel = _abs_rel(r, [repo] if wt is None else [wt]) or r
        rel = _norm_ref(rel)
        if strict and git.reading._outside(rel):
            raise core.model.LedgerError(
                f"{flag} {given}: outside the repo {repo.resolve()}; a ref is a path "
                "relative to the repo root, a URL (://) or doi:..."
            )
        out.append(rel)
    return out


def _there(p: Path) -> bool:
    """True if p exists; an over-long name is absent, not an error.

    Path.exists() raises OSError for it before Python 3.12.
    """
    return os.path.exists(p)


def _check_refs(repo: Path, refs: list[str]) -> list[str]:
    """`refs` made repo-relative (_rel_refs); refused if a path does not exist
    in the checkout that holds the ledger. A ref given in or into a linked
    worktree (the cwd's, or an absolute path into one) says so (H1, M3)."""
    out: list[str] = _rel_refs(repo, refs)
    here: Path | None = _worktree(repo)
    wts: list[Path | None] = [
        _linked_wt(repo, Path(p))
        if git.reading._is_path(p) and Path(p).is_absolute()
        else here
        for p in map(_posix_ref, refs)
    ]
    missing: list[tuple[str, Path | None]] = [
        (r, wt)
        for r, wt in zip(out, wts)
        if git.reading._is_path(r) and not _there(repo / r)
    ]
    only_wt: list[tuple[str, Path]] = [
        (r, wt) for r, wt in missing if wt is not None and _there(wt / r)
    ]
    if only_wt:
        wt: Path = only_wt[0][1]
        this: str = "this" if wt == here else "the"
        raise core.model.LedgerError(
            f"--ref {', '.join(r for r, _ in only_wt)}: exists in {this} worktree "
            f"{wt} but not in the main checkout; {_wt_hint(repo, wt)}"
        )
    if missing:
        in_wt: Path | None = next((wt for _, wt in missing if wt is not None), None)
        raise core.model.LedgerError(
            f"--ref {', '.join(r for r, _ in missing)}: no such file or folder "
            f"(relative to the repo root {repo}); write it first, or give a URL "
            "(://) or doi:..." + (f"; {_wt_hint(repo, in_wt)}" if in_wt else "")
        )
    return out


def _moved_ref(repo: Path, r: str, old: str, new: str) -> str | None:
    """`r` with the leading path `old` (whole path components, compared after
    normpath, so ./pm/x matches pm/x) replaced by `new`; None if no match. `old`
    and `new`: normpath'd repo paths."""
    if not git.reading._is_path(r):
        return None
    n: str = posixpath.normpath(_rel_refs(repo, [r], strict=False)[0])
    if n != old and not n.startswith(old + "/"):
        return None
    return new + n[len(old):] + ("/" if r.endswith("/") else "")


def _refs_moved(
    repo: Path, state: dict[str, core.model.Entry], old: str, new: str
) -> tuple[dict[str, list[str]], int]:
    """The new refs of each entry with a ref under folder `old` (moved to `new`),
    by id, and how many ref strings change."""
    out: dict[str, list[str]] = {}
    k: int = 0
    for e in sorted(state.values(), key=lambda x: x.lines[0]):
        pairs: list[tuple[str, str | None]] = [
            (r, _moved_ref(repo, r, old, new)) for r in e.refs
        ]
        hits: int = sum(1 for _, m in pairs if m is not None)
        if hits:
            k += hits
            out[e.id] = list(dict.fromkeys(m or r for r, m in pairs))
    return out, k


def _append_renaming(
    repo: Path,
    build: Callable[[dict[str, core.model.Entry]], list[dict[str, object]]],
    moves: list[tuple[Path, Path]],
) -> dict[str, core.model.Entry]:
    """`append`; the folder renames `build` made (it lists them in `moves`, as
    its last step) are undone, under the lock, when anything fails before the
    ledger lines are written. A failure after that keeps them: the ledger and
    the folder are both new, and the error goes on."""

    def undo() -> None:
        for src, dst in reversed(moves):
            os.rename(dst, src)

    return core.store.append(repo, build, undo)


def _cmd_reref(a: argparse.Namespace) -> int:
    repo: Path = ledger.inputs._repo(a)
    who: str = core.model._name(a.who, "--who")
    if not a.old.strip() or not a.new.strip():
        raise core.model.LedgerError("reref needs a non-empty OLD and NEW")
    # NEW as any --ref (absolute inside the repo made relative; outside refused);
    # OLD made relative the same way, but may name an old ref outside the repo
    old: str = posixpath.normpath(_rel_refs(repo, [a.old], "OLD", strict=False)[0])
    new: str = posixpath.normpath(_rel_refs(repo, [a.new], "NEW")[0])
    if new == old or new.startswith(old + "/"):
        raise core.model.LedgerError(
            f"reref: NEW {a.new} lies inside OLD {a.old}; a second run would apply "
            "again: move to a path outside OLD"
        )

    changed: list[tuple[str, str, str]] = []  # (id, old ref, new ref)

    def plan(state: dict[str, core.model.Entry]) -> list[dict[str, object]]:
        changed.clear()
        out: list[dict[str, object]] = []
        for e in sorted(state.values(), key=lambda x: x.lines[0]):
            pairs: list[tuple[str, str | None]] = [
                (r, _moved_ref(repo, r, old, new)) for r in e.refs
            ]
            hits: list[tuple[str, str]] = [(r, m) for r, m in pairs if m is not None]
            if not hits:
                continue
            refs: list[str] = list(dict.fromkeys(m or r for r, m in pairs))
            changed.extend((e.id, r, m) for r, m in hits)
            out.append(core.model.make_event(who, "set", e.id, {"refs": refs}))
        missing: list[str] = [
            f"{i} {n}"
            for i, _, n in changed
            if git.reading._is_path(n) and not _there(repo / n)
        ]
        if missing:
            more: str = f"\n  +{len(missing) - 20} more" if len(missing) > 20 else ""
            lines: str = "\n  ".join(missing[:20])
            raise core.model.LedgerError(
                f"reref refused, nothing written: {len(missing)} new path(s) do not "
                f"exist (move the files first):\n  {lines}{more}"
            )
        return out

    if a.dry_run:
        plan(core.store.load(repo))
    else:
        core.store.append(repo, plan)
    if not changed:
        print(f"no ref starts with '{a.old}'; nothing written")
        return 0
    for eid, o, n in changed:
        print(f"{eid} {o} -> {n}")
    n_ids: int = len({i for i, _, _ in changed})
    verb: str = "would change" if a.dry_run else "changed"
    tail: str = " (dry run, nothing written)" if a.dry_run else ""
    print(f"{verb} {len(changed)} refs of {n_ids} entries{tail}")
    return 0

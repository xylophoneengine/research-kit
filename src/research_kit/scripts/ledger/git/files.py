"""The files an entry names, and rk reref when they were moved.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import os
import posixpath
from collections.abc import Callable, Iterator
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git

MISSING_SHOWN: int = 20  # new paths that rk reref names in its refusal


# ---- linked worktrees ---------------------------------------------------------------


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
    """Why a file that is only in worktree `wt` does not count, and what to do."""
    return (
        f"a ref is checked against the main checkout {repo}, which holds the "
        f"ledger, not against the worktree {wt}: merge first, or give the path "
        "relative to the repo root once the file is there"
    )


# ---- one form for every ref ---------------------------------------------------------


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


# ---- refs that must exist -----------------------------------------------------------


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
    missing: list[tuple[str, Path | None]] = []  # (ref, the worktree it was given in)
    for r, given in zip(out, map(_posix_ref, refs)):
        into: bool = git.reading._is_path(given) and Path(given).is_absolute()
        wt: Path | None = _linked_wt(repo, Path(given)) if into else here
        if git.reading._is_path(r) and not _there(repo / r):
            missing.append((r, wt))
    if missing:
        raise core.model.LedgerError(_missing_text(repo, missing, here))
    return out


def _missing_text(
    repo: Path, missing: list[tuple[str, Path | None]], here: Path | None
) -> str:
    """The refusal of refs that do not exist; only those that a worktree has when there
    are any. `here`: the worktree the cwd is in."""
    only_wt: list[tuple[str, Path]] = [
        (r, wt) for r, wt in missing if wt is not None and _there(wt / r)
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


# ---- refs to moved files ------------------------------------------------------------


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


def _moves(
    repo: Path, state: core.model.State, old: str, new: str
) -> Iterator[tuple[str, list[str], list[tuple[str, str]]]]:
    """(id, its refs after the move, the (old, new) refs that change) of each entry with
    a ref under `old`, in the order they were added."""
    for e in sorted(state.values(), key=lambda x: x.lines[0]):
        pairs: list[tuple[str, str | None]] = [
            (r, _moved_ref(repo, r, old, new)) for r in e.refs
        ]
        hits: list[tuple[str, str]] = [(r, m) for r, m in pairs if m is not None]
        if hits:
            yield e.id, list(dict.fromkeys(m or r for r, m in pairs)), hits


def _refs_moved(
    repo: Path, state: core.model.State, old: str, new: str
) -> tuple[dict[str, list[str]], int]:
    """The new refs of each entry with a ref under folder `old` (moved to `new`),
    by id, and how many ref strings change."""
    out: dict[str, list[str]] = {}
    k: int = 0
    for eid, refs, hits in _moves(repo, state, old, new):
        out[eid] = refs
        k += len(hits)
    return out, k


def _append_renaming(
    repo: Path,
    build: Callable[[core.model.State], list[dict[str, object]]],
    moves: list[tuple[Path, Path]],
) -> core.model.State:
    """`append`; the folder renames `build` made (it lists them in `moves`, as
    its last step) are undone, under the lock, when anything fails before the
    ledger lines are written. A failure after that keeps them: the ledger and
    the folder are both new, and the error goes on."""

    def undo() -> None:
        """Gives every folder its old name, the last one first."""
        for src, dst in reversed(moves):
            os.rename(dst, src)

    return core.store.append(repo, build, undo)


# ---- rk reref -----------------------------------------------------------------------


def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk reref."""
    p: argparse.ArgumentParser = commands.add_parser(
        "reref",
        parents=[common],
        description="Replace the leading OLD of every ref that starts with OLD by "
        "NEW, on all entries (imported, done and those of a done stage too), "
        "after the files were moved. All or nothing: refused, nothing written, "
        "when a new path does not exist. One set event (refs) per changed entry.",
    )
    p.add_argument("old", metavar="OLD", help="path prefix, e.g. pm/waste/team/03b/")
    p.add_argument("new", metavar="NEW", help="replacement prefix")
    p.add_argument("--dry-run", action="store_true")


def _cmd_reref(a: argparse.Namespace) -> int:
    """rk reref: gives the refs under OLD their new place, prints each; refuses all when
    one new path does not exist."""
    repo: Path = ledger.inputs._repo(a)
    who: str = core.model._name(a.who, "--who")
    old, new = _old_new(repo, a)
    changed: list[tuple[str, str, str]] = []  # (id, old ref, new ref)

    def build(state: core.model.State) -> list[dict[str, object]]:
        """One event for each entry that changes; fills `changed`."""
        changed.clear()
        out: list[dict[str, object]] = []
        for eid, refs, hits in _moves(repo, state, old, new):
            changed.extend((eid, r, m) for r, m in hits)
            out.append(core.model.make_event(who, "set", eid, {"refs": refs}))
        _refuse_missing(repo, changed)
        return out

    if a.dry_run:
        build(core.store.load(repo))
    else:
        core.store.append(repo, build)
    if not changed:
        print(f"no ref starts with '{a.old}'; nothing written")
        return 0
    for eid, r, m in changed:
        print(f"{eid} {r} -> {m}")
    n: int = len({i for i, _, _ in changed})
    verb: str = "would change" if a.dry_run else "changed"
    tail: str = " (dry run, nothing written)" if a.dry_run else ""
    print(f"{verb} {len(changed)} refs of {n} entries{tail}")
    return 0


def _old_new(repo: Path, a: argparse.Namespace) -> tuple[str, str]:
    """OLD and NEW as paths in the repo; refuses an empty one and a NEW inside OLD."""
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
    return old, new


def _refuse_missing(repo: Path, changed: list[tuple[str, str, str]]) -> None:
    """Refuses new refs without a file."""
    missing: list[str] = [
        f"{i} {m}"
        for i, _, m in changed
        if git.reading._is_path(m) and not _there(repo / m)
    ]
    if not missing:
        return
    rest: int = len(missing) - MISSING_SHOWN
    more: str = f"\n  +{rest} more" if rest > 0 else ""
    lines: str = "\n  ".join(missing[:MISSING_SHOWN])
    raise core.model.LedgerError(
        f"reref refused, nothing written: {len(missing)} new path(s) do not "
        f"exist (move the files first):\n  {lines}{more}"
    )

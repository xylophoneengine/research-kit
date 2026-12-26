"""rk reref: the refs of entries whose files were moved.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import posixpath
from collections.abc import Iterator
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, persistence, project
from research_kit.scripts.ledger.core import entry_types

MISSING_SHOWN: int = 20  # new paths that rk reref names in its refusal


# ---- refs to moved files ------------------------------------------------------------


def _moved_ref(repo: Path, r: str, old: str, new: str) -> str | None:
    """`r` with the leading path `old` (whole path components, compared after
    normpath, so ./pm/x matches pm/x) replaced by `new`; None if no match. `old`
    and `new`: normpath'd repo paths."""
    if not core.refs.is_path(r):
        return None
    n: str = posixpath.normpath(arguments.refs.rel_refs(repo, [r], strict=False)[0])
    if n != old and not n.startswith(old + "/"):
        return None
    return new + n[len(old):] + ("/" if r.endswith("/") else "")


def ref_moves(
    repo: Path, state: core.entry.State, old: str, new: str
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


def cmd_reref(a: argparse.Namespace) -> int:
    """rk reref: gives the refs under OLD their new place, prints each; refuses all when
    one new path does not exist."""
    repo: Path = arguments.checks.repo_of(a)
    who: str = entry_types.naming.valid_name(a.who, "--who")
    old, new = _old_new(repo, a)
    changed: list[tuple[str, str, str]] = []  # (id, old ref, new ref)

    def build(state: core.entry.State) -> list[dict[str, object]]:
        """One event for each entry that changes; fills `changed`."""
        changed.clear()
        out: list[dict[str, object]] = []
        for eid, refs, hits in ref_moves(repo, state, old, new):
            changed.extend((eid, r, m) for r, m in hits)
            out.append(project.session.make_event(who, "set", eid, {"refs": refs}))
        _refuse_missing(repo, changed)
        return out

    if a.dry_run:
        build(persistence.reading.load(repo))
    else:
        persistence.writing.append(repo, build)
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
        raise ledger.errors.LedgerError("reref needs a non-empty OLD and NEW")
    # NEW as any --ref (absolute inside the repo made relative; outside refused);
    # OLD made relative the same way, but may name an old ref outside the repo
    typed: list[str] = arguments.refs.rel_refs(repo, [a.old], "OLD", strict=False)
    old: str = posixpath.normpath(typed[0])
    new: str = posixpath.normpath(
        arguments.refs.rel_refs(repo, [a.new], "NEW")[0]
    )
    if new == old or new.startswith(old + "/"):
        raise ledger.errors.LedgerError(
            f"reref: NEW {a.new} lies inside OLD {a.old}; a second run would apply "
            "again: move to a path outside OLD"
        )
    return old, new


def _refuse_missing(repo: Path, changed: list[tuple[str, str, str]]) -> None:
    """Refuses new refs without a file."""
    missing: list[str] = [
        f"{i} {m}"
        for i, _, m in changed
        if core.refs.is_path(m) and not arguments.refs.exists(repo / m)
    ]
    if not missing:
        return
    rest: int = len(missing) - MISSING_SHOWN
    more: str = f"\n  +{rest} more" if rest > 0 else ""
    lines: str = "\n  ".join(missing[:MISSING_SHOWN])
    raise ledger.errors.LedgerError(
        f"reref refused, nothing written: {len(missing)} new path(s) do not "
        f"exist (move the files first):\n  {lines}{more}"
    )

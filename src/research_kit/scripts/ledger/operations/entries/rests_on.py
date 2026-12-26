"""The option --rests-on of rk add, set and supersede."""

from __future__ import annotations

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import sqlite


# ---- --rests-on ---------------------------------------------------------------------
def named(state: core.entry.State, given: list[str]) -> list[str]:
    """The decisions that --rests-on names; refuses another entry, and a value that
    names none."""
    ids: list[str] = arguments.checks.real_links(state, given, "--rests-on")
    if given and not ids:
        raise ledger.errors.LedgerError(
            "--rests-on needs the id of a decision: --rests-on D-<n>"
        )
    for i in ids:
        if state[i].type != "decision":
            raise ledger.errors.LedgerError(
                f"--rests-on {i}: {i} is "
                f"{entry_types.naming.with_article(state[i].type)}, and "
                f"an entry rests on a decision; name another entry with --link {i}"
            )
    return ids


def put(
    state: core.entry.State, given: list[str], f: core.entry.Fields,
    links: list[str], e: core.entry.Entry | None = None, drop: list[str] | None = None,
) -> None:
    """Puts what --rests-on names into the fields `f` of the entry `e`, None for a new
    one, and into its links; `links`: those it has where `f` sets none. What
    --rests-on-drop names (`drop`) goes, its link stays. Refuses an entry that cannot
    say it."""
    if not given and not drop:
        return
    if (
        e is not None
        and (typ := str(f.get("type", e.type))) not in entry_types.basis.CARRIERS
    ):
        raise ledger.errors.LedgerError(
            f"{e.id} is {entry_types.naming.with_article(typ)}: --rests-on goes on a "
            "decision "
            "or a task"
        )
    ids: list[str] = named(state, given)
    if e is not None and e.id in ids:
        raise ledger.errors.LedgerError(f"--rests-on {e.id}: no entry rests on itself")
    if e is None:
        f["rests_on"] = ", ".join(ids)
    else:
        f.update(_changed(e, ids, _dropped(state, e, drop or [])))
    now: object = f.get("links", links)
    have: list[str] = now if isinstance(now, list) else []
    if not set(ids).issubset(have):
        f["links"] = core.entry.union(have, ids)


def _dropped(
    state: core.entry.State, e: core.entry.Entry, drop: list[str]
) -> list[str]:
    """The decisions that --rests-on-drop names; refuses one that `e` does not rest
    on."""
    gone: list[str] = arguments.checks.real_links(state, drop, "--rests-on-drop")
    old: list[str] = entry_types.basis.rests_on(e)
    unknown: list[str] = [i for i in gone if i not in old]
    if unknown or (drop and not gone):
        raise ledger.errors.LedgerError(
            f"--rests-on-drop {', '.join(unknown)}: {e.id} does not say that it rests "
            f"on it (rests on: {', '.join(old) or 'none'})"
        )
    return gone


def _changed(
    e: core.entry.Entry, more: list[str], gone: list[str]
) -> core.entry.Fields:
    """The fields that make `e` rest on `more` too and no longer on `gone`, {} when that
    changes nothing."""
    old: list[str] = entry_types.basis.rests_on(e)
    now: list[str] = core.entry.union([i for i in old if i not in gone], more)
    if now == old:
        return {}
    f: core.entry.Fields = {"rests_on": ", ".join(now)}
    was: list[str] = core.entry.ids_of(e.extra.get(ledger.constants.DROPPED))
    out: list[str] = [i for i in core.entry.union(was, gone) if i not in now]
    if out != was:
        f[ledger.constants.DROPPED] = ", ".join(out)
    return f


def check_running(state: core.entry.State, f: core.entry.Fields) -> None:
    """Refuses to add a task as running with the fields `f` when a decision it rests on
    no longer counts, as rk start refuses it (D-760)."""
    fallen: list[str] = [
        i for i in core.entry.ids_of(f.get("rests_on"))
        if not entry_types.basis.counts(state, i)
    ]
    if fallen:
        raise ledger.errors.LedgerError(
            "--status running: the task rests on a decision that no longer counts ("
            f"{'; '.join(entry_types.basis.became(state, i) for i in fallen)}); add it "
            "without --status, then the user says whether it is still right: rk "
            f"check-again ID with {entry_types.basis.WAYS}"
        )


def say_new(state: core.entry.State, e: core.entry.Entry) -> None:
    """Says so when `e`, whose basis was just named, is marked at once."""
    if entry_types.basis.is_live(e) and (words := entry_types.basis.mark(state, e)):
        print(f"  {words}; the user's answer: rk check-again {e.id}")


def check_who(who: str, what: str) -> None:
    """Refuses a teammate `who` that says what only the user says, or the lead when the
    user handed it over (D-755)."""
    if who not in ("lead", "user"):
        raise ledger.errors.LedgerError(
            f"--who {who}: {what} is the user's to say, and the lead's only when the "
            "user handed it over; tell the lead what you found"
        )


# ---- the receipt of rk supersede and rk drop ----------------------------------------
def say_marks(state: core.entry.State, ids: list[str]) -> None:
    """For each decision of `ids` that no longer counts: what is marked for that, and
    what links it and does not say whether it rests on it, which is not (D-754)."""
    marked: list[core.entry.Entry] = []
    for i in ids:
        if entry_types.basis.counts(state, i):
            continue
        # leaves out what is finished or does not name the decision
        near: core.entry.State = sqlite.book.some(
            state,
            f"{sqlite.book.LIVE} AND id IN (SELECT src FROM links WHERE kind IN "
            f"('link', 'rests_on') AND dst = {sqlite.book.text(i)})",
        )
        live: list[core.entry.Entry] = list(
            filter(entry_types.basis.is_live, near.values())
        )
        marked += [
            e for e in live if i in entry_types.basis.gone(state, e) and e not in marked
        ]
        silent: list[str] = [e.id for e in live if _is_silent(e, i)]
        if silent:
            print(
                f"  not marked, as they link {i} and do not say whether they rest on "
                f"it: {', '.join(silent)} (yes: rk set ID --rests-on {i}, and the "
                "entry is marked)"
            )
    for e in marked:
        print(f"  check again: {e.id} {e.status}: {core.entry.cut_note(e.title)}")
    if marked:
        print("  each waits for the user's answer: rk check-again")


def _is_silent(e: core.entry.Entry, i: str) -> bool:
    """Whether `e` links the decision `i`, does not rest on it and was not told that
    it does not (--rests-on-drop). A review checks something, and the new decision
    links the one it replaces."""
    return (
        i in e.links and i not in entry_types.basis.rests_on(e)
        and i not in core.entry.ids_of(e.extra.get(ledger.constants.DROPPED))
        and e.extra.get("supersedes") != i and not entry_types.status.is_review(e)
    )

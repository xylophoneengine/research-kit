"""Numbers and titles of entries: which one is meant, and the next free one."""

from __future__ import annotations

import re
from collections.abc import Iterable

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.core import entry_types

UID_RE: re.Pattern[str] = re.compile(r"^[0-9a-f]{16}\Z")  # the lasting id of an entry


def with_article(typ: str) -> str:
    """A type with its article, for messages."""
    return f"{'an' if typ[0] in 'aeiou' else 'a'} {typ}"


# ---- a new line, and the session that writes it -------------------------------------
def next_id(state: Iterable[str], prefix: str) -> str:
    """The number after the highest one that an id in `state` has with `prefix`."""
    if isinstance(state, entry_types.questions.Answers):
        return f"{prefix}-{state.top_number(prefix) + 1}"
    nums: list[int] = [
        int(m.group(2))
        for eid in state
        if (m := ledger.constants.ID_RE.match(eid)) is not None and m.group(1) == prefix
    ]
    return f"{prefix}-{max(nums, default=0) + 1}"


# ---- finding an entry by what the user calls it -------------------------------------
def _is_called(e: core.entry.Entry, ref: str) -> bool:
    """Whether `ref` names `e` other than by id: its label, or for a stage its exact
    title or its code (the title up to the first '-', `03b` of `03b-paper-x`). A
    planned title (<kind>-<topic>) has no code; an imported one keeps its own."""
    if e.extra.get("legacy_id") == ref:
        return True
    if e.type != "stage":
        return False
    if ref == e.title:
        return True
    return ref == e.title.split("-", 1)[0] and (
        core.entry.is_imported(e) or bool(ledger.constants.STAGE_RE.match(e.title))
    )


def matches(state: core.entry.State, ref: str) -> list[core.entry.Entry]:
    """The entries that `ref` names other than by id (`_is_called`)."""
    if isinstance(state, entry_types.questions.Answers):
        state = state.named_like(ref)
    return [x for x in state.values() if _is_called(x, ref)]


def ambiguous(ref: str, hits: list[core.entry.Entry]) -> ledger.errors.LedgerError:
    """The refusal of a name that several entries have."""
    cands: str = "; ".join(f"{x.id} {x.title}" for x in hits)
    return ledger.errors.LedgerError(
        f"'{ref}' names more than one entry ({cands}); pass the id"
    )


def _not_there(
    state: core.entry.State, ref: str, stage: bool
) -> ledger.errors.LedgerError:
    """The refusal of a name that no entry has. For a number that only one computer had
    given, it says which one the entry has now."""
    if stage:
        return ledger.errors.LedgerError(f"no stage '{ref}'")
    now: str = " or ".join(
        x.id for x in state.values() if ref in core.entry.numbers_before(x)
    )
    return ledger.errors.LedgerError(
        f"no such entry {ref}" + (f": it is {now} now" if now else "")
    )


def _by_uid(state: core.entry.State, ref: str) -> core.entry.Entry | None:
    """The entry with the lasting id `ref`. None also when `state` was folded from the
    lines: its entries do not hold their ids."""
    if not isinstance(state, entry_types.questions.Answers) or not UID_RE.match(ref):
        return None
    return state.get(state.id_of(ref))


def resolve(state: core.entry.State, ref: str, stage: bool = False) -> str:
    """The real id for `ref`: an id (always wins), else the lasting id of an entry, else
    the single entry `ref` names by label, stage title or stage code. `stage`: it must
    be a stage, and only stages count as matches when one does."""
    e: core.entry.Entry | None = state.get(ref) or _by_uid(state, ref)
    if e is None:
        hits: list[core.entry.Entry] = matches(state, ref)
        if stage:
            hits = [x for x in hits if x.type == "stage"] or hits
        if len(hits) > 1:
            raise ambiguous(ref, hits)
        if not hits:
            raise _not_there(state, ref, stage)
        e = hits[0]
    if stage and e.type != "stage":
        name: str = ref if ref == e.id else f"{ref} ({e.id})"
        raise ledger.errors.LedgerError(f"{name} is of type {e.type}, not a stage")
    return e.id


def valid_name(value: str, flag: str) -> str:
    """`value` when it is a name without spaces; else refuses the option `flag`."""
    if not ledger.constants.NAME_RE.match(value):
        raise ledger.errors.LedgerError(
            f"{flag} '{value}': letters, digits, _ . - only"
        )
    return value


def valid_title(value: str) -> str:
    """`value` without space around it; refuses one that is empty, too long or has
    several lines."""
    title: str = value.strip()
    if not title or "\n" in title or "\r" in title:
        raise ledger.errors.LedgerError("the title is one non-empty line")
    if len(title) > ledger.constants.TITLE_MAX:
        raise ledger.errors.LedgerError(
            f"the title has {len(title)} characters (at most "
            f"{ledger.constants.TITLE_MAX}); "
            "put detail in --note"
        )
    return title

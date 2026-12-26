"""The text of a commit message: its title in plain words, and at its end the list of
the entries it belongs to (D-773), each with its lasting id:

    Ledger:
      - T-800 (7dc60da36263b0b7)

rk commit writes it so, and the commit-msg hook (commit_hook.py) for a commit by hand.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core

# nothing here touches a module of the ledger while this one loads: the guard reads
# `named`, and most hook calls need no ledger

TITLE_MAX: int = 72

# The lines that name entries, the same for awk and re (with re.M). No {16}: not every
# awk has it.
ITEM: str = rf"([A-Z][A-Z]?[A-Z]?-[1-9][0-9]*)( *\(({'[0-9a-f]' * 16})\))?"
SINGLE: str = (  # as it is typed for short, and the line until 0.3.9
    rf"^Ledger: *(none|{ITEM}(, *{ITEM})*) *$"
    r"|^Task: *(none|T-[1-9][0-9]*(, *T-[1-9][0-9]*)*) *$"
)
LISTED: str = rf"[ \t]*[-*] +{ITEM}"
# a whole list, not one with any other line in it: `sees` in the hook is the same rule
NAMING: re.Pattern[str] = re.compile(
    rf"{SINGLE}|^Ledger:[ \t]*(\n{LISTED}[ \t]*)+$(?!\n([ \t]+\S|[-*][ \t]))", re.M
)


def named(message: str) -> list[str] | None:
    """What the lines of a message name, each once: "T-5 <lasting id>" for an entry with
    its id, "T-5" for a number without one. [] when they only say none; None without
    such a line."""
    said: list[str] = [m[0] for m in NAMING.finditer(message)]
    ids: dict[str, list[str]] = {}
    for m in re.finditer(ITEM, "\n".join(said)):
        ids.setdefault(m[1], []).extend([f"{m[1]} {m[3]}"] if m[3] else [])
    found: list[str] = [x for i, own in ids.items() for x in own or [i]]
    return list(dict.fromkeys(found)) if said else None


def listed(names: list[str]) -> str:
    """The list for `names`, each as `named` gives it back with its lasting id; the hook
    writes the same."""
    lines: list[str] = [
        f"\n  - {number} ({uid})" for number, uid in sorted(
            (x.split() for x in names),
            key=lambda x: (x[0].partition("-")[0], core.change.num(x[0])),
        )
    ]
    return f"Ledger:{''.join(lines) or ' none'}"


def valid_title(value: str, prefixes: Iterable[str]) -> str:
    """`value` as the first line of a message; refuses one that is empty, too long or
    has several lines, and an entry's number (of the types with `prefixes`) in front."""
    title: str = value.strip()
    if not title or len(title.splitlines()) > 1:
        raise ledger.errors.LedgerError(
            "--title is one line that says in plain words what changed"
        )
    front: re.Match[str] | None = re.match(
        rf"[\W_]*((?:{'|'.join(prefixes)})-[1-9][0-9]*)(?![A-Za-z0-9])", title
    )
    if front:
        raise ledger.errors.LedgerError(
            f"--title begins with {front[1]}: say in plain words what changed, and "
            f"name the entry in front of --title (rk commit {front[1]} --title ...)"
        )
    if len(title) > TITLE_MAX:
        raise ledger.errors.LedgerError(
            f"--title has {len(title)} characters (at most {TITLE_MAX}): shorten it, "
            "the rest goes into the file of --body"
        )
    return title

"""Which decisions are worth a pin, for rk pin --suggest."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path

from research_kit.scripts.ledger import search

# ---- rk pin, rk unpin ---------------------------------------------------------------

# rk pin --suggest: a decision worded as a rule, or one that other entries link
RULE_WORDS: tuple[str, ...] = ("always", "never", "only", "every", "must", "default")
RULE_WEIGHT: int = 3  # one rule word in a title counts like three links
LINKS_CAP: int = 5  # links counted at most: a spec approval every task links is no rule
SUGGEST_MAX: int = 15
SUGGEST_HINT: str = 'rk pin <ID> --note "<why>"'
SUGGEST_NONE: str = (
    "no candidates: no unpinned decision in force is linked by another entry or "
    "worded as a rule"
)


def _pin_score(r: sqlite3.Row) -> tuple[int, str]:
    """How much speaks for a pin, and what: the entries linking it (LINKS_CAP at most)
    + RULE_WEIGHT per rule word in its title. ponytail: a word list and a link count, no
    judgement; the user picks."""
    said: set[str] = {w.strip(".,;:!?()'\"") for w in r["title"].lower().split()}
    words: list[str] = [w for w in RULE_WORDS if w in said]
    cited: list[str] = [f"cited {r['cited']}"] if r["cited"] else []
    score: int = min(int(r["cited"]), LINKS_CAP) + RULE_WEIGHT * len(words)
    return score, ", ".join([*cited, *words])


def suggest(repo: Path) -> int:
    """`rk pin --suggest`: read-only. The unpinned decisions in force that speak
    for a pin, best first, the newest first among equals; SUGGEST_MAX at most. Each
    in the find line shape (the number: its share of the best score), then why."""
    with search.lookup.Opened(repo) as con:
        rows: list[sqlite3.Row] = con.execute(
            "SELECT * FROM entries WHERE inforce = 1 AND pin = 0 "
            "ORDER BY instant(created) DESC, rid DESC"
        ).fetchall()
    scored: list[tuple[int, search.lookup.Line]] = []
    for r in rows:
        score, why = _pin_score(r)
        if score:
            scored.append((score, replace(search.lookup.from_row(r), why=why)))
    scored.sort(key=lambda p: -p[0])  # stable: the newest stays first among equals
    if not scored:
        print(SUGGEST_NONE)
        return 0
    for score, x in scored[:SUGGEST_MAX]:
        print(search.lookup.hit_line(x, score / scored[0][0]))
    print(SUGGEST_HINT)
    return 0

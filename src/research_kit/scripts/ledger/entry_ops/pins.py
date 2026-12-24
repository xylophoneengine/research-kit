"""rk pin and rk unpin: a pinned decision in force leads the brief.

A pin is a plain `set` event with the boolean field `pin`. `rk pin --suggest` only
reads: it lists decisions worth a pin.
"""

from __future__ import annotations

import argparse
import sqlite3
from dataclasses import replace
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, search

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


def _pin_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk pin and rk unpin."""
    for name in ("pin", "unpin"):
        p: argparse.ArgumentParser = search.lookup._add_command(
            commands, common, name, "A pinned decision in force leads every session "
            "brief; written as a set event with the boolean field pin."
        )
        p.add_argument("ids", nargs="*", metavar="ID")
        p.add_argument("--note", default=None, metavar="WHY")
        if name == "pin":
            p.add_argument(
                "--suggest", action="store_true",
                help="list candidates (decisions others link or worded as a "
                "rule); writes nothing",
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


def _suggest(repo: Path) -> int:
    """`rk pin --suggest`: read-only. The unpinned decisions in force that speak
    for a pin, best first, the newest first among equals; SUGGEST_MAX at most. Each
    in the find line shape (the number: its share of the best score), then why."""
    with search.lookup._Opened(repo) as con:
        rows: list[sqlite3.Row] = con.execute(
            "SELECT * FROM entries WHERE inforce = 1 AND pin = 0 "
            "ORDER BY instant(created) DESC, rid DESC"
        ).fetchall()
    scored: list[tuple[int, search.lookup.Line]] = []
    for r in rows:
        score, why = _pin_score(r)
        if score:
            scored.append((score, replace(search.lookup._from_row(r), why=why)))
    scored.sort(key=lambda p: -p[0])  # stable: the newest stays first among equals
    if not scored:
        print(SUGGEST_NONE)
        return 0
    for score, x in scored[:SUGGEST_MAX]:
        print(search.lookup._hit_line(x, score / scored[0][0]))
    print(SUGGEST_HINT)
    return 0


def _named_once(state: core.model.State, refs: list[str]) -> list[str]:
    """The ids that `refs` name, each once; one unknown refuses them all, and the
    message names every unknown one."""
    ids: list[str] = []
    bad: list[str] = []
    for ref in refs:
        try:
            ids.append(core.model.resolve(state, ref))
        except core.model.LedgerError as e:
            bad.append(str(e))
    if bad:
        raise core.model.LedgerError("; ".join(bad) + "; nothing written")
    return list(dict.fromkeys(ids))


def _checked_who(a: argparse.Namespace) -> str:
    """Who pins or unpins; refuses a call without an ID, and a --note without text."""
    if not a.ids:
        raise search.lookup.RecallError(
            f"rk {a.cmd} needs an ID" + (
                "; rk pin --suggest lists candidates" if a.cmd == "pin" else "")
        )
    who: str = core.model._name(a.who, "--who")
    if a.note is not None and not a.note.strip():
        raise search.lookup.RecallError(
            "--note needs text: why it is pinned or unpinned"
        )
    return who


def _cmd_pin(a: argparse.Namespace) -> int:
    """pin / unpin: one `set` event {"pin": true|false} per entry that changes;
    an unknown id refuses the whole call, an entry already in that state writes
    nothing. `pin --suggest` lists candidates instead (`_suggest`)."""
    repo: Path = search.lookup._repo(a)
    if getattr(a, "suggest", False):
        if a.ids:
            raise search.lookup.RecallError(
                "--suggest takes no ID: it lists candidates to pin"
            )
        return _suggest(repo)
    who: str = _checked_who(a)
    want: bool = a.cmd == "pin"
    said: list[str] = []

    def events(state: core.model.State) -> list[dict[str, object]]:
        """The events that pin or unpin what is not yet so; notes a line for each
        entry in `said`."""
        said.clear()
        made: list[dict[str, object]] = []
        for eid in _named_once(state, a.ids):
            e: core.model.Entry = state[eid]
            if bool(e.extra.get("pin")) == want:
                said.append(f"{eid} is {'already' if want else 'not'} pinned")
                continue
            f: dict[str, object] = {"pin": want}
            if a.note is not None:
                f["note"] = ledger.inputs._note_plus(e.note, a.note.strip())
            made.append(core.model.make_event(who, "set", eid, f))
            said.append(f"{'pinned' if want else 'unpinned'} {eid}: {e.title}")
        return made

    core.store.append(repo, events)
    for line in said:
        print(line)
    return 0

"""rk pin and rk unpin: a pinned decision in force leads the brief.

A pin is a plain `set` event with the boolean field `pin`; `--correction` sets a second
one, which puts it on the list of the user's corrections (core/corrections.py).
`rk pin --suggest` only reads: it lists decisions worth a pin.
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


def pin_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk pin and rk unpin."""
    for name in ("pin", "unpin"):
        p: argparse.ArgumentParser = search.lookup.add_command(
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
            p.add_argument(
                "--correction", action="store_true",
                help="put a decision of the user on the list of corrections that every "
                "session starts with: title = the rule, desc = the plain way, because "
                f"= their words, {core.corrections.ENTRY_MAX} characters together; rk "
                "unpin and rk supersede take it off",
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
    who: str = core.model.valid_name(a.who, "--who")
    if a.note is not None and not a.note.strip():
        raise search.lookup.RecallError(
            "--note needs text: why it is pinned or unpinned"
        )
    return who


def _check_corrections(state: core.model.State, ids: list[str]) -> None:
    """Refuses the whole call when one of `ids` is no correction (core/corrections.py
    says what one is), or when the list would get too long with them."""
    new: list[core.model.Entry] = [
        state[i] for i in ids if not core.corrections.listed(state[i])
    ]
    bad: list[str] = [why for e in new if (why := core.corrections.unfit(e))]
    if bad:
        raise core.model.LedgerError("; ".join(bad) + "; nothing written")
    now: list[core.model.Entry] = core.corrections.entries(state)
    size: int = len(core.corrections.text([*now, *new]))
    if new and size > core.corrections.LIST_MAX:
        there: str = "; ".join(f"{e.id} {e.title}" for e in now) or "nothing"
        raise core.model.LedgerError(
            f"the list of corrections would have {size} characters, "
            f"{core.corrections.LIST_MAX} at most: ask the user which one leaves, then "
            f'rk unpin D-<n> --note "<why>". On it: {there}. Nothing written'
        )


def _check_unpin(
    state: core.model.State, ids: list[str], note: str | None
) -> None:
    """Refuses to take a correction of the user off their list without a reason."""
    on: list[str] = [i for i in ids if core.corrections.listed(state[i])]
    if on and note is None:
        raise core.model.LedgerError(
            f"on the list of the user's corrections: {', '.join(on)}. Off it only with "
            'their yes: rk unpin D-<n> --note "<why>". Nothing written'
        )


def _unpinned(e: core.model.Entry) -> list[str]:
    """The receipt for `e`, which was as given before its unpin."""
    said: list[str] = [f"unpinned {e.id}: {e.title}"]
    if core.corrections.listed(e):
        said.append(core.corrections.taken_off(e, f"rk pin {e.id} --correction"))
    return said


def _changes(e: core.model.Entry, want: bool, mark: bool) -> dict[str, object]:
    """The fields that `e` needs to be pinned or not (`want`), and with `mark` to stand
    on the list of corrections; {} when it is so. A mark that outlived its pin (an older
    rk unpins without it) goes at the next plain pin."""
    fields: dict[str, bool] = {"pin": want}
    if mark or not core.corrections.listed(e) or not want:
        fields[core.corrections.FIELD] = mark
    return {k: v for k, v in fields.items() if bool(e.extra.get(k)) != v}


def cmd_pin(a: argparse.Namespace) -> int:
    """pin / unpin: one `set` event {"pin": true|false} per entry that changes, with
    --correction the mark of the list of corrections too; an unknown id refuses the
    whole call, an entry already in that state writes nothing. `pin --suggest` lists
    candidates instead (`_suggest`)."""
    repo: Path = ledger.inputs.repo_of(a)
    if getattr(a, "suggest", False):
        if a.ids:
            raise search.lookup.RecallError(
                "--suggest takes no ID: it lists candidates to pin"
            )
        return _suggest(repo)
    who: str = _checked_who(a)
    want: bool = a.cmd == "pin"
    mark: bool = getattr(a, "correction", False)
    said: list[str] = []

    def events(state: core.model.State) -> list[dict[str, object]]:
        """The events that pin or unpin what is not yet so; notes a line for each
        entry in `said`."""
        said.clear()
        made: list[dict[str, object]] = []
        ids: list[str] = _named_once(state, a.ids)
        if mark:
            _check_corrections(state, ids)
        if not want:
            _check_unpin(state, ids, a.note)
        where: str = " as a correction" if mark else ""
        for eid in ids:
            e: core.model.Entry = state[eid]
            f: dict[str, object] = _changes(e, want, mark)
            if not f:
                said.append(f"{eid} is {'already' if want else 'not'} pinned{where}")
                continue
            if a.note is not None:
                f["note"] = ledger.inputs.note_plus(e.note, a.note.strip())
            made.append(core.model.make_event(who, "set", eid, f))
            said.extend(
                [f"pinned {eid}{where}: {e.title}"] if want else _unpinned(e)
            )
        return made

    core.store.append(repo, events)
    for line in said:
        print(line)
    return 0

"""What follows from a decision, why it was made, and which one it replaces.

A part of the ledger store: __init__.py lists all of them.

The options --then, --then-task, --because and --rejected of rk add, set and supersede
stand here, and the reading of a decision's own words that it replaces another one.
"""

from __future__ import annotations

import argparse
import re
import sys

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core

THEN_TYPES: tuple[str, ...] = ("task", "debt", "deferred", "stage")


# ---- what follows from a decision, and why it was made (D-636) ----------------------


def check_decision(
    a: argparse.Namespace | ledger.request.NewEntry, typ: str, what: str
) -> bool:
    """Whether one of the four decision options is given; refused on another type."""
    given: bool = bool(
        a.then or a.then_task or a.because is not None or a.rejected is not None
    )
    if given and typ != "decision":
        raise core.model.LedgerError(
            f"{what} is {core.model.with_article(typ)}: --then, --then-task, --because "
            "and --rejected go only on a decision"
        )
    return given


def why_fields(
    a: argparse.Namespace | ledger.request.NewEntry, need: str = ""
) -> dict[str, object]:
    """--because and --rejected as fields. `need`: the command (add decision,
    supersede) that is refused without what follows and without --because."""
    f: dict[str, object] = {}
    errs: list[str] = []
    if need and not a.then and not a.then_task:
        errs.append(f"{need} needs --then: {ledger.constants.THEN_FORMS}")
    if need and a.because is None:
        errs.append(
            f"{need} needs --because: what triggered it, in the user's words where "
            "there are any"
        )
    for key in ("because", "rejected"):
        text: str | None = getattr(a, key)
        if text is None:
            continue
        if not text.strip():
            errs.append(f"--{key} needs text")
        f[key] = ledger.inputs.no_placeholder(text.strip(), f"--{key}")
    if errs:
        raise ledger.inputs.refuse(errs)
    return f


def then_fields(
    state: core.model.State,
    who: str,
    a: argparse.Namespace | ledger.request.NewEntry,
    eid: str,
    f: dict[str, object],
) -> list[dict[str, object]]:
    """--then and --then-task of decision `eid`: puts `then` into `f`, its ids into
    the `links` of `f`, where a stage of the `then` it replaces leaves, and returns
    the add lines of the tasks that --then-task makes, for the same write. Nothing
    given: nothing done."""
    if not a.then and not a.then_task:
        return []
    ids, text = _follows(state, a)
    old: core.model.Entry | None = state.get(eid)  # add and supersede: none
    tasks: list[dict[str, object]] = _tasks(
        state, who, a.then_task, eid, str(f.get("stage", old.stage if old else ""))
    )
    ids += [str(t["id"]) for t in tasks]
    f["then"] = text or ", ".join(dict.fromkeys(ids))
    links: object = f.get("links", old.links if old else [])
    have: list[str] = links if isinstance(links, list) else []
    # set: a stage of the old `then` leaves, else the decision could sign it off later
    # (not one that --link gives now); another id may be a link given by hand
    gone: set[str] = {
        i for i in (core.model.then_ids(old) if old else [])
        if i in state and state[i].type == "stage"
    } - set(ledger.inputs.real_links(state, a.link))
    now: list[str] = core.model.union(
        [x for x in have if x not in gone or x in ids], ids
    )
    if ids or now != have:
        f["links"] = now
    return tasks


def _follows(
    state: core.model.State, a: argparse.Namespace | ledger.request.NewEntry
) -> tuple[list[str], str]:
    """What --then names: the ids of entries, or the one text "later: ..." or
    "nothing: ...". Refuses both at once, and an entry that carries out nothing."""
    ids: list[str] = []
    said: list[str] = []
    for value in a.then:
        word, _, text = value.partition(":")
        word = word.strip().lower()
        if word in ("later", "nothing"):
            said.append(f"{word}: {_then_text(word, text)}")
            continue
        try:
            ids += ledger.inputs.real_links(state, [value], "--then")
        except core.model.LedgerError as err:
            raise core.model.LedgerError(
                f"{err}; --then takes {ledger.constants.THEN_FORMS}"
            ) from None
    for i in ids:
        if state[i].type not in THEN_TYPES:
            raise core.model.LedgerError(
                f"--then {i}: {i} is {core.model.with_article(state[i].type)}; a "
                f"decision is carried out by a {', '.join(THEN_TYPES[:-1])} or "
                f"{THEN_TYPES[-1]}"
            )
    if said and (ids or a.then_task or len(said) > 1):
        raise core.model.LedgerError(
            f'--then "{said[0]}" stands alone: no entries, no --then-task and no '
            "second text beside it"
        )
    if not (ids or said or a.then_task):
        raise core.model.LedgerError(f"--then needs {ledger.constants.THEN_FORMS}")
    return ids, "".join(said)


def _then_text(word: str, text: str) -> str:
    """The text behind "later:" or "nothing:" on one line; refuses an empty one."""
    line: str = " ".join(ledger.inputs.no_placeholder(text, "--then").split())
    if not line:
        what: str = "where it goes on" if word == "later" else "why"
        raise core.model.LedgerError(f'--then {word}: say {what}, "{word}:<{what}>"')
    return line


def _tasks(
    state: core.model.State, who: str, titles: list[str], eid: str, home: str
) -> list[dict[str, object]]:
    """The events that add a task for each of `titles`, from decision `eid`: into its
    stage `home`, unless no work can go into that."""
    st: core.model.Entry | None = state.get(home)
    stage: str = (
        st.id if st is not None and st.status in ("open", "planned")
        else ledger.inputs.default_stage(state, "task", False)
    )
    prefix: str = ledger.constants.BUILTIN_TYPES["task"]
    first: int = core.model.num(core.model.next_id(state, prefix))
    events: list[dict[str, object]] = []
    for n, given in enumerate(titles, first):
        title, full = ledger.inputs.cut_title(
            ledger.inputs.no_placeholder(given, "--then-task")
        )
        note: str = f"from {eid}"
        events.append(core.model.make_event(who, "add", f"{prefix}-{n}", {
            "type": "task", "title": title, "status": "open", "owner": "lead",
            "stage": stage,
            "note": ledger.inputs.full_note(full, note) if full else note,
            "links": [eid], "refs": [],
        }))  # fmt: skip
    return events


def say_then(
    state: core.model.State,
    e: core.model.Entry,
    a: argparse.Namespace | ledger.request.NewEntry,
) -> None:
    """Receipt of --then and --then-task: what follows, entries with their status."""
    if not a.then and not a.then_task:
        return
    now: list[str] = [
        f"{i} {core.status.shown_status(state, state[i])}"
        for i in core.model.then_ids(e)
    ]
    print(f"  then: {', '.join(now) or e.extra['then']}")
    if any(len(t.strip()) > ledger.constants.TITLE_MAX for t in a.then_task):
        print(ledger.constants.TITLE_CUT)  # D-549


# ---- a decision that says it replaces another one -----------------------------------


# A decision's own words that it replaces another one (index link kind
# says-replaces, and the add-time note): "supersedes D-3", "replacing D-3 and
# D-4", "replaces the rule of D-3", "instead of the tabs of D-3", "(was D-3)",
# "no longer as D-3 said", "D-3 no longer holds". Up to SAYS_GAP plain words may
# stand between a verb or "instead of" and the id. No claim: "replaced by D-3"
# (this one is the replaced one), "instead of waiting for D-3", and a cause,
# since "no longer" and "was" take no free words ("no longer needed because
# D-3 ...", "the trigger was D-3"). Only explicit wording (D-244, DB-138).
SAYS_GAP: int = 3  # words allowed between "replaces" and the id it names
_SAYS_ID: str = r"D-[1-9][0-9]*"
_SAYS_IDS: str = rf"{_SAYS_ID}(?:\s*(?:,|/|&|\+|\band\b|\bor\b)\s*{_SAYS_ID})*"
_SAYS_SEP: str = r"[^\w.;]+"  # never across a sentence end
_SAYS_WORDS: str = rf"(?:{_SAYS_SEP}[A-Za-z']+){{0,{SAYS_GAP}}}{_SAYS_SEP}"
_SAYS_HOLDS: str = r"(?:holds?|appl(?:y|ies)|valid|in\s+force|stands?)"
SAYS_REPLACES_RE: re.Pattern[str] = re.compile(
    rf"(?i:\b(?:supersed|replac|overrid)\w*"
    rf"|\binstead\s+of(?!{_SAYS_SEP}[A-Za-z']*ing\b))"
    rf"(?!\s+by\b){_SAYS_WORDS}({_SAYS_IDS})\b"
    rf"|(?i:\bno\s+longer\s+as)\s+(?i:in\s+)?({_SAYS_IDS})\b"
    rf"|(?<=\()(?i:was)\s+({_SAYS_IDS})\b"
    rf"|\b({_SAYS_IDS})\b{_SAYS_SEP}(?i:(?:is|are)\s+)?"
    rf"(?i:no\s+longer\s+{_SAYS_HOLDS})\b"
)
SAYS_VERB_RE: re.Pattern[str] = re.compile(r"\b(?:supersed|replac|overrid)\w*", re.I)
# a passive "replaced ... by D-n" names the newer one, no claim (DB-147), also
# over a line end (re.S)
SAYS_PASSIVE_RE: re.Pattern[str] = re.compile(
    r"(?:supersed|replac|overrid)(?:ed|den)\b.*\bby\b", re.I | re.S
)
# "May" is the month, no denial, next to a number ("May 2027", "5 May") or
# after one of these (DB-154)
_MONTH_BEFORE: frozenset[str] = frozenset(
    {"in", "from", "since", "until", "of", "by", "early", "late", "mid"}
)
# a denial, a contrast ("instead of / rather than replacing"), a question or a
# condition before the verb: no claim (D-244, DB-139, DB-141)
DENIALS: frozenset[str] = frozenset({
    "not", "never", "no", "without", "cannot", "neither", "nor", "instead",
    "rather", "if", "whether", "should", "would", "could", "might", "may",
})
# a clause ends at ; or a line end, and at . ! ? before a blank ("v0.3" is
# none), but not at the dot of an abbreviation such as "e.g." (DB-140)
_ABBREVIATIONS: tuple[str, ...] = (
    "e.g", "i.e", "etc", "vs", "cf", "approx", "incl", "resp", "esp", "viz",
)
_CLAUSE_END: str = (
    "".join(rf"(?<!\b{re.escape(a)})" for a in _ABBREVIATIONS)
    + r"[.!?](?=\s|$)|[;\n]"
)
CLAUSE_END_RE: re.Pattern[str] = re.compile(_CLAUSE_END, re.I)
# words in quotes are a mention, not a claim; an apostrophe inside a word, as
# in doesn't or D-1's, opens no quote (DB-143). A quote runs to its closing
# mark on the line, across a clause end too ("'Done. This replaces D-3'"), so
# "Rock 'n roll. This replaces D-3; the bands' view" hides the claim: the
# accepted miss of DB-144 (D-244, the safe direction)
QUOTED_RE: re.Pattern[str] = re.compile(
    r"\"[^\"\n]*\"|`[^`\n]*`|(?<!\w)'[^\n]*?'(?!\w)"
)


def says_denied(text: str, start: int, end: int) -> bool:
    """The replaces-wording found at text[start:end] is denied: "does not
    replace D-1", "does not in any way replace D-1", "never supersedes D-4",
    "no longer replaces D-2", "without replacing D-1", "doesn't override D-5",
    "instead of replacing D-1", "should this replace D-1", "if this replaces
    D-1". One of DENIALS or a word ending in n't stands anywhere in the clause
    before the verb (before the wording, when it holds no such verb), or the
    clause ends with "?". A parenthesis still open at the verb starts its own
    clause: "never push (replaces D-1)" is a claim. Unclear wording counts as
    denied (D-244: showing an older rule once too often beats hiding it), so
    "not only replaces D-1 but also D-2" is denied too. "May" next to a date
    is the month, no denial: before a number ("May 2027"), after a day number
    standing alone ("5 May", not "D-5 May" or "v0.3 May": DB-156) or after
    one of _MONTH_BEFORE ("from May on", "mid-May"); Title Case "Panels May
    Replace D-3" stays denied (DB-146, DB-154). One rule for the add-time note
    and for what the index shows as replaced (says_replaces)."""
    verb: re.Match[str] | None = SAYS_VERB_RE.search(text, start, end)
    head: str = CLAUSE_END_RE.split(text[: verb.start() if verb else start])[-1]
    if head.rfind("(") > head.rfind(")"):
        head = head[head.rfind("(") + 1:]
    toks: list[re.Match[str]] = list(re.finditer(r"[A-Za-z0-9']+", head))
    words: list[str] = [t.group() for t in toks]

    def month(i: int) -> bool:
        """words[i] is "May" next to a date."""
        return words[i] == "May" and (
            (i + 1 < len(words) and words[i + 1][0].isdigit())
            or (i > 0 and words[i - 1].lower() in _MONTH_BEFORE)
            or re.search(r"(?<![\w.-])\d{1,2}\s+$", head[: toks[i].start()])
            is not None
        )

    tail: re.Match[str] | None = CLAUSE_END_RE.search(text, end)
    return (tail is not None and tail.group() == "?") or any(
        (w.lower() in DENIALS and not month(i)) or w.lower().endswith("n't")
        for i, w in enumerate(words)
    )


def says_replaces(text: str) -> list[str]:
    """The decision ids `text` says it replaces, in order (SAYS_REPLACES_RE),
    minus denied, asked or conditional wording (says_denied), a passive
    "replaced ... by D-n" and wording in quotes. The one reading of the
    add-time note and of the index (DB-142)."""
    plain: str = QUOTED_RE.sub(lambda m: " " * len(m.group()), text)
    return [
        x
        for m in SAYS_REPLACES_RE.finditer(plain)
        if not says_denied(plain, m.start(), m.end())
        and not SAYS_PASSIVE_RE.match(plain, m.start(), m.end())
        for x in re.findall(_SAYS_ID, " ".join(g for g in m.groups() if g))
    ]


def note_replaces(state: core.model.State, e: core.model.Entry) -> None:
    """T-222 stretch (CORE-L 2, QW-1): decision `e` whose title, note or desc
    says it supersedes, replaces or overrides a decision still in force gets one
    stderr `note:` line naming rk supersede. Information only, never refused."""
    if e.type != "decision":
        return
    named: list[str] = sorted(
        {x for text in (e.title, e.note, e.desc) for x in says_replaces(text)},
        key=core.model.num,
    )
    live: list[str] = [
        i for i in named
        if i != e.id and (x := state.get(i)) is not None
        and x.type == "decision" and x.status == "done"
    ]
    if live:
        print(
            f"note: {e.id} says it replaces {', '.join(live)}, still in force: rk "
            'supersede D-<n> "<title>" --owner NAME --desc TEXT --then WHAT '
            "--because TEXT replaces one and marks it superseded",
            file=sys.stderr,
        )

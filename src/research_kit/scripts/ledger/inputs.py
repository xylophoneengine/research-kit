"""Checks of what a command was given.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from research_kit.scripts import ledger

_T = TypeVar("_T")
LABEL_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_./-]{1,40}\Z")
PLACEHOLDER_RE: re.Pattern[str] = re.compile(r"<[^<>]*>")  # a whole --desc "<...>"


def _say(lines: list[str]) -> None:
    """Receipt lines on stdout, `note: ` lines on stderr."""
    for x in lines:
        print(x, file=sys.stderr if x.startswith("note: ") else sys.stdout)


def _default_stage(
    state: dict[str, ledger.model.Entry], typ: str, imported: bool
) -> str:
    """The stage the calling session claims; else the single open stage, if
    exactly one; else '' (R1)."""
    if imported or typ == "stage":
        return ""
    mine: ledger.model.Entry | None = ledger.model._claimed(
        state, ledger.model.session_id()
    )
    if mine is not None:
        return mine.id
    open_: list[str] = [
        e.id for e in state.values() if e.type == "stage" and e.status == "open"
    ]
    return open_[0] if len(open_) == 1 else ""


def _cut_title(value: str) -> tuple[str, str]:
    """D-549 (add, supersede, set --title): (title, full). A one-line title over
    TITLE_MAX is cut at the last word that fits and `full` is the whole text, which
    the caller puts at the top of the note; otherwise `full` is "" and the title is
    checked as `_title` does. One word longer than TITLE_MAX is cut inside it."""
    text: str = value.strip()
    if len(text) <= ledger.model.TITLE_MAX or "\n" in text or "\r" in text:
        return ledger.model._title(value), ""
    cut: str = text[:ledger.model.TITLE_MAX]
    # the cut fell inside a word: drop that word
    if not text[ledger.model.TITLE_MAX].isspace():
        m: re.Match[str] | None = re.search(r"\s\S*$", cut)
        if m and m.start() > 0:
            cut = cut[:m.start()]
    cut = cut.rstrip().rstrip(",;:").rstrip() or text[:ledger.model.TITLE_MAX]
    return ledger.model._title(cut), text


# only the kit's own prefixes: "UTF-8: x" is no id, and the ids of a type that a
# project adds are left whole
_LEAD_PREFIX: str = "(?:" + "|".join(ledger.model.BUILTIN_TYPES.values()) + ")"
_LEAD_ID: str = _LEAD_PREFIX + r"-[0-9]+(?![0-9A-Za-z_-])"
_LEAD_RE: re.Pattern[str] = re.compile(
    rf"^{_LEAD_ID}(?:\s*\.\.\s*(?:{_LEAD_PREFIX}-)?[0-9]+(?![0-9A-Za-z_-])"
    rf"|(?:\s*[,/+]\s*|\s+and\s+|\s+){_LEAD_ID})*"
)


def title_lead(title: str) -> str:
    """T-563: the id at the start of a title that the viewer moves out of the front,
    "" for a title it shows as written. The rule of `ownTitle`
    (ui/src/lib/ledger.ts): ids first, then a colon and a blank among the first 40
    characters, and something behind; words between ids and colon that begin with a
    bracket, hold no letter or hold an id leave the title whole."""
    lead: re.Match[str] | None = _LEAD_RE.match(title)
    colon: re.Match[str] | None = re.search(r":\s", title)
    if not lead or not colon or colon.start() >= 40:
        return ""
    if not re.match(r"[:\s]", title[lead.end():]):
        return ""
    if not re.search(r"[^\W_]", title[colon.end():]):
        return ""
    words: str = title[lead.end():colon.start()].strip()
    if words and (
        words[0] in "([{"
        or not re.search(r"[^\W\d_]", words)
        or re.search(r"\b" + _LEAD_ID, words)
    ):
        return ""
    return title[:title.index("-") + 1] + re.findall(r"[0-9]+", lead[0])[0]


def _drop_head(note: str, title: str) -> str:
    """`note` without the full text a cut `title` left as its first line (D-549:
    a line over TITLE_MAX whose cut is the title), else `note` as is; a long line
    no cut wrote stays (crit1 R2-1)."""
    first, _, rest = note.partition("\n")
    cut: bool = (
        bool(title)
        and len(first) > ledger.model.TITLE_MAX
        and _cut_title(first)[0] == title
    )
    return rest if cut else note


def _full_note(full: str, note: str) -> str:
    """D-549: the uncut title on the first line of the note, the note below it."""
    return f"{full}\n{note}" if note.strip() else full


def _milestone(value: str | None) -> str | None:
    """--milestone NAME (design v2 3.1): a release or submission name, one
    non-empty line, stripped; None when not given."""
    if value is None:
        return None
    name: str = value.strip()
    if not name or "\n" in name or "\r" in name:
        raise ledger.model.LedgerError("--milestone: one non-empty line, e.g. 0.3.0")
    return name


def _label(value: str, flag: str) -> str:
    if not LABEL_RE.match(value):
        raise ledger.model.LedgerError(
            f"{flag} '{value}': letters, digits, _ . - / only, at most 40 characters"
        )
    if ledger.numbers.ANY_ID_RE.search(
        value
    ):  # an id inside it would count on a TASK: line
        raise ledger.model.LedgerError(
            f"{flag} '{value}' has the form of an entry id or contains one; use "
            "the form <stage code>/<work item>, e.g. 03b/W4"
        )
    if flag == "--label" and "/" not in value:  # imported legacy ids: free form
        raise ledger.model.LedgerError(
            f"--label '{value}': want the form <stage code>/<work item>, e.g. "
            "03b/W4 (a / is required)"
        )
    return value


def _check_label(state: dict[str, ledger.model.Entry], label: str, eid: str) -> None:
    """Refuse a label that already names another entry (label, stage title/code)."""
    others: list[ledger.model.Entry] = [
        x for x in ledger.model._matches(state, label) if x.id != eid
    ]
    if others:
        o: ledger.model.Entry = others[0]
        hint: str = (
            f"; {o.id} is {o.status}: free the label first with "
            f"`rk set {o.id} --label <other>`"
            if o.status in ("dropped", "superseded")
            else ""
        )
        raise ledger.model.LedgerError(
            f"--label '{label}' already names {o.id} ({o.title}); "
            f"labels are unique{hint}"
        )


def _check_names(
    state: dict[str, ledger.model.Entry],
    typ: str,
    title: str,
    a: argparse.Namespace | ledger.add.NewEntry,
) -> None:
    """The other direction of label uniqueness. A new stage's title and code must
    not name an entry already; an imported one only not a --label label (legacy
    stage numbers may overlap new ones). An imported legacy id must not name an
    entry that is not imported (legacy duplicates are tolerated)."""
    checks: list[tuple[str, str, bool]] = []  # (what, name, labels only)
    if typ == "stage":
        what: str = f"stage '{title}'"
        coded: bool = a.imported or bool(
            ledger.model.STAGE_RE.match(title)
        )  # as `_matches`
        names: list[str] = [title, title.split("-", 1)[0]] if coded else [title]
        checks += [(what, n, a.imported) for n in names]
    if a.imported and a.legacy_id is not None:
        checks.append((f"legacy id '{a.legacy_id}'", a.legacy_id, False))
    for what, n, labels_only in checks:
        hits: list[ledger.model.Entry] = [
            x
            for x in ledger.model._matches(state, n)
            if not (a.imported and ledger.model._imported(x))
            and not (labels_only and x.extra.get("legacy_id") != n)
        ]
        if hits:
            raise ledger.model.LedgerError(
                f"{what}: '{n}' already names {hits[0].id} ({hits[0].title}); "
                "stage codes, stage titles and labels are unique"
            )


def _links(
    state: dict[str, ledger.model.Entry], links: list[str], flag: str = "--link"
) -> list[str]:
    """`links` as real ids, each resolved like any id argument; no duplicates."""
    out: list[str] = []
    # T-422: one value may list several ids (--link A,B,C); no id holds a comma
    for link in [x.strip() for v in links for x in v.split(",") if x.strip()]:
        try:
            out.append(ledger.model.resolve(state, link))
        except ledger.model.LedgerError as e:
            raise ledger.model.LedgerError(f"{flag} {link}: {e}") from None
    return list(dict.fromkeys(out))


def _one_line(text: str, flag: str) -> str:
    """`text` as one line; refused when it is empty or a copied placeholder."""
    line: str = " ".join(no_placeholder(text, flag).split())
    if not line:
        raise ledger.model.LedgerError(f"{flag} needs text")
    return line


def _note_plus(old: str, text: str) -> str:
    """`text` on a new line after the old note; notes are never cut."""
    return f"{old}\n{text}" if old else text


def _repo(a: argparse.Namespace) -> Path:
    return (
        ledger.model.find_repo(a.repo, explicit=True)
        if a.repo
        else ledger.model.find_repo(Path.cwd())
    )


def _check_stages_allowed(repo: Path) -> None:
    """D-606: light mode has no stages; a mode rk does not know refuses nothing."""
    if ledger.rules.core_values(repo)["mode"] == "light":
        raise ledger.model.LedgerError(
            "this repo is in light mode, which has no stages; rk upgrade switches it "
            "to full mode (ask the user first)"
        )


def _entry(state: dict[str, ledger.model.Entry], ref: str) -> ledger.model.Entry:
    return state[ledger.model.resolve(state, ref)]


NOTE_FOR: dict[str, str] = {  # T-422: the needs-note error says what it is for
    "staged": "where the work sits (branch, commits, report)",
    "land": "where the work landed (the merge or fast-forward)",
    "stage-unclaim": "why the stage is freed",
}


def _need_note(a: argparse.Namespace) -> str:
    note: str = (a.note or "").strip()
    if not note:
        what: str = NOTE_FOR.get(a.cmd, "why it has this status now")
        raise ledger.model.LedgerError(
            f"{a.cmd} needs --note TEXT: {what}; it is added as a new line of the "
            "note and stored as the entry's reason"
        )
    return note


def _desc_of(a: argparse.Namespace | ledger.add.NewEntry) -> str:
    """The stripped --desc of a command ('' when not given); a placeholder is
    refused (`no_placeholder`), except on an import."""
    desc: str = (getattr(a, "desc", None) or "").strip()
    return desc if getattr(a, "imported", False) else no_placeholder(desc)


def no_placeholder(text: str, flag: str = "--desc") -> str:
    """`text`, unless all of it is an example's `<...>` placeholder (blind9 2):
    an agent that copied `--desc "<for a human>"` as is."""
    if PLACEHOLDER_RE.fullmatch(text.strip()):
        want: str = (
            "full sentences for a human reader" if flag == "--desc" else "your own text"
        )
        raise ledger.model.LedgerError(
            f"{flag} {text.strip()!r} is a placeholder from an example: replace "
            f"it with {want}"
        )
    return text


def _need_desc(cmd: str, e: ledger.model.Entry, desc: str) -> None:
    """DB-89: an ending command needs a desc, given now or earlier on `e`."""
    if not desc and not e.desc:
        if cmd in ("drop", "shelve"):
            raise ledger.model.LedgerError(
                f"{cmd} {e.id} needs --desc: one or two sentences for a human "
                f"reader, why it is {'dropped' if cmd == 'drop' else 'shelved'}; "
                "--note stays the agent trace"
            )
        raise ledger.model.LedgerError(
            f"{cmd} {e.id} needs --desc: full sentences for a human reader (what "
            "was done, why, which files in words); --note stays the agent trace"
        )


def _refuse(msgs: list[str]) -> ledger.model.LedgerError:
    """One error for several refusals: main prints each as its own `error:` line."""
    return ledger.model.LedgerError("\nerror: ".join(dict.fromkeys(msgs)))


def _all_or_none(
    items: list[str], one: Callable[[str], _T], prior: list[str] | None = None
) -> list[_T]:
    """DB-92: `one` of every item, all checked before anything is written; each
    refusal is one error line, led by its item when there are several and the
    text does not name it (as a whole id: T-1 is not named by T-10), and any
    refuses the whole call. `prior`: refusals found earlier (DB-104), listed
    first."""
    out: list[_T] = []
    errs: list[str] = list(prior or [])
    many: bool = len(items) > 1 or bool(errs)
    for x in items:
        try:
            out.append(one(x))
        except ledger.model.LedgerError as err:
            msg: str = str(err)
            if msg in errs:  # a call-level refusal already listed (DB-104)
                continue
            named: bool = bool(
                re.search(rf"(?<![\w.-]){re.escape(x)}(?![\w-]|\.\w)", msg)
            )
            errs.append(msg if not many or named else f"{x}: {msg}")
    if errs:
        raise _refuse(errs)
    return out


def _ids(
    state: dict[str, ledger.model.Entry], refs: list[str]
) -> tuple[list[str], list[str]]:
    """The ids `refs` name, duplicates collapsed (an id and its label too), and
    one refusal line per ref that names none (DB-104: the caller checks the
    known ids too, then raises both sets together)."""
    uniq: list[str] = list(dict.fromkeys(refs))
    found: list[str] = []
    bad: list[str] = []
    for r in uniq:
        try:
            found.append(ledger.model.resolve(state, r))
        except ledger.model.LedgerError as err:
            bad.append(str(err) if len(uniq) == 1 or r in str(err) else f"{r}: {err}")
    return list(dict.fromkeys(found)), bad


ONCE: str = "give one ID, and run the command once per ID"  # DB-285: the way out
ONE_ID: dict[str, str] = {
    "--desc": f"--desc describes one entry: {ONCE}",
    "--commit": f"--commit names the work of one entry: {ONCE}",
}


def _one_id(count: int, given: list[str]) -> None:
    """DB-92 Q2: with several ids (`count`: the refs named, known or not), an
    option that sets one entry's own value is refused, one error line per
    option."""
    if count > 1 and given:
        raise _refuse(
            [ONE_ID.get(g, f"{g} sets one entry: {ONCE}") for g in given]
        )


def _refusal(check: Callable[[], object]) -> list[str]:
    """The refusal `check` raises, as lines for `_all_or_none` (DB-104: a
    call-level refusal is listed with the unknown ids and the per-entry ones,
    not raised ahead of them); no lines when it passes."""
    try:
        check()
    except ledger.model.LedgerError as err:
        return [str(err)]
    return []


def _nonneg(value: int, flag: str) -> int:
    if value < 0:
        raise ledger.model.LedgerError(f"{flag} must not be negative")
    return value

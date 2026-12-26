"""Is what was typed allowed?.

A part of the ledger store: __init__.py lists all of them.

A check gives back the value as it is stored, or raises a LedgerError whose text says
what to give instead.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, project
from research_kit.scripts.ledger.core import entry_types

_T = TypeVar("_T")
LABEL_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_./-]{1,40}\Z")
PLACEHOLDER_RE: re.Pattern[str] = re.compile(r"<[^<>]*>")  # a whole --desc "<...>"
NOTE_FOR: dict[str, str] = {  # T-422: the needs-note error says what it is for
    "staged": "where the work sits (branch, commits, report)",
    "land": "where the work landed (the merge or fast-forward)",
    "stage-unclaim": "why the stage is freed",
}


# ---- the repo, and entries by name --------------------------------------------------


def repo_of(a: argparse.Namespace) -> Path:
    """The repo a command works on (`project.place.repo_for`)."""
    return project.place.repo_for(a.repo)


def check_stages_allowed(repo: Path) -> None:
    """D-606: light mode has no stages; a mode rk does not know refuses nothing."""
    if project.config.core_values(repo)["mode"] == "light":
        raise ledger.errors.LedgerError(
            "this repo is in light mode, which has no stages; rk upgrade switches it "
            "to full mode (ask the user first)"
        )


def entry_of(state: core.entry.State, ref: str) -> core.entry.Entry:
    """The entry that `ref` names: an id, a label, the title or code of a stage."""
    return state[entry_types.naming.resolve(state, ref)]


def real_links(
    state: core.entry.State, links: list[str], flag: str = "--link"
) -> list[str]:
    """`links` as real ids, each resolved like any id argument; no duplicates."""
    out: list[str] = []
    # T-422: one value may list several ids (--link A,B,C); no id holds a comma
    for link in [x.strip() for v in links for x in v.split(",") if x.strip()]:
        try:
            out.append(entry_types.naming.resolve(state, link))
        except ledger.errors.LedgerError as e:
            raise ledger.errors.LedgerError(f"{flag} {link}: {e}") from None
    return list(dict.fromkeys(out))


def default_stage(state: core.entry.State, typ: str, imported: bool) -> str:
    """The stage the calling session claims; else the single open stage, if
    exactly one; else '' (R1)."""
    if imported or typ == "stage":
        return ""
    mine: core.entry.Entry | None = entry_types.stage.claimed_stage(
        state, project.session.session_id()
    )
    if mine is not None:
        return mine.id
    open_: list[core.entry.Entry] = entry_types.stage.stages(state, "open")
    return open_[0].id if len(open_) == 1 else ""


# ---- several entries in one call: all of them or none (DB-92, DB-104) ---------------


def real_ids(state: core.entry.State, refs: list[str]) -> tuple[list[str], list[str]]:
    """The ids `refs` name, duplicates collapsed (an id and its label too), and
    one refusal line per ref that names none (DB-104: the caller checks the
    known ids too, then raises both sets together)."""
    uniq: list[str] = list(dict.fromkeys(refs))
    found: list[str] = []
    bad: list[str] = []
    for r in uniq:
        try:
            found.append(entry_types.naming.resolve(state, r))
        except ledger.errors.LedgerError as err:
            bad.append(str(err) if len(uniq) == 1 or r in str(err) else f"{r}: {err}")
    return list(dict.fromkeys(found)), bad


def one_id(given: list[str]) -> list[str]:
    """One refusal line for each option in `given`: it sets the own value of one entry,
    and the call names several (DB-92 Q2)."""
    return [
        ledger.constants.ONE_ID.get(g, f"{g} sets one entry: {ledger.constants.ONCE}")
        for g in given
    ]


def refusal(check: Callable[[], object]) -> list[str]:
    """The refusal `check` raises, as lines for `all_or_none` (DB-104: a
    call-level refusal is listed with the unknown ids and the per-entry ones,
    not raised ahead of them); no lines when it passes."""
    try:
        check()
    except ledger.errors.LedgerError as err:
        return [str(err)]
    return []


def all_or_none(
    items: list[str], one: Callable[[str], _T], prior: list[str] | None = None
) -> list[_T]:
    """DB-92: `one` of every item, all checked before anything is written; each
    refusal is one error line, led by its item when there are several and the
    text does not name it, and any refuses the whole call. `prior`: refusals found
    earlier (DB-104), listed first."""
    out: list[_T] = []
    errs: list[str] = list(prior or [])
    many: bool = len(items) > 1 or bool(errs)
    for x in items:
        try:
            out.append(one(x))
        except ledger.errors.LedgerError as err:
            msg: str = str(err)
            if msg not in errs:  # else a call-level refusal already listed (DB-104)
                errs.append(msg if not many or _names(msg, x) else f"{x}: {msg}")
    if errs:
        raise refuse(errs)
    return out


def _names(text: str, eid: str) -> bool:
    """Whether `text` names `eid` as a whole id: T-1 is not named by T-10."""
    whole: str = rf"(?<![\w.-]){re.escape(eid)}(?![\w-]|\.\w)"
    return re.search(whole, text) is not None


def refuse(msgs: list[str]) -> ledger.errors.LedgerError:
    """One error for several refusals: main prints each as its own `error:` line."""
    return ledger.errors.LedgerError("\nerror: ".join(dict.fromkeys(msgs)))


# ---- texts and numbers --------------------------------------------------------------


def no_placeholder(text: str, flag: str = "--desc") -> str:
    """`text`, unless all of it is an example's `<...>` placeholder (blind9 2):
    an agent that copied `--desc "<for a human>"` as is."""
    if PLACEHOLDER_RE.fullmatch(text.strip()):
        want: str = (
            "full sentences for a human reader" if flag == "--desc" else "your own text"
        )
        raise ledger.errors.LedgerError(
            f"{flag} {text.strip()!r} is a placeholder from an example: replace "
            f"it with {want}"
        )
    return text


def one_line(text: str, flag: str) -> str:
    """`text` as one line; refused when it is empty or a copied placeholder."""
    line: str = " ".join(no_placeholder(text, flag).split())
    if not line:
        raise ledger.errors.LedgerError(f"{flag} needs text")
    return line


def desc_of(a: argparse.Namespace | arguments.request.NewEntry) -> str:
    """The stripped --desc of a command ('' when not given); a placeholder is
    refused (`no_placeholder`), except on an import."""
    desc: str = (getattr(a, "desc", None) or "").strip()
    return desc if getattr(a, "imported", False) else no_placeholder(desc)


def checked_of(a: argparse.Namespace | arguments.request.NewEntry) -> str:
    """--checked (add, close, staged, land), "" when it is not given."""
    return no_placeholder((getattr(a, "checked", None) or "").strip(), "--checked")


def need_desc(cmd: str, e: core.entry.Entry, desc: str) -> None:
    """DB-89: an ending command needs a desc, given now or earlier on `e`."""
    if desc or e.desc:
        return
    what: str = (
        "full sentences for a human reader (what was done, why, which files in words)"
    )
    if cmd in ("drop", "shelve"):
        what = (
            "one or two sentences for a human reader, why it is "
            f"{'dropped' if cmd == 'drop' else 'shelved'}"
        )
    raise ledger.errors.LedgerError(
        f"{cmd} {e.id} needs --desc: {what}; --note stays the agent trace"
    )


def need_note(a: argparse.Namespace) -> str:
    """The stripped --note; refused when it is empty, with what the command wants to
    know."""
    note: str = (a.note or "").strip()
    if not note:
        what: str = NOTE_FOR.get(a.cmd, "why it has this status now")
        raise ledger.errors.LedgerError(
            f"{a.cmd} needs --note TEXT: {what}; it is added as a new line of the "
            "note and stored as the entry's reason"
        )
    return note


def note_plus(old: str, text: str) -> str:
    """`text` on a new line after the old note; notes are never cut."""
    return f"{old}\n{text}" if old else text


def milestone(value: str | None) -> str | None:
    """--milestone NAME (design v2 3.1): a release or submission name, one
    non-empty line, stripped; None when not given."""
    if value is None:
        return None
    name: str = value.strip()
    if not name or "\n" in name or "\r" in name:
        raise ledger.errors.LedgerError("--milestone: one non-empty line, e.g. 0.3.0")
    return name


def nonneg(value: int, flag: str) -> int:
    """`value`, refused below 0."""
    if value < 0:
        raise ledger.errors.LedgerError(f"{flag} must not be negative")
    return value


def say(lines: list[str]) -> None:
    """Receipt lines on stdout, `note: ` lines on stderr."""
    for x in lines:
        print(x, file=sys.stderr if x.startswith("note: ") else sys.stdout)


# ---- titles -------------------------------------------------------------------------


def cut_title(value: str) -> tuple[str, str]:
    """D-549 (add, supersede, set --title): (title, full). A one-line title over
    TITLE_MAX is cut at the last word that fits and `full` is the whole text, which
    the caller puts at the top of the note; otherwise `full` is "" and the title is
    checked as `valid_title` does. One word longer than TITLE_MAX is cut inside it."""
    text: str = value.strip()
    if len(text) <= ledger.constants.TITLE_MAX or "\n" in text or "\r" in text:
        return entry_types.naming.valid_title(value), ""
    cut: str = text[:ledger.constants.TITLE_MAX]
    # the cut fell inside a word: drop that word
    if not text[ledger.constants.TITLE_MAX].isspace():
        m: re.Match[str] | None = re.search(r"\s\S*$", cut)
        if m and m.start() > 0:
            cut = cut[:m.start()]
    cut = cut.rstrip().rstrip(",;:").rstrip() or text[:ledger.constants.TITLE_MAX]
    return entry_types.naming.valid_title(cut), text


def full_note(full: str, note: str) -> str:
    """D-549: the uncut title on the first line of the note, the note below it."""
    return f"{full}\n{note}" if note.strip() else full


def drop_head(note: str, title: str) -> str:
    """`note` without the full text a cut `title` left as its first line (D-549:
    a line over TITLE_MAX whose cut is the title), else `note` as is; a long line
    no cut wrote stays (crit1 R2-1)."""
    first, _, rest = note.partition("\n")
    cut: bool = (
        bool(title)
        and len(first) > ledger.constants.TITLE_MAX
        and cut_title(first)[0] == title
    )
    return rest if cut else note


# ---- labels, and the names no two entries share -------------------------------------


def valid_label(value: str, flag: str) -> str:
    """`value` as a label; refuses other characters, an entry id and, for --label, a
    form without "/". A legacy id of an import is free in its form."""
    if not LABEL_RE.match(value):
        raise ledger.errors.LedgerError(
            f"{flag} '{value}': letters, digits, _ . - / only, at most 40 characters"
        )
    # an id inside it would count on a TASK: line
    if ledger.constants.ANY_ID_RE.search(value):
        raise ledger.errors.LedgerError(
            f"{flag} '{value}' has the form of an entry id or contains one; use "
            "the form <stage code>/<work item>, e.g. 03b/W4"
        )
    if flag == "--label" and "/" not in value:
        raise ledger.errors.LedgerError(
            f"--label '{value}': want the form <stage code>/<work item>, e.g. "
            "03b/W4 (a / is required)"
        )
    return value


def check_label(state: core.entry.State, label: str, eid: str) -> None:
    """Refuse a label that already names another entry (label, stage title/code)."""
    others: list[core.entry.Entry] = [
        x for x in entry_types.naming.matches(state, label) if x.id != eid
    ]
    if not others:
        return
    o: core.entry.Entry = others[0]
    hint: str = (
        f"; {o.id} is {o.status}: free the label first with "
        f"`rk set {o.id} --label <other>`"
        if o.status in ("dropped", "superseded")
        else ""
    )
    raise ledger.errors.LedgerError(
        f"--label '{label}' already names {o.id} ({o.title}); "
        f"labels are unique{hint}"
    )


def check_names(
    state: core.entry.State,
    typ: str,
    title: str,
    a: argparse.Namespace | arguments.request.NewEntry,
) -> None:
    """The other direction of label uniqueness. A new stage's title and code must
    not name an entry already; an imported one only not a --label label (legacy
    stage numbers may overlap new ones). An imported legacy id must not name an
    entry that is not imported (legacy duplicates are tolerated)."""
    checks: list[tuple[str, str, bool]] = []  # (what, name, labels only)
    if typ == "stage":
        # as `matches`: only such a title has a code
        coded: bool = a.imported or bool(ledger.constants.STAGE_RE.match(title))
        names: list[str] = [title, title.split("-", 1)[0]] if coded else [title]
        checks += [(f"stage '{title}'", n, a.imported) for n in names]
    if a.imported and a.legacy_id is not None:
        checks.append((f"legacy id '{a.legacy_id}'", a.legacy_id, False))
    for what, n, labels_only in checks:
        hits: list[core.entry.Entry] = [
            x
            for x in entry_types.naming.matches(state, n)
            if not (a.imported and core.entry.is_imported(x))
            and not (labels_only and x.extra.get("legacy_id") != n)
        ]
        if hits:
            raise ledger.errors.LedgerError(
                f"{what}: '{n}' already names {hits[0].id} ({hits[0].title}); "
                "stage codes, stage titles and labels are unique"
            )

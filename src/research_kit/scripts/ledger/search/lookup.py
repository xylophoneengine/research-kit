"""What the ledger says to the agent: the commands of the lookup, and what their
files share: one result as a line, decisions that others replace, the stages and files
that a command or a hook names.

find.py has rk find and rk inforce, focus.py the session's brief and focus,
hook_texts.py the functions the hooks call, upkeep.py rk index, entry_ops/pins.py rk pin
and rk unpin.
Reads go through the derived index (search/index.py); only `pin` / `unpin` write the
ledger, as a plain `set` event with the boolean field `pin` (no new event type, so an
older kit still reads the file). Run through rk.py:

  rk find TEXT... [--type T] [--in-force] [--stage S] [--limit N] [--json] [--explain]
  rk inforce [TEXT...] [--file PATH] [--stage S] [--pinned] [--limit N] [--json]
  rk brief [--sid SID] [--budget N]      rk focus [--sid SID] [--compact]
  rk pin ID... [--note WHY]              rk unpin ID... [--note WHY]
  rk index [status | rebuild | drop | path] [--embed]
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from research_kit.scripts.ledger import core, entry_ops, search, story

COMMANDS: tuple[str, ...] = (
    "find", "inforce", "brief", "focus", "index", "pin", "unpin"
)
REASON_CLIP: int = 200  # why search by meaning failed
ALL: int = 1_000_000  # "no limit" for search.query.search
NEWER_NOTE: str = " (says it replaces {olds}; not formally superseded)"
REPLACES_NOTE: str = " (replaces {olds})"  # with `rk supersede`: olds named by id
OLDER_HINT: str = " ({new} says it replaces this)"  # on a pinned decision only
VERBS: dict[str, str] = {
    "done": "close", "running": "start", "staged": "staged", "dropped": "drop",
    "shelved": "shelve", "open": "reopen", "superseded": "supersede",
    "planned": "plan",
}


class RecallError(Exception):
    """User-facing error of a recall command; str(e) is the whole message."""


# ---- small helpers ------------------------------------------------------------------


class _Opened:
    """The index of a repo for a `with` block, closed after it. (contextlib.closing
    would load a module that a hook does without.)"""

    def __init__(self, repo: Path, sync: bool = True) -> None:
        """Opens it; `sync` as for search.index.open_index."""
        self.con: sqlite3.Connection = search.index.open_index(repo, sync=sync)

    def __enter__(self) -> sqlite3.Connection:
        """The connection."""
        return self.con

    def __exit__(self, *_: object) -> None:
        """Closes it, whatever happened."""
        self.con.close()


def _repo(a: argparse.Namespace) -> Path:
    """The project that --repo names, else the one around the current folder."""
    if a.repo:
        return core.model.find_repo(a.repo, explicit=True)
    return core.model.find_repo(Path.cwd())


def _sid(a: argparse.Namespace) -> str:
    """The session that --sid names, else the calling one; '' when there is none."""
    given: str | None = getattr(a, "sid", None)
    return given.strip() if given is not None else core.model.session_id()


def clip(text: str, width: int) -> str:
    """`text` on one line, at most `width` characters; a cut falls on a word end
    and shows as `...`. ponytail: one word longer than `width` is cut inside."""
    text = " ".join(text.split())
    if len(text) <= width:
        return text
    keep: int = max(width - 3, 1)
    cut: str = text[:keep]
    if text[keep] != " " and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:.(-") + "..."


def _reason(e: Exception) -> str:
    """An error as one line, for a part that must not cost the whole answer."""
    return clip(str(e) or type(e).__name__, REASON_CLIP)


def _age(ts: str, now: datetime) -> str:
    """'45m', '5h' or '3d' since `ts`; '?' when it is no timestamp."""
    try:
        then: datetime = datetime.fromisoformat(ts).astimezone()
    except ValueError:
        return "?"
    mins: int = max(int((now - then).total_seconds() // 60), 0)
    if mins < 60:
        return f"{mins}m"
    return f"{mins // 60}h" if mins < 24 * 60 else f"{mins // (24 * 60)}d"


def _when(ts: str, now: datetime) -> str:
    """HH:MM for today's events, MM-DD HH:MM for older ones."""
    if ts[:10] == now.date().isoformat():
        return ts[11:16]
    return f"{ts[5:10]} {ts[11:16]}".strip()


def _verb(ev: str, status: str, keys: str) -> str:
    """The command an event came from, as far as its fields tell."""
    if ev in ("add", "claim"):
        return ev
    if status in VERBS:
        return VERBS[status]
    named: list[str] = keys.split(",")  # an unpin sets pin false: key `unpin` (DB-162)
    return "unpin" if "unpin" in named else "pin" if "pin" in named else "set"


def _field(r: sqlite3.Row, name: str) -> str:
    """A field that `entries` has no column for, '' when the entry lacks it."""
    return str(json.loads(r["json"]).get(name) or "")


class _Block:
    """Lines under a head, never longer than a budget. A line that does not fit is left
    out whole, never cut."""

    def __init__(self, head: str, budget: int) -> None:
        """Starts with `head`, which counts."""
        self.lines: list[str] = [head]
        self.used: int = len(head)
        self.budget: int = budget

    def reserve(self, text: str) -> bool:
        """Takes the room for `text` and the line end before it; False, and nothing
        taken, when there is not enough."""
        need: int = 1 + len(text)
        if self.used + need > self.budget:
            return False
        self.used += need
        return True

    def add(self, line: str) -> bool:
        """Adds `line` when it fits, and says whether it did."""
        fits: bool = self.reserve(line)
        if fits:
            self.lines.append(line)
        return fits

    def text(self) -> str:
        """The whole block."""
        return "\n".join(self.lines)


# ---- one result ---------------------------------------------------------------------


@dataclass
class Line:
    """One result line: a search.query.Hit or an `entries` row, plus why it is
    listed."""

    id: str
    type: str
    status: str
    inforce: bool
    pin: bool
    owner: str
    stage: str
    title: str
    rel: float
    score: float
    terms: tuple[str, ...]
    why: str = ""  # about a file: "ref" or "via <ID>"
    head: tuple[str, ...] = ()  # those of `terms` matched in title or label
    newer: str = ""  # the newest decision that says it replaces this one
    alike: str = ""  # the newest decision whose title starts like this one's
    word: int = 0  # fused only (search.query.Hit): rank in the word list, 0 none
    meaning: int = 0  # rank in the vector list, 0 none
    cos: float | None = None


def _from_hit(h: search.query.Hit) -> Line:
    """A search.query.Hit as a Line."""
    return Line(
        id=h.id, type=h.type, status=h.status, inforce=bool(h.inforce),
        pin=bool(h.pin), owner=h.owner, stage=h.stage, title=h.title,
        rel=float(h.rel), score=float(h.score), terms=tuple(h.terms),
        why=h.why, head=tuple(h.head), word=h.word, meaning=h.meaning, cos=h.cos,
    )


def _from_row(r: sqlite3.Row) -> Line:
    """A row of `entries` as a Line that nothing was searched for."""
    return Line(
        id=r["id"], type=r["type"], status=r["status"], inforce=bool(r["inforce"]),
        pin=bool(r["pin"]), owner=r["owner"], stage=r["stage"], title=r["title"],
        rel=1.0, score=1.0, terms=(),
    )


def _is_mention(term: str) -> bool:
    """A matched term that is an exact mention: an id, a label or a path."""
    return term.startswith(search.query.MENTION)


def _hit_line(x: Line, num: float) -> str:
    """The frozen line shape: <ID> <state> <num> <title><flags>[ <why>]. `num`
    (0.00 to 1.00) is what the list is ordered by, not the plain match. Flags:
    pin, the stage, `replaced? by <ID>` (a newer decision says it replaces this
    one) or `same subject as <ID>?` (a newer title starts alike: a hint)."""
    state: str = "in-force" if x.inforce else x.status
    parts: list[str] = [
        p for p in ("pin" if x.pin else "", x.stage,
                    f"replaced? by {x.newer}" if x.newer else "",
                    f"same subject as {x.alike}?" if x.alike else "") if p
    ]
    flags: str = f" [{','.join(parts)}]" if parts else ""
    return f"{x.id} {state} {num:.2f} {x.title}{flags}{' ' + x.why if x.why else ''}"


def _tagged(x: Line) -> str:
    """`split(t) ledger(t) file(n)`: t = the term matched in the title or the
    label, n = only in the note or desc; an exact mention reads
    `=<id, label or path>(t)`."""
    out: list[str] = [
        f"{t}(t)" if _is_mention(t) or t in x.head else f"{t}(n)" for t in x.terms
    ]
    return " ".join(out) or "-"


# ---- decisions that others replace --------------------------------------------------


def _newest(con: sqlite3.Connection) -> dict[str, str]:
    """Old decision in force -> the newest decision that says, in so many
    words, that it replaces it: the index's suspect pairs (old, new) followed
    to their end; the last pair of an old one wins. Only these change what is
    shown. Same-subject chains (`_same_subject`) never do: they are a hint."""
    step: dict[str, str] = dict(search.query.suspects(con))
    out: dict[str, str] = {}
    for old, new in step.items():
        while new in step:  # ends: the new one of a pair is always the younger entry
            new = step[new]
        out[old] = new
    return out


def _same_subject(con: sqlite3.Connection) -> dict[str, str]:
    """Older decision in force -> the newest one whose title starts with the
    same words (the index's chains). One rule said twice, or two rules that
    both hold: the index cannot tell, so this is only ever shown as a hint."""
    return {old: new for old, new in search.query.chains(con) if old != new}


def _older(newest: dict[str, str]) -> dict[str, list[str]]:
    """Newest member -> the ids it is newer than, the highest number first."""
    out: dict[str, list[str]] = {}
    for old, new in newest.items():
        out.setdefault(new, []).append(old)
    for olds in out.values():
        olds.sort(key=lambda i: -int(i.rsplit("-", 1)[-1]))
    return out


class _Claims:
    """Which decisions in force a newer one says, in words, that it replaces, and what
    the texts for the agent make of it."""

    def __init__(self, con: sqlite3.Connection) -> None:
        """Reads the claims once, for all lines of one text."""
        self.con: sqlite3.Connection = con
        self.newest: dict[str, str] = _newest(con)
        self.older: dict[str, list[str]] = _older(self.newest)

    def remark(
        self, eid: str, pinned: bool, was: dict[str, list[str]] | None = None
    ) -> str:
        """What a pointer or brief line adds about a replacement in words: the
        newest decision names what it says it replaces; a pinned decision that a
        newer one says it replaces (printed all the same) names that one. `was`:
        as `older`, for the replaced decisions the prompt named by their id."""
        out: str = ""
        if eid in self.older:
            out = NEWER_NOTE.format(olds=", ".join(self.older[eid]))
        if pinned and eid in self.newest:
            out += OLDER_HINT.format(new=self.newest[eid])
        if was and eid in was:
            out += REPLACES_NOTE.format(olds=", ".join(was[eid]))
        return out

    def successors(self, lines: list[Line]) -> dict[str, str]:
        """Each replaced decision among `lines` (`rk supersede`; the gate lets one
        through only when named by its id) -> the decision to show for it: the end
        of its chain, as `rk trace` follows it, or the one that says it replaces
        that end. A pinned end is shown itself."""
        olds: list[str] = [x.id for x in lines if not x.inforce]
        if not olds:
            return {}
        ents: dict[str, dict[str, Any]] = {
            r["id"]: json.loads(r["json"])
            for r in self.con.execute(
                "SELECT id, json FROM entries WHERE type = 'decision'"
            )
        }
        out: dict[str, str] = {}
        for old in olds:
            end: str = story.trace._chain(ents, old)[-1]
            pinned: bool = ents[end]["extra"].get("pin") is True
            out[old] = end if pinned else self.newest.get(end, end)
        return out

    def current(
        self, lines: list[Line], ends: dict[str, str] | None = None
    ) -> list[Line]:
        """`lines` with every replaced decision swapped for the newest member (at
        its place, with its match), each entry once. A pinned decision is never
        swapped: the user pinned that rule, so it is printed itself (with a hint,
        `remark`), whatever a newer decision says. `ends` (`successors`): the
        formally replaced ones, pinned or not; left out when what would take its
        place is not in force."""
        out: dict[str, Line] = {}
        for x in lines:
            new: str = (ends or {}).get(x.id, "")
            if not new and not x.pin:
                new = self.newest.get(x.id, "")
            if new:
                row: sqlite3.Row | None = self.con.execute(
                    "SELECT * FROM entries WHERE id = ?", (new,)
                ).fetchone()
                if row is None or not row["inforce"]:
                    continue
                x = replace(
                    _from_row(row), rel=x.rel, score=x.score, terms=x.terms,
                    head=x.head, why=x.why,
                )
            out.setdefault(x.id, x)
        return list(out.values())


def _demote(con: sqlite3.Connection, found: list[Line]) -> list[Line]:
    """`found` for a listing: a decision a newer one says it replaces is
    flagged and comes after that one when the list holds both; an older
    decision of a same-subject chain is only flagged, never moved."""
    newest: dict[str, str] = _newest(con)
    alike: dict[str, str] = _same_subject(con)
    place: dict[str, int] = {x.id: i for i, x in enumerate(found)}
    for x in found:
        x.newer = newest.get(x.id, "")
        x.alike = "" if x.newer else alike.get(x.id, "")

    def key(x: Line) -> tuple[int, int, int]:
        """Its own place, or right after the decision that replaces it."""
        mine: int = place[x.id]
        return (max(mine, place.get(x.newer, -1)), 1 if x.newer else 0, mine)

    return sorted(found, key=key)


# ---- stages and files that a command or a hook names --------------------------------


def _stage_ref(con: sqlite3.Connection, ref: str) -> str:
    """S-n for `ref`: a stage id, its title, or its code (`07` of `07-kind-topic`);
    refuses what names no stage or several."""
    rows: list[sqlite3.Row] = con.execute(
        "SELECT id, title FROM entries WHERE type = 'stage'"
    ).fetchall()
    hits: list[str] = [
        r["id"] for r in rows
        if ref in (r["id"], r["title"]) or r["title"].split("-", 1)[0] == ref
    ]
    if len(hits) != 1:
        raise RecallError(
            f"no stage '{ref}'" if not hits
            else f"'{ref}' names more than one stage ({', '.join(hits)}); pass the id"
        )
    return hits[0]


def _rel_path(repo: Path, path: str) -> str | None:
    """`path` relative to the repo, posix, normalised; None when it is outside."""
    if not path.strip():
        return None
    p: Path = Path(path)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(repo.resolve())
        except (ValueError, OSError):
            return None
    rel: str = posixpath.normpath(p.as_posix())
    return None if rel in (".", "..") or rel.startswith("../") else rel


def from_here(repo: Path, path: str) -> str:
    """A path typed on a command line: read from the current folder when a file lies
    there, in a folder below the top of the project or of one of its worktrees; else
    unchanged, so read from the root."""
    here: Path = Path.cwd().resolve()
    top: Path = repo.resolve()
    if (not path.strip() or Path(path).is_absolute() or top not in here.parents
            or not os.path.exists(here / path)):  # no error for a long name
        return path
    base: Path = next(
        d
        for d in (here, *here.parents)
        if d == top or core.model._main_checkout(d) == top
    )
    rel: str = posixpath.normpath((here.relative_to(base) / path).as_posix())
    return path if rel == ".." or rel.startswith("../") else rel


def _about(con: sqlite3.Connection, repo: Path, rel: str) -> tuple[str, list[Line]]:
    """The decisions in force about repo-relative `rel`, each with its reason:
    `ref` (it names the file) or `via <ID>` (an entry that names the file links
    it). Also the path as the ledger knows it: asked by absolute path, the
    index finds the same file in a worktree under the repo."""
    found: list[Line] = []
    key: str = rel
    # resolved: the index compares with the resolved ledger path (a symlinked
    # project dir, /tmp on macOS)
    where: str = (repo.resolve() / rel).as_posix()
    for h in search.query.about_file(con, where, inforce=True):
        x: Line = _from_hit(h)
        named: list[str] = [t for t in x.terms if _is_mention(t)]
        key = named[0][len(search.query.MENTION):] if named else key
        x.why = x.why or "ref"
        if x.inforce:
            found.append(x)
    return key, found


# ---- the commands -------------------------------------------------------------------


def _add_command(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser, name: str, text: str,
) -> argparse.ArgumentParser:
    """The parser of the command `name`; `text`: what its --help says."""
    return commands.add_parser(
        name, parents=[common], allow_abbrev=False, description=text
    )


def _parser() -> argparse.ArgumentParser:
    """The parser of all commands of this file."""
    common: argparse.ArgumentParser = argparse.ArgumentParser(
        add_help=False, allow_abbrev=False
    )
    common.add_argument("--repo", type=Path, default=None)
    common.add_argument("--who", default="lead")
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk", allow_abbrev=False
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = p.add_subparsers(
        dest="cmd", required=True
    )
    for options in (
        search.find._find_options, search.find._inforce_options,
        search.focus._brief_options, search.focus._focus_options,
        entry_ops.pins._pin_options,
        search.upkeep._index_options,
    ):
        options(commands, common)
    return p


HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "find": search.find._cmd_find, "inforce": search.find._cmd_inforce,
    "brief": search.focus._cmd_brief,
    "focus": search.focus._cmd_focus, "pin": entry_ops.pins._cmd_pin,
    "unpin": entry_ops.pins._cmd_pin, "index": search.upkeep._cmd_index,
}


def main(argv: list[str]) -> int:
    """Runs the command in `argv`, prints what refuses it; the exit code."""
    a: argparse.Namespace = _parser().parse_args(argv)
    try:
        return HANDLERS[a.cmd](a)
    except (RecallError, core.model.LedgerError) as e:
        print(f"error: {e}")
        return 1
    except sqlite3.Error as e:  # `rk index` asks the file itself: busy, read-only
        print(f"error: the index: {e} (try again; `rk index drop` removes it, the "
              "next command builds a new one)")
        return 1

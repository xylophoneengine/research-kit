"""rk find and rk inforce: ranked search by words, with search by meaning where it is
on, and the decisions in force.

`find_data` gives the viewer's search (GET /api/find) the same results.
"""

from __future__ import annotations

import argparse
import json
import posixpath
import re
import shlex
import sqlite3
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import (
    arguments,
    core,
    persistence,
    project,
    reports,
    search,
)
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import sqlite

NO_MATCH: str = (
    "no match for: {what}; try other words, rk inforce (decisions in force), "
    "or rk search <exact substring>"
)
SUSPECT: str = "suspect: {old} still in force, {new} says it replaces it"
SAME_SUBJECT: str = (
    "same subject?: {ids} (newest {new}): if one replaced the other, rk supersede"
)
# rk find with vectors missing: the word answer, and this (D-349)
PARTIAL: str = "{fresh} of {n} entries embedded (rk index --embed)"
# search.query.SemanticProvider: (query, [(id, text)]) -> [(id, cosine)]
Provider = Callable[[str, list[tuple[str, str]]], list[tuple[str, float]]]
Embed = Callable[[list[str], bool], list[bytes]]  # as sqlite.vectors.Embed

# ---- search by meaning --------------------------------------------------------------


def semantic_setup(repo: Path) -> str:
    """The setup of search by meaning that pm/config.json names; '' without the key or
    with an unreadable config (D-250: nothing loaded)."""
    try:
        setup: object = project.config.read_config(repo).get("semantic")
    except ledger.errors.LedgerError:
        return ""
    return setup if isinstance(setup, str) else ""


def _semantic(repo: Path, quiet: bool = False) -> tuple[Embed | None, str]:
    """(embedder, model) when pm/config.json names a semantic setup that is
    ready and every entry has a vector (`_embedded`); (None, the reason) when not,
    the reason also as one stderr line when the user can fix it: packages missing or
    broken, model folder, unknown setup (D-356: never on a machine that cannot run
    the runtime) and not `quiet`; (None, "") without a setup. rk find and the
    viewer's search use it (D-668), the hooks never do (D-303)."""
    setup: str = semantic_setup(repo)
    if not setup:
        return None, ""
    try:
        folder, why = search.semantic.ready(setup)
        if folder is not None:
            return _embedded(repo, folder)
        fixable: bool = not why.startswith(search.semantic.UNSUPPORTED)
    except ledger.errors.LedgerError:
        raise  # a refused ledger has no word answer either
    except Exception as e:  # never costs the word answer
        sqlite.database.doubt(e)
        # an installed runtime that breaks is fixable: say so
        why, fixable = search.lookup.error_line(e), True
    if fixable and not quiet:  # the word answer says why meaning is missing (DB-206)
        print(f"semantic: word results only ({why}); rk semantic status",
              file=sys.stderr)
    return None, why


def _embedded(repo: Path, folder: Path) -> tuple[Embed | None, str]:
    """(embedder, model) of the model in `folder`, after embedding up to 64 missing
    entries; (None, the reason) while some still lack a fresh vector (D-349: a partial
    vector list would lift the oldest entries) or the index can keep none. It writes,
    so the index is opened for this alone, before the search opens it to read."""
    with search.lookup.Opened(repo) as con:
        if sqlite.database.is_memory(con):
            return None, search.semantic.in_memory(repo)
        embed: Embed = search.model.load(folder)
        docs: list[tuple[str, str]] = sqlite.transform.docs(con)
        left: int = sqlite.vectors.embed(con, folder.name, embed, docs)[1]
    if left:
        return None, PARTIAL.format(fresh=len(docs) - left, n=len(docs))
    return embed, folder.name


# ---- what a search found ------------------------------------------------------------

# the frozen keys of a line in --json, in their order; `_Found.as_json` adds the others
JSON_KEYS: tuple[str, ...] = (
    "id", "type", "status", "inforce", "pin", "owner", "stage", "title"
)


@dataclass
class _Found:
    """The answer of find and inforce (frozen shapes, design 3.5).
    The number of a line (--json: `score`) is the value the list is ordered
    by, as a share of the first line's; a line moved down (a replaced
    decision) never shows more than the line above it. `rel` stays the plain
    match."""

    lines: list[search.lookup.Line]
    limit: int  # so many are shown, 0: all
    backend: str
    what: str = ""  # what was asked for
    # how many events match and are left out, a key of --json only when there are any
    events: int = 0
    semantic: str = ""  # why rk find did not blend; --explain ends with it
    # inforce only, in --json the keys "suspects" and "same_subject"
    suspects: list[tuple[str, str]] | None = None
    alike: list[list[str]] | None = None  # same-subject groups, the newest last
    total: int = 0  # how many there are, when `lines` are only the first
    # inforce only: {decision: its "check again" mark}, in --json "check_again" of a hit
    marks: dict[str, str] = field(default_factory=dict)

    def shown(self) -> list[tuple[search.lookup.Line, float]]:
        """The lines that are shown, each with its number."""
        top: float = self.lines[0].score if self.lines else 0.0
        out: list[tuple[search.lookup.Line, float]] = []
        last: float = 1.0
        for x in self.lines if self.limit <= 0 else self.lines[:self.limit]:
            last = min(last, x.score / top if top > 0 else 0.0)
            out.append((x, last))
        return out

    def as_json(self) -> dict[str, object]:
        """What `--json` prints."""
        out: dict[str, object] = {
            "hits": [self._hit(x, num) for x, num in self.shown()],
            "total": self.total or len(self.lines),
            "backend": self.backend,
        }
        if self.suspects is not None:
            out["suspects"] = [list(p) for p in self.suspects]
            out["same_subject"] = self.alike or []
        if self.events:
            out["events"] = self.events
        return out

    def _hit(self, x: search.lookup.Line, num: float) -> dict[str, object]:
        """One line for `--json`: the frozen keys, then those that it has."""
        d: dict[str, object] = {k: getattr(x, k) for k in JSON_KEYS}
        d.update(rel=round(x.rel, 4), score=round(num, 2), terms=list(x.terms))
        if x.why:
            d["why"] = x.why
        if x.meaning and x.cos is not None:
            d["cos"] = round(x.cos, 4)
        if x.newer:
            d["replaced_by"] = x.newer
        if x.alike:
            d["same_subject_as"] = x.alike
        if x.id in self.marks:
            d["check_again"] = self.marks[x.id]
        return d

    def show(self, footer: str, explain: bool = False) -> None:
        """Prints it for people. `footer`: how to see the lines that the limit cut;
        `explain`: also what matched, and the backend, that one on no match too."""
        if not self.lines:
            print(NO_MATCH.format(what=self.what))
        shown: list[tuple[search.lookup.Line, float]] = self.shown()
        for x, num in shown:
            print(search.lookup.hit_line(x, num))
            if x.id in self.marks:
                print(f"  {self.marks[x.id]}")
            if explain:
                self._explain(x)
        if len(shown) < (self.total or len(self.lines)):
            print(f"{len(shown)} of {self.total or len(self.lines)} {footer}")
        if explain and (self.lines or self.semantic):
            why: str = f"; semantic: {self.semantic}" if self.semantic else ""
            print(f"backend: {self.backend}{why}")
        for old, new in self.suspects or []:
            print(SUSPECT.format(old=old, new=new))
        for group in self.alike or []:
            print(SAME_SUBJECT.format(ids=", ".join(group), new=group[-1]))

    def _explain(self, x: search.lookup.Line) -> None:
        """Prints what matched in a line, and its ranks when meaning was blended in."""
        print(f"  terms: {search.lookup.tagged(x)}")
        if any(y.meaning for y in self.lines):
            cos: str = "-" if x.cos is None else f"{x.cos:.3f}"
            print(f"  ranks: word {x.word or '-'} meaning {x.meaning or '-'} cos {cos}")


# ---- rk find ------------------------------------------------------------------------


@dataclass(frozen=True)
class _Asked:
    """What a search is asked for."""

    text: str
    types: tuple[str, ...] = ()  # only these; () for all but events
    inforce: bool = False  # only decisions in force
    stage: str = ""  # only this one: its id, title or code
    sid: str = ""  # the session whose claimed stage ranks first


def find_lines(
    con: sqlite3.Connection, asked: _Asked, semantic: Provider | None = None,
    events: bool = False, limit: int = search.lookup.ALL,
) -> list[search.lookup.Line]:
    """The matches, best first, a replaced decision moved below its newest.
    `semantic`: the provider, only from `_blended`; `events`: list the type event
    too; `limit`: only the first ones are asked for."""
    hits: list[search.query.Hit] = search.query.search(
        con, asked.text, types=asked.types, inforce=asked.inforce,
        stage=search.lookup.stage_ref(con, asked.stage) if asked.stage else "",
        ctx_stage=search.query.claimed_stage(con, asked.sid), limit=limit,
        semantic=semantic, events=events,
    )
    found: list[search.lookup.Line] = search.lookup.demote(
        con, [search.lookup.from_hit(h) for h in hits]
    )
    ids: set[str] = {x.id for x in found}
    if len(hits) >= limit and any(x.newer and x.newer not in ids for x in found):
        # the newer one may rank below the cut: then the older one goes there too
        return find_lines(con, asked, semantic, events)
    return found


def _events_left_out(con: sqlite3.Connection, asked: _Asked) -> int:
    """How many events the words match (D-641: a search skips them)."""
    return len(search.query.search(
        con, asked.text, types=("event",),
        stage=search.lookup.stage_ref(con, asked.stage) if asked.stage else "",
        limit=search.lookup.ALL,
    ))


def _blended(
    con: sqlite3.Connection, asked: _Asked, events: bool, limit: int,
    embed: Embed | None, said: str,
) -> tuple[list[search.lookup.Line], str, str]:
    """(find_lines with the matches by meaning, the backend, why there are none:
    "" when they are in or nobody asked for them). `limit`: how many lines are
    enough without `embed`, which weighs every entry; `embed` and `said` are what
    `_semantic` gave."""
    provider: Provider | None = (
        sqlite.vectors.provider(con, said, embed) if embed else None
    )
    failed: list[str] = []

    def guarded(query: str, docs: list[tuple[str, str]]) -> list[tuple[str, float]]:
        """The provider; the index falls back to words when it raises, so why it did
        is kept here."""
        assert provider is not None
        try:
            return provider(query, docs)
        except Exception as e:
            failed.append(search.lookup.error_line(e))
            raise

    found: list[search.lookup.Line] = find_lines(
        con, asked, guarded if provider else None, events,
        search.lookup.ALL if provider else limit,
    )
    backend: str = sqlite.database.backend(con)
    if any(x.meaning for x in found):
        return found, f"{backend}+vec:{said}", ""
    return found, backend, failed[0] if failed else "" if provider else said


def _search(repo: Path, asked: _Asked, limit: int, quiet: bool = False) -> _Found:
    """The answer to `asked`, and how many events it left out: none in a project with
    its own type `event`, or when the filters would drop them anyway. The one copy of
    these steps, for rk find and the viewer. `quiet`: as for `_semantic`."""
    embed, said = _semantic(repo, quiet)
    with search.lookup.Opened(repo) as con:
        own: bool = bool(project.config.own_event(repo))
        # with a filter, or with events in the list, the lines are all read and counted
        plain: bool = not (own or asked.types or asked.inforce or asked.stage)
        cut: int = limit if plain and limit > 0 else search.lookup.ALL
        lines, backend, why = _blended(con, asked, own, cut, embed, said)
        total, left = 0, 0
        if plain:
            total, left = search.query.counted(con, asked.text)
        elif not (own or asked.types or asked.inforce):
            left = _events_left_out(con, asked)
    return _Found(
        lines, limit, backend, asked.text, left, why,
        # the count knows words only: with meaning there may be more lines than it
        total=max(total, len(lines)) if len(lines) == cut else 0,
    )


def find_data(repo: Path, text: str, limit: int) -> dict[str, object]:
    """What `rk find --json --limit <limit> -- <text>` prints, returned (the
    viewer's /api/find); no type, stage or in-force filter."""
    asked: _Asked = _Asked(text, sid=project.session.session_id())
    return _search(repo, asked, limit, quiet=True).as_json()


def find_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk find."""
    p: argparse.ArgumentParser = arguments.options.add_command(
        commands, common, "find", "Ranked lookup over every entry; a line is "
        "<ID> <state> <0.00-1.00> <title> [pin,S-n]."
    )
    p.add_argument("text", nargs="+", metavar="TEXT")
    p.add_argument("--type", default="")
    p.add_argument("--in-force", action="store_true",
                   help="only decisions in force (status done)")
    p.add_argument("--stage", default="")
    p.add_argument("--limit", type=int, default=10, help="0: all")
    p.add_argument("--json", action="store_true")
    p.add_argument("--explain", action="store_true",
                   help="the matched terms per hit, and the backend")


def cmd_find(a: argparse.Namespace) -> int:
    """rk find: the ranked list, and how many events it left out."""
    repo: Path = arguments.checks.repo_of(a)
    typ: str | None = reports.views.asked_type(a, repo)
    asked: _Asked = _Asked(
        " ".join(a.text), (typ,) if typ else (), a.in_force, a.stage,
        search.lookup.sid_of(a),
    )
    found: _Found = _search(repo, asked, arguments.checks.nonneg(a.limit, "--limit"))
    search.hook_texts.note_search(repo, asked.sid)
    if a.json:
        print(json.dumps(found.as_json()))
        return 0
    found.show("(--limit 0: all; --explain: matched terms)", a.explain)
    if found.events:
        what: str = (
            "1 event also matches" if found.events == 1
            else f"{found.events} events also match"
        )
        stage: str = f" --stage {a.stage}" if a.stage else ""
        print(f"{what}: rk find {shlex.quote(asked.text)} --type event{stage}")
    return 0


# ---- rk inforce ---------------------------------------------------------------------


def inforce_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk inforce."""
    p: argparse.ArgumentParser = arguments.options.add_command(
        commands, common, "inforce", "Decisions in force: all, those matching TEXT, "
        "or those that name a file (ref: directly; via <ID>: through a linked entry); "
        "then a suspect: line per decision another one says it replaces."
    )
    p.add_argument("text", nargs="*", metavar="TEXT")
    p.add_argument("--file", default=None, metavar="PATH")
    p.add_argument("--stage", default="")
    p.add_argument("--pinned", action="store_true")
    p.add_argument("--limit", type=int, default=20, help="0: all")
    p.add_argument("--json", action="store_true")


def _inforce_file(
    con: sqlite3.Connection, repo: Path, a: argparse.Namespace
) -> tuple[list[search.lookup.Line], str]:
    """The decisions about the file --file names, and what was asked for; says which
    file is meant when it is not the one of that name at the root."""
    typed: str = search.lookup.from_here(repo, a.file)
    rel: str | None = search.lookup.rel_path(repo, typed)
    if rel is None:
        raise search.lookup.RecallError(f"--file {a.file}: not a path inside the repo")
    key, found = search.lookup.about_file(con, repo, rel)
    if a.file not in (typed, key) and not a.json:
        print(f"file: {key}")  # one of that name may lie at the root too
    return found, f"--file {rel}"


def _inforce_lines(
    con: sqlite3.Connection, repo: Path, a: argparse.Namespace, stage: str
) -> tuple[list[search.lookup.Line], str]:
    """The decisions that --file or TEXT ask for, else all (pinned first, then the most
    cited, then the newest); and what was asked for."""
    if a.file is not None:
        return _inforce_file(con, repo, a)
    if a.text:
        what: str = " ".join(a.text)
        hits: list[search.query.Hit] = search.query.search(
            con, what, types=("decision",), inforce=True, stage=stage,
            ctx_stage=search.query.claimed_stage(con, search.lookup.sid_of(a)),
            limit=search.lookup.ALL,
        )
        return [search.lookup.from_hit(h) for h in hits], what
    rows: sqlite3.Cursor = con.execute(
        "SELECT * FROM entries WHERE inforce = 1 ORDER BY pin DESC, "
        "cited DESC, instant(created) DESC, rid DESC"
    )
    return [search.lookup.from_row(r) for r in rows], "decisions in force"


def cmd_inforce(a: argparse.Namespace) -> int:
    """rk inforce: the decisions in force (`_inforce_lines`); then one `suspect:`
    line per listed decision that another one says it replaces, and one `same
    subject?:` line per group of listed decisions whose titles start alike."""
    repo: Path = arguments.checks.repo_of(a)
    arguments.checks.nonneg(a.limit, "--limit")
    with search.lookup.Opened(repo) as con:
        stage: str = search.lookup.stage_ref(con, a.stage) if a.stage else ""
        lines, what = _inforce_lines(con, repo, a, stage)
        lines = search.lookup.demote(con, [
            x for x in lines
            if x.inforce and (not a.pinned or x.pin) and (not stage or x.stage == stage)
        ])
        found: _Found = _Found(lines, a.limit, sqlite.database.backend(con), what)
        listed: set[str] = {x.id for x, _ in found.shown()}
        state: core.entry.State = sqlite.book.Book(sqlite.book.Lent(con))
        found.marks = {
            i: entry_types.basis.mark(state, state[i])
            for i in entry_types.basis.check_again(state)
        }
        found.suspects = [p for p in search.query.suspects(con) if listed & {*p}]
        found.alike = [
            [*reversed(olds), new]  # the oldest first, the newest last
            for new, olds in search.lookup.older_ones(
                search.lookup.same_subject(con)
            ).items()
            if listed & {new, *olds}
        ]
    if a.text or a.file is not None:
        search.hook_texts.note_search(repo, search.lookup.sid_of(a))
    if a.json:
        print(json.dumps(found.as_json()))
    else:
        found.show("(--limit 0: all)")
    return 0


# ---- rk search ----------------------------------------------------------------------
def _names_file(e: core.entry.Entry, path: str) -> bool:
    """`path` (normalized) is a traced file of `e` (also the old name of a
    rename) or one of its refs."""
    return any(
        path in (posixpath.normpath(str(x["path"])),
                 posixpath.normpath(str(x["old"])) if x["old"] else "")
        for x in e.files
    ) or any(  # a ref may carry a :line or #anchor suffix (the viewer matches so)
        posixpath.normpath(re.sub(r"[:#][^/]*$", "", r)) == path  # not in a folder
        for r in e.refs
    )


def _searched_file(a: argparse.Namespace, repo: Path) -> str | None:
    """The path of --file as refs are stored (DB-133: an absolute one too), None without
    the option; refuses what names no file. Says which file is meant when it was read
    from the current folder."""
    if a.file is None:
        return None
    typed: str = search.lookup.from_here(repo, a.file)
    path: str = posixpath.normpath(
        arguments.refs.rel_refs(repo, [typed], "--file", strict=False)[0]
    )
    if path == ".":
        raise ledger.errors.LedgerError(
            "--file needs a file path, not a folder or empty"
        )
    if typed != a.file:
        print(f"file: {path}")  # one of that name may lie at the root too
    return path


def _says(e: core.entry.Entry, text: str) -> bool:
    """Whether a text of `e` has the lower-case `text` in it."""
    return any(
        text in str(s).lower()
        for s in (
            e.title,
            e.note,
            e.desc,
            e.extra.get("legacy_id", ""),
            e.extra.get("source", ""),
        )
    )


def cmd_search(a: argparse.Namespace) -> int:
    """rk search: the entries that have the text or name the file, newest first
    (DB-133: the limit cuts the oldest); refuses a search for nothing."""
    repo: Path = arguments.checks.repo_of(a)
    state: core.entry.State = persistence.reading.load(repo)
    typ: str | None = reports.views.asked_type(a, repo)
    if (a.text, a.source, a.legacy_id, a.file) == (None,) * 4:
        raise ledger.errors.LedgerError(
            "search needs TEXT, --source, --label or --file"
        )
    text: str = (a.text or "").lower()
    path: str | None = _searched_file(a, repo)
    hits: list[core.entry.Entry] = [
        e
        for e in reversed(list(state.values()))
        if typ in (None, e.type)
        and (a.source is None or e.extra.get("source") == a.source)
        and (a.legacy_id is None or e.extra.get("legacy_id") == a.legacy_id)
        and (path is None or _names_file(e, path))
        and _says(e, text)
    ]
    limit: int = arguments.checks.nonneg(a.limit, "--limit")
    cap: list[core.entry.Entry] = hits[:limit] if limit else hits
    own: str = project.config.own_event(repo)
    lines: list[str] = []
    for e in cap:
        src: str = f" [src {e.extra['source']}]" if core.entry.is_imported(e) else ""
        lines.append(f"{e.id} {reports.views.word(state, e, own)}: {e.title}{src}")
    if len(cap) < len(hits):
        lines.append(reports.views.more_line(len(hits) - len(cap)))
    if lines:
        print("\n".join(lines))
    # a search of this session: its next question may be asked (D-640)
    search.hook_texts.note_search(repo, project.session.session_id())
    return 0

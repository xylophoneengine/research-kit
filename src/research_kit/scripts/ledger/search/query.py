"""What is asked of the derived index (persistence/sqlite): the words of a query, ranked
search,
what is known of a file and of a session, and the entries that seem to replace each
other. Nothing here writes. Standard library only.
"""

from __future__ import annotations

import functools
import json
import math
import os
import re
import sqlite3
from collections.abc import Callable, Iterable, Set
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TypeVar

from research_kit.scripts.ledger import core, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import sqlite

_T = TypeVar("_T")
# the six ranking constants (design 3.3); only the scenario lane tunes them
W_PIN: float = 1.0
W_STAGE: float = 0.5
W_INFORCE: float = 0.25
W_CITED: float = 0.1  # per entry that links to it, CITED_CAP at most
CITED_CAP: int = 5
BODY: float = 0.6  # a term matched outside title and label
GATE_REL: float = 0.34  # the prompt hook's floor on `rel`
TERM_MIN: int = 2  # letters of a query word
TERMS_MAX: int = 40
TERMS_KEPT: int = 12
# reciprocal-rank fusion with a semantic provider, equal weights (D-318)
RRF_K: int = 60
MENTION: str = "="  # prefix in Hit.terms of an exact mention (id, label, path)
VIA: str = "via "  # prefix of Hit.why: the linked entry that names the file


@dataclass(frozen=True)
class Hit:
    """One entry that a search or a lookup found, with how well it fits and why."""

    id: str
    type: str
    status: str
    owner: str
    stage: str
    title: str
    pin: bool
    inforce: bool
    rel: float
    score: float
    terms: tuple[str, ...]
    why: str = ""  # about_file: "ref" (it names the file) or "via <ID>"
    head: tuple[str, ...] = ()  # those of `terms` matched in title or label
    # fused with a semantic provider only (D-318): rank in the word list
    # without the stage weight and in the vector list (0: not in it), cosine
    word: int = 0
    meaning: int = 0
    cos: float | None = None


SemanticProvider = Callable[[str, list[tuple[str, str]]], list[tuple[str, float]]]
# (query, [(id, text)]) -> [(id, similarity)]; design 3.6

# ---- the words of a query -----------------------------------------------------------

STOP: frozenset[str] = frozenset(
    "the and for are but not you all any can had her his was one our out has have "
    "with this that from they will would there their what about which when how "
    "into than then them these those some could other its also should please does "
    "did why where who whom been were just only over very each such per via "
    "of in on is no to it as by at or an up so be if do go we me my us ok am "
    "he re ve ll vs".split()
)
_ID_RE: re.Pattern[str] = re.compile(r"\b[A-Z]{1,3}-[1-9][0-9]*\b")
_SPLIT_RE: re.Pattern[str] = re.compile(r"[\s,;()\[\]{}<>\"'`]+")
PATH_LOOKUPS: int = 50  # path-like tokens of one text looked up in `files`
# the most that `_hit` can weigh a `rel` with: who cannot reach a score is not read
W_ALL: float = 1.0 + W_PIN + W_STAGE + W_INFORCE + W_CITED * CITED_CAP
CHUNK: int = 400  # entries read in one query
_COLS: str = (
    "rid, id, type, title, status, owner, stage, label, updated, pin, inforce, cited"
)


def snapshot(fn: Callable[..., _T]) -> Callable[..., _T]:
    """Run `fn(con, ...)` in one read transaction: its queries see one state
    of the index while another session logs an entry or rebuilds it."""

    @functools.wraps(fn)
    def run(con: sqlite3.Connection, *args: object, **kwargs: object) -> _T:
        """`fn`, in the transaction of the caller when there is one."""
        if con.in_transaction:
            return fn(con, *args, **kwargs)
        con.execute("BEGIN")
        try:
            return fn(con, *args, **kwargs)
        finally:
            con.execute("ROLLBACK")

    return run


def terms(text: str, shortest: int = TERM_MIN) -> list[str]:
    """The query terms of `text`: lowercase runs of `shortest` or more letters
    and digits, minus the stop list, the first TERMS_MAX distinct."""
    out: list[str] = []
    for w in sqlite.transform.WORD_RE.findall(text.lower()):
        if len(w) >= shortest and w not in STOP and w not in out:
            out.append(w)
            if len(out) == TERMS_MAX:
                break
    return out


def _stem(w: str) -> str:
    """The stem of a word, so that "ledgers" finds "ledger" without FTS5."""
    # ponytail: crude suffix stemmer for the scan backend (plural, -ing, -ed,
    # final e); FTS5's porter is the real one, a few thousand entries the ceiling
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 3 and w.endswith("s") and w[-2] not in "sui":
        w = w[:-1]
    for suffix in ("ing", "ed"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            w = w[: -len(suffix)]
            if w[-1] == w[-2] and w[-1] not in "lsz":
                w = w[:-1]
            break
    return w[:-1] if len(w) > 3 and w.endswith("e") else w


def _sets_fts(
    con: sqlite3.Connection, ts: list[str]
) -> dict[str, tuple[set[int], set[int]]]:
    """Per term: (rids matching anywhere, rids matching in title or label)."""
    out: dict[str, tuple[set[int], set[int]]] = {}
    q: str = "SELECT rowid FROM fts WHERE fts MATCH ?"
    for t in ts:
        anywhere: set[int] = {r[0] for r in con.execute(q, (f'"{t}"',))}
        head: set[int] = (
            {r[0] for r in con.execute(q, (f'{{title label}}: "{t}"',))}
            if anywhere else set()
        )
        out[t] = (anywhere, head)
    return out


def _sets_scan(
    con: sqlite3.Connection, ts: list[str]
) -> dict[str, tuple[set[int], set[int]]]:
    """What `_sets_fts` gives, from the words themselves: for a SQLite without FTS5."""
    # ponytail: linear scan of every entry per query; upgrade = FTS5
    stems: dict[str, str] = {t: _stem(t) for t in ts}
    out: dict[str, tuple[set[int], set[int]]] = {t: (set(), set()) for t in ts}
    for r in con.execute("SELECT rid, title, label, json FROM entries"):
        e: core.entry.Entry = core.entry.Entry(**json.loads(r["json"]))
        title: str = f"{r['title']} {r['label']}".lower()
        head: set[str] = {_stem(w) for w in sqlite.transform.WORD_RE.findall(title)}
        text: str = f"{e.desc} {sqlite.transform.note_text(e)}".lower()
        body: set[str] = {_stem(w) for w in sqlite.transform.WORD_RE.findall(text)}
        for t, s in stems.items():
            if s in head:
                out[t][1].add(r["rid"])
            if s in head or s in body:
                out[t][0].add(r["rid"])
    return out


def _sets(
    con: sqlite3.Connection, ts: list[str]
) -> dict[str, tuple[set[int], set[int]]]:
    """`_sets_fts` or `_sets_scan`, whichever this index can answer; no term, no
    query."""
    if not ts:
        return {}
    if sqlite.database.backend(con) == "fts5":
        return _sets_fts(con, ts)
    return _sets_scan(con, ts)


def held(con: sqlite3.Connection, term: str) -> int:
    """How many entries hold one term of `terms` anywhere, events left out (D-641)."""
    if sqlite.database.backend(con) != "fts5":
        return len(_sets(con, [term])[term][0] - _events(con))
    return con.execute(
        "SELECT count(*) FROM fts WHERE fts MATCH ? AND rowid NOT IN "
        "(SELECT rid FROM entries WHERE type = 'event')", (f'"{term}"',)
    ).fetchone()[0]


def _events(con: sqlite3.Connection) -> set[int]:
    """The rids of the entries of type event."""
    return {r[0] for r in con.execute("SELECT rid FROM entries WHERE type = 'event'")}


def _among(con: sqlite3.Connection, events: bool) -> set[int]:
    """The rids that a search looks at: all entries, without the events unless asked."""
    every: set[int] = {r[0] for r in con.execute("SELECT rid FROM entries")}
    return every if events else every - _events(con)


# ---- ranked search (design 3.3) -----------------------------------------------------


def _naming(
    con: sqlite3.Connection, path: str, among: Set[int]
) -> tuple[str, list[int]]:
    """`path` as `files` has it (`file_key`), and the rids of `among` that name it."""
    name: str = file_key(con, path)
    return name, [
        r[0]
        for r in con.execute(
            "SELECT e.rid FROM entries e JOIN (SELECT DISTINCT id FROM files "
            "WHERE path = ?) f ON e.id = f.id ORDER BY e.id", (name,)
        )
        if r[0] in among
    ]


def _holder(
    con: sqlite3.Connection, column: str, value: str, among: Set[int]
) -> list[int]:
    """The rid of `among` with `value` as its `column`, the last added one; []
    without one."""
    for r in con.execute(
        f"SELECT rid FROM entries WHERE {column} = ? ORDER BY rid DESC", (value,)
    ):
        if r[0] in among:
            return [r[0]]
    return []


def _mentions(
    con: sqlite3.Connection, text: str, among: Set[int]
) -> tuple[dict[int, list[str]], str]:
    """Exact mentions in `text` of entries of `among`: ids, labels and paths the index
    knows, as {rid: ["=<mention>", ...]}, and the text without them."""
    # a byte of an argument that is no UTF-8: SQLite takes no half of a pair
    text = text.encode(errors="replace").decode()
    found: dict[int, list[str]] = {}
    rest: str = text
    lookups: int = 0
    for tok in dict.fromkeys(_ID_RE.findall(text) + _SPLIT_RE.split(text)):
        tok = tok.rstrip(".:!?")
        rids: list[int] = []
        name: str = tok
        if tok:
            rids = _holder(con, "id", tok, among) or _holder(con, "label", tok, among)
        if not rids and ("/" in tok or "." in tok) and lookups < PATH_LOOKUPS:
            lookups += 1
            name, rids = _naming(con, tok, among)
        for rid in rids:
            if MENTION + name not in found.setdefault(rid, []):
                found[rid].append(MENTION + name)
        if rids:
            # as a whole word: "plot" is not cut out of "plotting"
            rest = re.sub(rf"(?<!\w){re.escape(tok)}(?!\w)", " ", rest)
    return found, rest


def _hit(
    r: sqlite3.Row, rel: float, matched: Iterable[str], ctx_stage: str,
    why: str = "", head: Iterable[str] = (),
) -> Hit:
    """The hit of one entry: its score is `rel`, weighed by what the entry is."""
    weight: float = (
        1.0 + W_PIN * bool(r["pin"])
        + W_STAGE * bool(ctx_stage and r["stage"] == ctx_stage)
        + W_INFORCE * bool(r["inforce"]) + W_CITED * min(r["cited"], CITED_CAP)
    )
    return Hit(
        r["id"], r["type"], r["status"], r["owner"], r["stage"], r["title"],
        bool(r["pin"]), bool(r["inforce"]), rel, rel * weight, tuple(matched),
        why, tuple(head),
    )


def _said(h: Hit) -> bool:
    """Whether the query names this entry: by id, label or a path of it."""
    return any(t.startswith(MENTION) for t in h.terms)


def _ordered(
    hits: list[Hit], rows: dict[str, sqlite3.Row], named: bool = True
) -> list[Hit]:
    """The named ones first (D-318; not with `named` False), then score descending,
    then updated descending, then id."""
    hits = sorted(hits, key=lambda h: h.id)
    hits.sort(
        key=lambda h: sqlite.transform.instant(rows[h.id]["updated"]), reverse=True
    )
    hits.sort(key=lambda h: (named and _said(h), h.score), reverse=True)
    return hits


def _fuse(
    con: sqlite3.Connection, text: str, hits: list[Hit], cand: dict[str, sqlite3.Row],
    ctx_stage: str, semantic: SemanticProvider,
) -> list[Hit]:
    """D-318: hits with an exact mention first, in lexical order; the rest by
    reciprocal-rank fusion (RRF_K, equal weights) of the lexical ranking
    without the stage weight and the candidates the provider scores, by
    cosine; ties keep word, then vector order. score = the fused value (a
    mention: the top one), rel and terms stay lexical. `hits` unchanged when
    the provider scores no candidate."""
    ranked: list[tuple[str, float]] = sorted(
        (x for x in semantic(
            text, [d for d in sqlite.transform.docs(con) if d[0] in cand]
        )
         if x[0] in cand),
        key=lambda x: -x[1],
    )
    if not ranked:
        return hits
    plain: list[Hit] = [
        _hit(cand[h.id], h.rel, h.terms, "", h.why, h.head) for h in hits
    ]
    # the stage only weighs the lexical answer (D-318)
    words: list[str] = [h.id for h in _ordered(plain, cand, named=False)]
    vectors: list[str] = [eid for eid, _ in ranked]
    fused: dict[str, float] = {}
    for ids in (words, vectors):
        for k, eid in enumerate(ids, 1):
            fused[eid] = fused.get(eid, 0.0) + 1.0 / (RRF_K + k)
    place: dict[str, int] = {eid: n for n, eid in enumerate(fused)}
    said: list[str] = [h.id for h in hits if _said(h)]
    rest: list[str] = sorted(
        (eid for eid in fused if eid not in said), key=lambda e: (-fused[e], place[e])
    )
    top: float = max(fused.values())
    word_at: dict[str, int] = {eid: k for k, eid in enumerate(words, 1)}
    vector_at: dict[str, int] = {eid: k for k, eid in enumerate(vectors, 1)}
    cos: dict[str, float] = dict(ranked)
    by_id: dict[str, Hit] = {h.id: h for h in hits}
    return [
        replace(
            by_id[eid] if eid in by_id else _hit(cand[eid], 0.0, (), ctx_stage),
            score=top if eid in said else fused[eid], word=word_at.get(eid, 0),
            meaning=vector_at.get(eid, 0), cos=cos.get(eid),
        )
        for eid in said + rest
    ]


@dataclass
class _Matches:
    """Which entries a query matches, by rid, and with what."""

    # its exact mentions, then the matched terms in the order of the query
    terms: dict[int, list[str]]
    heads: dict[int, list[str]]  # those of the terms in the title or label
    rel: dict[int, float]  # how much of the query it matches, 1 for a mention


def _match(
    con: sqlite3.Connection, text: str, among: Set[int], shortest: int = TERM_MIN
) -> _Matches:
    """The entries of `among` that `text` names or shares a word with. A rare word
    counts more than an everyday one (`idf`), one in the body less than in the title."""
    mentions, rest = _mentions(con, text, among)
    ts: list[str] = terms(rest, shortest)
    sets: dict[str, tuple[set[int], set[int]]] = {
        t: (anywhere & among, head & among)
        for t, (anywhere, head) in _sets(con, ts).items()
    }
    idf: dict[str, float] = {
        t: math.log(1.0 + len(among) / len(sets[t][0])) for t in ts if sets[t][0]
    }
    kept: set[str] = set(sorted(idf, key=lambda t: -idf[t])[:TERMS_KEPT])
    # a word no entry holds is part of the question too: as heavy as one that a
    # single entry holds, so matching only the everyday words is a weak match
    lost: float = math.log(1.0 + len(among)) * (len(ts) - len(idf))
    total: float = sum(idf[t] for t in kept) + lost
    weight: dict[int, float] = {}
    found: _Matches = _Matches({rid: list(m) for rid, m in mentions.items()}, {}, {})
    for t in (t for t in ts if t in kept):  # so Hit.terms reads like the query
        anywhere, head = sets[t]
        for rid in anywhere:
            part: float = 1.0 if rid in head else BODY
            weight[rid] = weight.get(rid, 0.0) + idf[t] * part
            found.terms.setdefault(rid, []).append(t)
        for rid in head:
            found.heads.setdefault(rid, []).append(t)
    found.rel = {rid: min(1.0, w / total) for rid, w in weight.items()}
    found.rel.update(dict.fromkeys(mentions, 1.0))
    return found


@dataclass(frozen=True)
class _Filter:
    """What a search lets through: "" and () and False ask for nothing."""

    types: tuple[str, ...]
    inforce: bool
    stage: str

    def keeps(self, r: sqlite3.Row) -> bool:
        """Whether the entry of this row passes."""
        return (
            (not self.types or r["type"] in self.types)
            and (not self.inforce or bool(r["inforce"]))
            and (not self.stage or r["stage"] == self.stage)
        )


def _rows(con: sqlite3.Connection, rids: list[int]) -> list[sqlite3.Row]:
    """The rows of `rids`, CHUNK at most."""
    marks: str = ", ".join("?" * len(rids))
    return con.execute(
        f"SELECT {_COLS} FROM entries WHERE rid IN ({marks})", rids
    ).fetchall()


def _first(
    con: sqlite3.Connection, found: _Matches, keep: _Filter, ctx_stage: str,
    limit: int, least: float,
) -> list[Hit]:
    """The first `limit` hits of `found` with `rel` of `least` or more, in the order of
    `_ordered`. It reads by falling `rel`, and stops where no `rel` left could, with the
    most weight, reach the score of the last hit."""
    order: list[int] = sorted(
        (rid for rid in found.terms if found.rel[rid] >= least),
        key=lambda rid: -found.rel[rid],
    )
    hits: list[Hit] = []
    seen: dict[str, sqlite3.Row] = {}
    for start in range(0, len(order) if limit > 0 else 0, CHUNK):
        if len(hits) >= limit:
            last: float = sorted((h.score for h in hits), reverse=True)[limit - 1]
            if found.rel[order[start]] * W_ALL < last:
                break
        for r in _rows(con, order[start:start + CHUNK]):
            if keep.keeps(r):
                rid: int = r["rid"]
                seen[r["id"]] = r
                hits.append(_hit(
                    r, found.rel[rid], found.terms[rid], ctx_stage,
                    head=found.heads.get(rid, ()),
                ))
    return _ordered(hits, seen)[: max(limit, 0)]


@snapshot
def counted(con: sqlite3.Connection, text: str) -> tuple[int, int]:
    """(entries that `text` finds, events aside; events that it finds): what `search`
    gives without a limit, counted without reading a row."""
    events: set[int] = _events(con)
    found: int = len(_match(con, text, _among(con, False)).terms)
    if not events:
        return found, 0
    with_events: _Matches = _match(con, text, _among(con, True))
    return found, len(with_events.terms.keys() & events)


@snapshot
def search(
    con: sqlite3.Connection, text: str, *, types: tuple[str, ...] = (),
    inforce: bool = False, stage: str = "", ctx_stage: str = "", limit: int = 20,
    semantic: SemanticProvider | None = None, events: bool = False,
    least: float = 0.0, shortest: int = TERM_MIN,
) -> list[Hit]:
    """Entries ranked for `text` by the one formula of design 3.3, on either
    backend. `types`, `inforce` and `stage` filter; `ctx_stage` only weighs.
    An exact mention (id, label, a path in `files`) gives rel 1 and leads
    Hit.terms with the MENTION prefix; the matched query terms follow, and
    Hit.head holds those of them that matched in the title or label. Entries of
    type event (D-641) are as good as absent, also for the weight of a term,
    without `events` or "event" in `types`. Without a provider only the rows of
    entries that can be among the first `limit` are read, none below `least` (`rel`);
    a provider weighs every entry. `shortest`: as for `terms`."""
    with_events: bool = events or "event" in types
    keep: _Filter = _Filter(types, inforce, stage)
    found: _Matches = _match(con, text, _among(con, with_events), shortest)
    if semantic is None:
        return _first(con, found, keep, ctx_stage, limit, least)
    cand: dict[str, sqlite3.Row] = {
        r["id"]: r
        for r in con.execute(f"SELECT {_COLS} FROM entries")
        if (with_events or r["type"] != "event") and keep.keeps(r)
    }
    by_rid: dict[int, sqlite3.Row] = {r["rid"]: r for r in cand.values()}
    hits: list[Hit] = _ordered(
        [
            _hit(
                by_rid[rid], found.rel[rid], matched, ctx_stage,
                head=found.heads.get(rid, ()),
            )
            for rid, matched in found.terms.items()
            if rid in by_rid
        ],
        cand,
    )
    try:
        hits = _fuse(con, text, hits, cand, ctx_stage, semantic)
    except Exception as e:  # a provider's trouble never costs the lexical answer
        sqlite.database.doubt(e)
    return hits[: max(limit, 0)]


# ---- file, related and session lookups ----------------------------------------------


def file_key(con: sqlite3.Connection, path: str) -> str:
    """The path in `files` that `path` means: itself (normalised); for an
    absolute path in the ledger's repo or a worktree of it the one relative to the
    repo, else its longest suffix of two or more parts that `files` knows (the same
    file in the worktree). '' when the index knows none."""
    tries: list[str] = []
    for p in sqlite.transform.path_names(path):
        if not (p.startswith("/") or re.match(r"[A-Za-z]:/", p)):
            tries.append(p)
            continue
        row: sqlite3.Row | None = con.execute(
            "SELECT value FROM meta WHERE key = 'ledger_path'"
        ).fetchone()
        if row is None:
            continue
        top: Path = Path(row["value"]).parents[1]
        real: str = Path(os.path.realpath(p)).as_posix()
        if real.startswith(top.as_posix() + "/"):
            tries.append(real[len(top.as_posix()) + 1:])
        elif not any(  # os.path: no error for a name that is too long
            os.path.isdir(d) and project.place.main_checkout(d) == top
            for d in Path(real).parents
        ):
            continue  # another project's file is not this one's
        parts: list[str] = [x for x in real.split("/") if x]
        tries += ["/".join(parts[k:]) for k in range(len(parts) - 1)]
    for t in tries:
        if t and con.execute(
            "SELECT 1 FROM files WHERE path = ? LIMIT 1", (t,)
        ).fetchone():
            return t
    return ""


@snapshot
def about_file(
    con: sqlite3.Connection, path: str, *, inforce: bool = True
) -> list[Hit]:
    """Entries naming `path` (a changed file, its old name, a ref: rel 1,
    Hit.why "ref") plus the decisions linked to or from them, one hop (rel
    BODY, Hit.why "via <ID>"). `inforce`: only decisions in force."""
    key: str = file_key(con, path)
    if not key:
        return []
    # the entries that name the file and those one link away, of any kind of link:
    # what the walk below does not take stays unused
    named: str = "SELECT id FROM files WHERE path = :path"
    rows: dict[str, sqlite3.Row] = {
        r["id"]: r for r in con.execute(
            f"SELECT {_COLS} FROM entries WHERE id IN ({named}) "
            f"OR id IN (SELECT dst FROM links WHERE src IN ({named})) "
            f"OR id IN (SELECT src FROM links WHERE dst IN ({named}))", {"path": key}
        )
    }
    direct: list[str] = [
        r["id"]
        for r in con.execute(
            "SELECT DISTINCT id FROM files WHERE path = ? ORDER BY id", (key,)
        )
        if r["id"] in rows
    ]
    found: dict[str, tuple[float, str]] = {d: (1.0, "ref") for d in direct}
    for d in direct:
        for r in con.execute(
            f"SELECT dst AS x FROM links WHERE src = ? AND kind IN "
            f"{sqlite.transform.CITING} UNION SELECT src FROM links WHERE dst = ? "
            f"AND kind IN {sqlite.transform.CITING} ORDER BY 1",
            (d, d),
        ):
            x: str = r["x"]
            if x in rows and x not in found and rows[x]["type"] == "decision":
                found[x] = (BODY, VIA + d)
    return _ordered(
        [
            _hit(rows[i], rel, (MENTION + key,), "", why)
            for i, (rel, why) in found.items()
            if not inforce or rows[i]["inforce"]
        ],
        rows,
    )


def suspects(con: sqlite3.Connection) -> list[tuple[str, str]]:
    """Replaced in so many words: (decision still in force, newer decision in
    force that says it replaces it) pairs, the oldest first. These are the
    `says-replaces` links (kept for every such claim in a decision's title,
    note or desc) whose two ends are in force. Reported, never resolved
    here: the fix is `rk supersede`."""
    return [
        (r["dst"], r["src"])
        for r in con.execute(
            "SELECT l.dst, l.src FROM links l JOIN entries o ON o.id = l.dst "
            "JOIN entries n ON n.id = l.src WHERE l.kind = 'says-replaces' "
            "AND o.inforce = 1 AND n.inforce = 1 AND n.rid > o.rid "
            "ORDER BY o.rid, n.rid"
        )
    ]


def chains(con: sqlite3.Connection) -> list[tuple[str, str]]:
    """Same subject, said again: (older decision in force, the newest decision
    in force whose title starts with the same words) pairs, the oldest first
    (the `chain` links). A hint to look, weaker than suspects(): two rulings
    on one subject can both hold."""
    return [
        (r["dst"], r["src"])
        for r in con.execute(
            "SELECT l.dst, l.src FROM links l JOIN entries o ON o.id = l.dst "
            "WHERE l.kind = 'chain' ORDER BY o.rid"
        )
    ]


def session_events(
    con: sqlite3.Connection, sid: str, limit: int = 5
) -> list[sqlite3.Row]:
    """The newest `limit` ledger lines of session `sid`, newest first: the
    columns of `events` plus the entry's `title` and `type`."""
    if not sid:
        return []
    return con.execute(
        "SELECT e.line, e.ts, e.who, e.ev, e.id, e.sid, e.status, e.keys, "
        "n.title, n.type FROM events e LEFT JOIN entries n ON n.id = e.id "
        "WHERE e.sid = ? ORDER BY e.line DESC LIMIT ?", (sid, max(limit, 0)),
    ).fetchall()


def claimed_stage(con: sqlite3.Connection, sid: str) -> str:
    """The open stage session `sid` claims (S-n), or ''."""
    mine: core.entry.Entry | None = entry_types.stage.claimed_stage(
        sqlite.book.Book(sqlite.book.Lent(con)), sid
    )
    return mine.id if mine else ""

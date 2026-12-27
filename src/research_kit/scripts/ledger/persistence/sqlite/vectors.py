"""The embeddings of the entries, stored in the index beside their rows."""

from __future__ import annotations

import hashlib
import operator
import sqlite3
import sys
from array import array
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # Python itself skips it: only load() imports them
    pass


# (texts, is_query) -> one 4*dim-byte little-endian float32 L2-normalised vector each
Embed = Callable[[list[str], bool], list[bytes]]

# search.query.SemanticProvider: (query, [(id, text)]) -> [(id, similarity)]
Provider = Callable[[str, list[tuple[str, str]]], list[tuple[str, float]]]
CAP: int = 64  # vectors one `rk find` writes at most


class VectorsError(Exception):
    """The model cannot be loaded; str() is one line of at most LINE_MAX chars."""


# ---- the stored vectors -------------------------------------------------------------
def _hash(text: str) -> str:
    """What a row keeps of its text, to see later that the text has changed."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _stale(
    con: sqlite3.Connection, model: str, docs: list[tuple[str, str]]
) -> list[tuple[str, str, str]]:
    """(id, text, hash) of the docs without a fresh row."""
    have: dict[str, str] = dict(
        con.execute(
            "SELECT id, text_hash FROM vectors WHERE model = ?", (model,)
        ).fetchall()
    )
    hashed: list[tuple[str, str, str]] = [(eid, t, _hash(t)) for eid, t in docs]
    return [x for x in hashed if have.get(x[0]) != x[2]]


def embed(
    con: sqlite3.Connection, model: str, embed: Embed, docs: list[tuple[str, str]],
    cap: int | None = CAP,
) -> tuple[int, int]:
    """Embed the docs without a fresh row (`cap` of them at most, None: all) and
    store them: (written, left). Computes with no transaction open (an open read
    ends here), then writes in one BEGIN IMMEDIATE; a busy lock writes nothing.
    Nothing on an in-memory index (its rows would die with the process)."""
    todo: list[tuple[str, str, str]] = _stale(con, model, docs)
    if not con.execute("PRAGMA database_list").fetchone()[2] or not todo:
        return 0, len(todo)
    con.commit()
    part: list[tuple[str, str, str]] = todo if cap is None else todo[:max(cap, 0)]
    vecs: list[bytes] = embed([text for _, text, _ in part], False) if part else []
    if len(vecs) != len(part):
        raise VectorsError(f"the embedder gave {len(vecs)} vectors for {len(part)}")
    try:
        con.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as e:
        if "locked" in str(e) or "busy" in str(e):
            return 0, len(todo)  # another session writes: the rows we have answer
        raise
    with con:  # commits, or rolls back when it raises
        con.executemany(
            "INSERT OR REPLACE INTO vectors VALUES (?, ?, ?, ?, ?)",
            [(eid, model, len(v) // 4, h, v) for (eid, _, h), v in zip(part, vecs)],
        )
    return len(part), len(todo) - len(part)


def count(con: sqlite3.Connection, model: str, docs: list[tuple[str, str]]) -> int:
    """How many of the docs have a fresh row."""
    return len(docs) - len(_stale(con, model, docs))


# ---- scores -------------------------------------------------------------------------
def _floats(blob: bytes) -> array[float]:
    """A stored vector as numbers, whatever the byte order of this machine."""
    a: array[float] = array("f")
    a.frombytes(blob)
    if sys.byteorder == "big":
        a.byteswap()
    return a


def provider(con: sqlite3.Connection, model: str, embed: Embed) -> Provider:
    """The index's SemanticProvider over the stored rows: (id, cosine) for each
    doc with a fresh row, nothing for the rest; the query is embedded only
    when there is something to score."""

    def score(query: str, docs: list[tuple[str, str]]) -> list[tuple[str, float]]:
        """The cosine of `query` with each doc that has a fresh row."""
        rows: dict[str, tuple[str, bytes]] = {
            r[0]: (r[1], r[2])
            for r in con.execute(
                "SELECT id, text_hash, v FROM vectors WHERE model = ?", (model,)
            ).fetchall()
        }
        fresh: list[tuple[str, bytes]] = [
            (eid, rows[eid][1])
            for eid, text in docs
            if eid in rows and rows[eid][0] == _hash(text)
        ]
        if not fresh:
            return []
        q: array[float] = _floats(embed([query], True)[0])
        # ponytail: a Python dot product (20 ms for 1653 x 768 on 3.15); numpy
        # from load()'s embedder if a ledger grows past ~50k entries
        return [(eid, sum(map(operator.mul, q, _floats(v)))) for eid, v in fresh]

    return score

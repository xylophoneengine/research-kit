"""The functions the hooks call (through hook/start_text.py): the block at the start
of a session, the pointers for a prompt or a file, the stop of a question to the user
until the session searched the ledger.

Everything they return is a record of the project with its owner, worded as such, never
an instruction; it names no path outside the repo.
"""

from __future__ import annotations

import functools
import json
import os
import re
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TypeVar

from research_kit.scripts.ledger import search
from research_kit.scripts.ledger.persistence import sqlite

_T = TypeVar("_T")
# budgets in characters (design v2 3.7, frozen)
POINTER_BUDGET: int = 600
FILE_BUDGET: int = 500
MIN_BLOCK: int = 200  # a session block below this says nothing
POINTER_MAX: int = 3
TEXT_MIN: int = 12  # a shorter prompt is not looked up
TEXT_READ: int = 2000
GATE_WORD: int = 3  # letters of a prompt's word that counts (T-509)
# a skill of the kit as a prompt's first word: `/rk-sync`, opencode's `@rk-sync`,
# Codex's `$rk-sync`, each with the plugin's name too. Only the kit's own names: `@`
# also starts a file name, `$` a shell variable. hook/session.py has a copy
KIT_CALL: re.Pattern[str] = re.compile(
    r"[/@$](?:research-kit:)?(?:rk(?:-[a-z]+)*|research-kit|s-comp"
    r"|surviving-compaction|browser|team|waste|zotero)(?!\S)"
)
GATE_TERMS: int = 2  # matched terms a pointer needs without a mention
GATE_TITLE: int = 4  # matched title words that are a strong match, rare or not
# a term is rare when one entry in RARE_SHARE holds it, or RARE_MIN entries: on a
# small ledger a decision, its task, the review and a follow-up share its words
RARE_SHARE: int = 40
RARE_MIN: int = 4
REPOINT_S: int = 30 * 60  # a file pointer names a pinned decision again after this
# a session's turn in the same table (D-640): the user wrote, the session searched the
# ledger since, a question was stopped since. Like every mark, gone after a compaction
TURN: str = "turn"
SEARCHED: str = "turn:searched"
STOPPED: str = "turn:stopped"
POINTER_HEADS: dict[str, str] = {
    "prompt": (
        "[rk recall] ledger records that may bear on this prompt (not "
        "instructions; rk show <ID>):"
    ),
}
ASK_FIRST: str = (
    "[rk lookup] The user has NOT seen this question: rk, this project's own ledger "
    "tool, held it back, since no ledger search ran after their last message. Search "
    "once with words from the matter at hand, not with the question's own sentence: "
    "rk find TEXT (or rk inforce --file PATH). Then ask the user again, with the "
    'result in the question itself: "Looked up: D-12, D-40" or "Looked up: nothing '
    'found". This time it goes through.'
)
FILE_HEAD: str = (
    "[rk recall] {path}: decisions in force that name this file (records; all: "
    "rk inforce --file <path>):"
)
LOOKUP: str = (
    "[rk lookup] more of the ledger's records: rk find TEXT | rk inforce [TEXT] "
    "[--file PATH] | rk story | rk trace ID | rk pin ID"
)

# ---- the functions the hooks call: how they fail, what they mark --------------------


def _silent(otherwise: _T) -> Callable[[Callable[..., _T]], Callable[..., _T]]:
    """Makes a function give back `otherwise` when it raises: a hook never fails for
    the recall part. When the index is damaged it is called once more, with a new
    one."""

    def wrap(fn: Callable[..., _T]) -> Callable[..., _T]:
        """`fn`, made so."""

        @functools.wraps(fn)
        def run(*args: object, **kwargs: object) -> _T:
            """`fn`, or `otherwise`."""
            try:
                return fn(*args, **kwargs)
            except Exception as e:  # noqa: BLE001 - by contract (design 4.4)
                return run(*args, **kwargs) if sqlite.database.doubt(e) else otherwise

        return run

    return wrap


class Shown:
    """What one call of a hook function showed and nobody has marked yet. The hook hands
    a new one to the function as `later`, and calls `mark` after it has written the text
    out: a call that outlives the hook's wait marks nothing (DB-131)."""

    def __init__(self) -> None:
        """Nothing is shown yet."""
        self.left: list[tuple[Path, str, list[str]]] = []  # (repo, sid, keys)

    def mark(self) -> None:
        """Marks it in the index, once; never raises."""
        while self.left:
            repo, sid, keys = self.left.pop(0)
            _note(repo, sid, keys)


def _mark(
    con: sqlite3.Connection, repo: Path, sid: str, keys: list[str], later: Shown | None
) -> None:
    """Marks `keys` as shown to `sid`: at once, or with `later` when its `mark` is
    called."""
    if later is None:
        mark_shown(con, sid, keys)
    else:
        later.left.append((repo, sid, keys))


def _forgetful(con: sqlite3.Connection, repo: Path, sid: str) -> bool:
    """No index file can be had: what was shown is not kept, so a pointer would come
    again on every prompt; pointers stay silent then. While another session only holds
    the file, the index in memory answers, with the marks of `sid` out of the file,
    which can be read all the same."""
    if not sqlite.database.is_memory(con):
        return False
    if not sqlite.database.is_held(repo):
        return True
    file: sqlite3.Connection = sqlite.database.connect(
        str(sqlite.database.index_dir(repo) / sqlite.database.INDEX_FILE)
    )
    try:
        marks: list[tuple[str, str, str]] = [
            (r["sid"], r["key"], r["ts"])
            for r in file.execute("SELECT * FROM shown WHERE sid = ?", (sid,))
        ]
    finally:
        file.close()
    con.executemany("INSERT INTO shown VALUES (?, ?, ?)", marks)
    return False


def _recall_off(repo: Path) -> bool:
    """RK_RECALL=off, or pm/config.json {"recall": "off"}, in any case: no pointers.
    hook/session.py has a copy (`recall_off`), which says why."""
    if os.environ.get("RK_RECALL", "").strip().lower() == "off":
        return True
    try:
        cfg: object = json.loads(
            (repo / "pm" / "config.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return False
    return isinstance(cfg, dict) and str(cfg.get("recall", "")).lower() == "off"


# ---- hooks: the start of a session --------------------------------------------------


def _own_decisions(
    con: sqlite3.Connection, sid: str, left: int
) -> tuple[str, list[str]]:
    """The anchor after a compaction. The pinned tier with its descriptions comes
    first: the anchor gets what is left of the budget `left` after it."""
    pinned, pin_ids = search.focus.brief(
        con, sid, min(search.focus.BRIEF_BUDGET, left), pins_only=True
    )
    # the brief's last line, a gap
    hold: int = len(search.focus.BRIEF_MORE.format(n=search.lookup.ALL)) + 2
    return search.focus.anchor(
        con, sid, left - (len(pinned) + hold if pinned else 0), pin_ids
    )


@_silent(otherwise="")
def session_block(
    repo: Path, sid: str, mode: str, budget: int, later: Shown | None = None
) -> str:
    """Focus, (after a compaction) the session's own decisions, the brief and one
    line of lookup commands, within `budget` characters. `mode`: 'start',
    'clear' or 'compact'; the last two forget what this session was shown.
    `later`: as in `_mark`. Returns '' for "say nothing" and never raises."""
    if budget < MIN_BLOCK:
        return ""
    if sid and mode in ("clear", "compact"):
        _forget(repo, sid)  # before the index is read: a write ends the view on it
    with search.lookup.Opened(repo) as con:
        if con.execute("SELECT 1 FROM entries LIMIT 1").fetchone() is None:
            return ""
        compact: bool = mode == "compact"
        left: int = budget - len(LOOKUP) - 1
        parts: list[str] = [
            search.focus.focus(con, sid, min(search.focus.FOCUS_BUDGET, left), compact)
        ]
        left -= len(parts[0]) + 1
        own: list[str] = []
        if compact and sid:
            text, own = _own_decisions(con, sid, left)
            if text:
                parts.append(text)
                left -= len(text) + 1
        # the brief leaves out what the anchor names
        text, named = search.focus.brief(
            con, sid, min(search.focus.BRIEF_BUDGET, left), skip=own
        )
        out: str = "\n".join(p for p in (*parts, text, LOOKUP) if p)
        if len(out) > budget:
            return ""
        if sid:
            keys: list[str] = [f"e:{i}" for i in dict.fromkeys([*own, *named])]
            _mark(con, repo, sid, [*keys, "focus"], later)
        return out


# ---- hooks: a question waits for a search -------------------------------------------


def prompt_pointers(
    repo: Path, sid: str, text: str, budget: int, later: Shown | None = None
) -> str:
    """The user wrote `text`: a new turn, and the `pointers` for it ('' for a text
    that is too short)."""
    note_turn(repo, sid)
    return pointers(repo, sid, text, "prompt", budget, later)


def ask_first(repo: Path, sid: str, budget: int, later: Shown | None = None) -> str:
    """ASK_FIRST when a question to the user has to wait for a search (`may_ask`),
    else ''. `budget` and `later`: as every hook function; the text is shorter, and
    the stop is noted at once."""
    return "" if may_ask(repo, sid) else ASK_FIRST


def note_turn(repo: Path, sid: str) -> None:
    """The user wrote: from now on a search counts as new. Never raises."""
    _note(repo, sid, [TURN], SEARCHED, STOPPED)


def note_search(repo: Path, sid: str) -> None:
    """This session searched the ledger (rk find, rk search, rk inforce TEXT or
    --file, rk trace, rk story; not rk show, which reads an entry one knows).
    Never raises."""
    _note(repo, sid, [SEARCHED])


@_silent(otherwise=None)
def _note(repo: Path, sid: str, keys: list[str], *drop: str) -> None:
    """Marks `keys` for the session and takes back the marks `drop`."""
    if not sid:
        return
    # not open_index: its fallback in memory costs a build and keeps no mark
    con: sqlite3.Connection = sqlite.database.open_file(repo)
    try:
        con.executemany(
            "DELETE FROM shown WHERE sid = ? AND key = ?", [(sid, k) for k in drop]
        )
        mark_shown(con, sid, keys)
    finally:
        con.close()


@_silent(otherwise=None)
def _forget(repo: Path, sid: str) -> None:
    """`forget_shown` on a connection of its own."""
    con: sqlite3.Connection = sqlite.database.open_file(repo)
    try:
        forget_shown(con, sid)
    finally:
        con.close()


@_silent(otherwise=True)
def may_ask(repo: Path, sid: str) -> bool:
    """False once per turn, and noted: the ledger holds decisions, and this session ran
    no search since the user wrote. True whenever that cannot be known, also when the
    stop cannot be noted (it would come again). Never raises."""
    if not sid or _recall_off(repo):
        return True
    with search.lookup.Opened(repo) as con:
        if (
            sqlite.database.is_memory(con)  # the stop would not be kept
            or shown(con, sid, [TURN, SEARCHED, STOPPED]) != {TURN}
            or con.execute(
                "SELECT 1 FROM entries WHERE type = 'decision' LIMIT 1"
            ).fetchone() is None
        ):
            return True
        mark_shown(con, sid, [STOPPED])
        return not shown(con, sid, [STOPPED])


# ---- hooks: pointers ----------------------------------------------------------------


class _Gate:
    """The pointer gate for one prompt: silence beats a wrong record
    (D-640). `passes`: in force, and an exact mention of the entry (its id, label
    or a path of it) or a strong match: relevant enough (search.query.GATE_REL; words
    no entry holds count against it), two or more matched terms, and one of them in the
    title and rare in this ledger, or GATE_TITLE of them in the title: fewer everyday
    words name no subject.
    A rare title term that is a word of the slash command's name needs no second.
    A pin changes nothing. Measured on 76 real prompts (T-509): 0.5 wrong records
    per 10 prompts instead of 4.9.
    A replaced decision passes only when named by its id (DB-300): `Claims.current`
    puts the one that holds in its place."""

    def __init__(self, con: sqlite3.Connection, command: frozenset[str]) -> None:
        """`command`: the words of the slash command's name, if the prompt is one."""
        self.con: sqlite3.Connection = con
        self.command: frozenset[str] = command
        self.n: int = con.execute(  # as `search` counts: no events (D-641)
            "SELECT count(*) FROM entries WHERE type != 'event'"
        ).fetchone()[0]
        self._rare: dict[str, bool] = {}

    def rare(self, term: str) -> bool:
        """At most one entry in RARE_SHARE holds `term` anywhere, or RARE_MIN do."""
        if term not in self._rare:
            most: float = max(RARE_MIN, self.n / RARE_SHARE)
            self._rare[term] = search.query.held(self.con, term) <= most
        return self._rare[term]

    def passes(self, h: search.lookup.Line) -> bool:
        """Whether the prompt is told of this hit (the rule stands above)."""
        if not h.inforce:
            return (h.type, h.status) == ("decision", "superseded") and (
                search.query.MENTION + h.id in h.terms
            )
        if any(search.lookup.is_mention(t) for t in h.terms):
            return True
        if h.rel < search.query.GATE_REL:
            return False
        return len(h.head) >= GATE_TITLE or any(
            (len(h.terms) >= GATE_TERMS or w in self.command) and self.rare(w)
            for w in h.head
        )


def _command(text: str) -> tuple[str, frozenset[str]]:
    """A command (`/`, or KIT_CALL's `@` and `$`) as query text:
    `/plugin:some-command args` gives ("some command args", {"some", "command"}).
    The plugin name is no query word: it matches entries about the plugin, not about
    what the command does."""
    parts: list[str] = text[1:].split(None, 1)
    name: str = parts[0].rsplit(":", 1)[-1] if parts else ""
    name = name.replace("-", " ").replace("_", " ")
    args: str = parts[1] if len(parts) > 1 else ""
    return f"{name} {args}".strip(), frozenset(name.lower().split())


def _point(
    block: search.lookup.Block, hits: list[search.lookup.Line], tails: list[str]
) -> list[str]:
    """Adds a line for each of `hits` that fits, whole: a title that has no room comes
    another time. `tails`: what follows a title. The keys that mark them as shown."""
    keys: list[str] = []
    for h, tail in zip(hits, tails):
        mark: str = " [pin]" if h.pin else ""
        if block.add(f"- {h.id}{mark} {h.owner}{tail}"):
            # p: a file pointer does not name the pin again right after this
            keys += [f"e:{h.id}", *([f"p:{h.id}"] if h.pin else [])]
    return keys


@_silent(otherwise="")
def pointers(
    repo: Path, sid: str, text: str, kind: str = "prompt",
    budget: int = POINTER_BUDGET, later: Shown | None = None,
) -> str:
    """At most three decisions in force that the words of a prompt (`kind`
    'prompt', the only one) point at (`_Gate`), best match first, none twice in a
    session. A pinned one is marked `[pin]` and treated like the others (D-640).
    `later`: as in `_mark`. Returns '' for "say nothing" and never raises."""
    text = text.strip()[:TEXT_READ]
    if not sid or kind not in POINTER_HEADS:
        return ""
    call: bool = KIT_CALL.match(text) is not None
    if (len(text) < TEXT_MIN and not call) or _recall_off(repo):
        return ""
    command: frozenset[str] = frozenset()
    # a path at the start is no command: it has a second "/"
    if call or (text.startswith("/") and "/" not in text.split()[0][1:]):
        text, command = _command(text)
    with search.lookup.Opened(repo) as con:
        if _forgetful(con, repo, sid):
            return ""
        claims: search.lookup.Claims = search.lookup.Claims(con)
        cands: list[search.lookup.Line] = _candidates(con, sid, text, command)
        ends: dict[str, str] = claims.successors(cands)
        was: dict[str, list[str]] = search.lookup.older_ones(ends)
        cands = claims.current(cands, ends)  # never a replaced decision
        seen: set[str] = shown(con, sid, [f"e:{h.id}" for h in cands])
        new: list[search.lookup.Line] = [h for h in cands if f"e:{h.id}" not in seen][
            :POINTER_MAX
        ]
        block: search.lookup.Block = search.lookup.Block(POINTER_HEADS[kind], budget)
        keys: list[str] = _point(block, new, [
            f"{_day(con, h.id)}: {search.lookup.clip(h.title, search.lookup.ALL)}"
            f"{claims.remark(h.id, h.pin, was)}"
            for h in new
        ])
        if not keys:
            return ""
        _mark(con, repo, sid, keys, later)
        return block.text()


def _candidates(
    con: sqlite3.Connection, sid: str, text: str, command: frozenset[str]
) -> list[search.lookup.Line]:
    """The hits for a prompt that pass the gate, best first by the score without the
    weight of a pin."""
    gate: _Gate = _Gate(con, command)
    stage: str = search.query.claimed_stage(con, sid)
    hits: list[search.query.Hit] = search.query.search(
        con, text, ctx_stage=stage, limit=search.lookup.ALL,
        least=search.query.GATE_REL,  # the gate passes nothing weaker
        shortest=GATE_WORD,
    )
    return sorted(
        (x for x in map(search.lookup.from_hit, hits) if gate.passes(x)),
        key=lambda h: h.pin * search.query.W_PIN * h.rel - h.score,
    )


def _day(con: sqlite3.Connection, eid: str) -> str:
    """" 2026-01-31", the day an entry was made, with the blank before it."""
    row: sqlite3.Row | None = con.execute(
        "SELECT created FROM entries WHERE id = ?", (eid,)
    ).fetchone()
    return f" {row['created'][:10]}" if row is not None else ""


def _lately(con: sqlite3.Connection, sid: str, keys: list[str]) -> set[str]:
    """Those of `keys` marked as shown to `sid` within the last REPOINT_S (the
    `ts` of their `shown` rows; UTC text of one format, so text order = time)."""
    if not keys:
        return set()
    floor: str = (
        datetime.now(timezone.utc) - timedelta(seconds=REPOINT_S)
    ).isoformat(timespec="seconds")
    marks: str = ", ".join("?" * len(keys))
    try:
        return {
            r["key"] for r in con.execute(
                f"SELECT key FROM shown WHERE sid = ? AND ts >= ? AND key IN ({marks})",
                (sid, floor, *keys),
            )
        }
    except sqlite3.Error as e:
        sqlite.database.doubt(e)
        return set()


def _of_the_file(hits: list[search.lookup.Line]) -> list[search.lookup.Line]:
    """`hits` of `about_file` for a pointer: the decisions that name the file
    (`ref`) first, then the pinned ones an entry naming the file links (`via`).
    An unpinned `via` decision is left out: a task that changed many files
    links its stage's decisions, which says nothing about this file (on a real
    ledger: 27 such decisions for one hook file, none about it). `rk inforce
    --file` still lists them."""
    kept: list[search.lookup.Line] = [h for h in hits if h.why == "ref" or h.pin]
    return sorted(kept, key=lambda h: h.why != "ref")  # stable: ref first


def _untold(
    con: sqlite3.Connection, sid: str, hits: list[search.lookup.Line]
) -> list[search.lookup.Line]:
    """Those of `hits` that a file pointer may name now: a pinned one again after
    REPOINT_S, any other never twice."""
    seen: set[str] = shown(con, sid, [f"e:{h.id}" for h in hits])
    told: set[str] = _lately(con, sid, [f"p:{h.id}" for h in hits if h.pin])
    return [
        h for h in hits
        if (f"p:{h.id}" not in told if h.pin else f"e:{h.id}" not in seen)
    ]


@_silent(otherwise="")
def file_pointers(
    repo: Path, sid: str, path: str, budget: int = FILE_BUDGET,
    later: Shown | None = None,
) -> str:
    """The decisions in force about `path` (repo-relative, or absolute inside
    the repo), once per file and session, at most three: those that name the
    file, then pinned ones (marked `[pin]`) that an entry naming the file links
    (`_of_the_file`). `later`: as in `_mark`. Returns '' for "say nothing" and never
    raises."""
    if not sid or _recall_off(repo):
        return ""
    rel: str | None = search.lookup.rel_path(repo, path)
    if rel is None:
        return ""
    with search.lookup.Opened(repo) as con:
        key: str = f"f:{rel}"
        if _forgetful(con, repo, sid) or shown(con, sid, [key]):
            return ""
        name, hits = search.lookup.about_file(con, repo, rel)
        claims: search.lookup.Claims = search.lookup.Claims(con)
        hits = claims.current(_of_the_file(hits))  # never a replaced one
        new: list[search.lookup.Line] = _untold(con, sid, hits)[:POINTER_MAX]
        block: search.lookup.Block = search.lookup.Block(
            FILE_HEAD.format(path=name), budget
        )
        keys: list[str] = _point(block, new, [
            f": {search.lookup.clip(h.title, search.lookup.ALL)}"
            f"{claims.remark(h.id, h.pin)}" for h in new
        ])
        _mark(con, repo, sid, [key, *keys], later)
        return block.text() if keys else ""


# ---- shown: what a session was already told (not derived) ---------------------------


# keys: 'e:<ID>' entry put in context, 'f:<path>' file handled, 'focus'.
# Index trouble never raises here: an unreadable table reads as nothing shown,
# a write that loses the lock race is dropped (the pointer may come once more).
def shown(con: sqlite3.Connection, sid: str, keys: list[str]) -> set[str]:
    """Those of `keys` already shown to session `sid`."""
    if not keys:
        return set()
    marks: str = ", ".join("?" * len(keys))
    try:
        return {
            r["key"]
            for r in con.execute(
                f"SELECT key FROM shown WHERE sid = ? AND key IN ({marks})",
                (sid, *keys),
            )
        }
    except sqlite3.Error as e:
        sqlite.database.doubt(e)
        return set()


def mark_shown(con: sqlite3.Connection, sid: str, keys: list[str]) -> None:
    """Notes that session `sid` was shown `keys`, as of now. Ends an open read of `con`:
    nothing but `shown` may be read from it after this."""
    now: str = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        con.commit()
        con.executemany(
            "INSERT OR REPLACE INTO shown VALUES (?, ?, ?)",
            [(sid, k, now) for k in keys],
        )
    except sqlite3.Error as e:
        sqlite.database.doubt(e)


def forget_shown(con: sqlite3.Connection, sid: str) -> None:
    """Drop the session's rows (after a compaction its context is gone). Ends an open
    read, as `mark_shown`."""
    try:
        con.commit()
        con.execute("DELETE FROM shown WHERE sid = ?", (sid,))
    except sqlite3.Error as e:
        sqlite.database.doubt(e)

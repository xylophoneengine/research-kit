"""rk trace: the way from one entry, commit or file to its reasons and results.

`trace` gives the answer as data, for the viewer too: a root, its `head` and the
`nodes` around it. `render_trace` prints it. A `_Graph` holds the entries with their
links, a `_Walk` what was reached from one root.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import (
    arguments,
    core,
    git,
    persistence,
    project,
    search,
)
from research_kit.scripts.ledger import (
    trace as trace_pkg,
)
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import sqlite

HUB: int = 12  # a node linked from or to more entries is listed, not walked through
TRACE_NODES: int = 30
TRACE_LINES: int = 40
TRACE_PER_PARENT: int = 3  # nodes shown under one parent from the second step on
COMMIT_RE: re.Pattern[str] = re.compile(r"^[0-9a-fA-F]{7,40}$")

# up: why an entry exists; down: what came of it. Label by the neighbour's type; the
# pairs with a label of their own stand in `_label`
UP_LABELS: dict[str, str] = {
    "deferred": "BECAUSE OF", "debt": "BECAUSE OF", "decision": "RULED BY",
    "task": "FOLLOWS",
}
DOWN_LABELS: dict[str, str] = {
    "task": "BUILT BY", "debt": "RAISED", "deferred": "RAISED",
    "decision": "DECIDED AFTER",
}
GUESSED: str = "?"  # ends a label that no record confirms
GUESS_NOTE: str = (
    '"?": guessed from the link, the date, a title or an owner; the ledger does not '
    "record it")

# they tell the order in time, which is recorded: never a guess
ORDER_LABELS: tuple[str, ...] = ("FOLLOWS", "EARLIER", "THEN", "LATER")
DOWN_ORDER: tuple[str, ...] = (
    "BUILT BY", "WORK", "RESTS ON IT", "BUILT BY?", "WORK?", "CHECKED BY?", "REVIEW?",
    "LINKED", "THEN", "RAISED", "DECIDED AFTER")

# how an entry names a path, by the kind of its row in the index
PATH_LABELS: dict[str, str] = {
    "file": "CHANGED BY", "old": "RENAMED BY", "ref": "NAMED BY"}

# nothing is built or checked by a task that is not finished: its heading in the text
UNFINISHED_HEADS: dict[str, str] = {
    "BUILT BY": "WORK", "BUILT BY?": "WORK?", "CHECKED BY?": "REVIEW?"}
CHECKS_MAX: int = 3  # reviews named for a task, newest first
FINISHED: tuple[str, ...] = ("done", "staged")  # built; a missing check is said
NO_COMMIT: str = "no commit linked"  # of a finished entry
NOTHING_YET: str = "nothing linked after it yet"  # of one that goes on
# in a file's name: "critic_review_x.md", "peer-reviewed.md", not "preview.png"
REVIEW_RE: re.Pattern[str] = re.compile(r"(?<!p)review", re.IGNORECASE)

# the tasks a title names: "T-6", "T-2..T-4", "T-120 to T-126", "T-309-T-316"
NAMED_RE: re.Pattern[str] = re.compile(
    r"\bT-(\d+)(?:(?:\s*\.\.\s*(?:T-)?|\s+to\s+T-|\s*-\s*T-)(\d+))?")


# ---- reviews and holders ------------------------------------------------------------
def _named(title: str) -> set[str]:
    """The ids of the tasks that `title` names; of a range over 50 only its ends."""
    out: set[str] = set()
    for m in NAMED_RE.finditer(title):
        a, b = int(m[1]), int(m[2] or m[1])
        out |= {f"T-{k}" for k in (range(a, b + 1) if 0 < b - a <= 50 else (a, b))}
    return out


def _critic(owner: str) -> str:
    """`owner` if it names who looked: a review of the lead or the user's is mostly
    only kept by them."""
    is_critic: bool = owner == "critic" or bool(
        entry_types.status.CHECKER_RE.match(owner)
    )
    return owner if is_critic else ""


def _holders(repo: Path) -> dict[str, list[str]]:
    """Who held each entry from its first start on, in order, each once. The index
    keeps no owners, so this reads the ledger."""
    out: dict[str, list[str]] = {}
    owner: dict[str, str] = {}
    for _, ev in persistence.reading.read_events(repo):
        eid: str = str(ev["id"])
        f: object = ev["f"]
        if not isinstance(f, dict):
            continue
        if "owner" in f:
            owner[eid] = str(f["owner"])
        if f.get("status") == "running":
            out.setdefault(eid, [])
        if eid in out and owner.get(eid) and owner[eid] not in out[eid]:
            out[eid].append(owner[eid])
    return out


# ---- the entries and their links ----------------------------------------------------
class _Graph:
    """The entries of the index and the links between them, both ways."""

    def __init__(self, con: sqlite3.Connection, repo: Path | None) -> None:
        """Reads the index; with `repo` also who held each entry, from the ledger."""
        self.con: sqlite3.Connection = con
        self.ents: core.entry.State = trace_pkg.data.entries(con)
        self.holders: dict[str, list[str]] = {} if repo is None else _holders(repo)
        self.nbr: dict[str, set[str]] = {i: set() for i in self.ents}
        self.named_in: dict[str, set[str]] = {}  # task -> the reviews that name it
        for e in self.ents.values():
            self._link(e)

    def _link(self, e: core.entry.Entry) -> None:
        """Notes the links of `e`, what it repairs and rests on among them, and as
        `named_in` the tasks that a review names in its title. A link that only records
        a supersede is none: the chain is shown inline."""
        for dst in (
            *e.links,
            *entry_types.status.fixes(e),
            *entry_types.basis.rests_on(e),
        ):
            if dst in self.ents and dst not in (e.id, e.extra.get("supersedes")):
                self.nbr[e.id].add(dst)
                self.nbr[dst].add(e.id)
        for t in _named(e.title) - {e.id} if entry_types.status.is_review(e) else ():
            self.named_in.setdefault(t, set()).add(e.id)

    def age(self, eid: str) -> int:
        """The place of entry `eid` in the ledger: its first line."""
        return self.ents[eid].lines[0]

    def by_age(self, ids: set[str]) -> list[str]:
        """`ids` in the order in which the entries were logged, but replaced decisions
        after all that still counts."""
        return sorted(ids, key=self.rank)

    def rank(self, eid: str) -> tuple[bool, int]:
        """The place of `eid` among its siblings (`by_age`)."""
        return self.ents[eid].status == "superseded", self.age(eid)

    def _onward(self, p: str, root: str, older: bool) -> set[str]:
        """The neighbours of `p` one step further on a way from `root` on which every
        step is older, or every step newer; none through a hub."""
        if p != root and len(self.nbr[p]) > HUB:
            return set()
        return {n for n in self.nbr[p] if (self.age(n) < self.age(p)) == older}

    def reach(self, root: str) -> set[str]:
        """`root` and every entry that `way` finds a way to."""
        out: set[str] = {root}
        for older in (True, False):
            front: set[str] = {root}
            while front:
                front = {n for p in front for n in self._onward(p, root, older)} - out
                out |= front
        return out

    def way(self, root: str, to: str, drawn: set[str]) -> list[str]:
        """The shortest way from `root` to `to` (D-712) without the root, [] if there
        is none; of several the one that is partly `drawn` already."""
        older: bool = self.age(to) < self.age(root)
        before: dict[str, str] = {root: ""}  # entry: the step that led to it
        front: list[str] = [root]
        while front and to not in before:
            found: list[str] = []
            for p in front:
                for n in self._onward(p, root, older) - before.keys():
                    before[n] = p
                    found.append(n)
            front = sorted(found, key=lambda n: (n not in drawn, self.age(n)))
        path: list[str] = []
        while to != root and to in before:
            path.insert(0, to)
            to = before[to]
        return path

    def _reviews(
        self, e: core.entry.Entry, wanted: tuple[str, ...]
    ) -> list[trace_pkg.shapes.Check]:
        """The reviews of task `e` with a status of `wanted`, newest first: those
        written after it that are linked with it in either direction or name it in
        their title (only looked at, so a hub has them too)."""
        near: list[str] = self.by_age(self.nbr[e.id] | self.named_in.get(e.id, set()))
        return [
            {"id": r.id, "owner": r.owner, "status": r.status, "by": _critic(r.owner)}
            for r in (self.ents[i] for i in reversed(near))
            if entry_types.status.is_review(r) and self.age(r.id) > self.age(e.id)
            and r.status in wanted
        ]

    def built(self, eid: str) -> trace_pkg.shapes.Proof:
        """Who built task `eid` and how we know it works (T-561), {} for any other
        entry: `checks` its finished reviews (`checks_more`: how many more), `pending`
        the open and running ones. `by` of a review is the critic, "" for another
        owner. `checked` = the task's own --checked text; `review` = it is a review
        itself (then only that is said of it)."""
        e: core.entry.Entry = self.ents[eid]
        if e.type != "task":
            return {}
        checks: list[trace_pkg.shapes.Check] = self._reviews(e, FINISHED)
        text: str = entry_types.status.proof(e)
        none: tuple[str, ...] = (
            ledger.constants.NOT_CHECKED, ledger.constants.NOT_RECORDED)
        review: bool = entry_types.status.is_review(e)
        return {
            "built": ", ".join(self.holders.get(eid) or filter(None, [e.owner])),
            "checks": checks[:CHECKS_MAX],
            "checks_more": max(0, len(checks) - CHECKS_MAX),
            "pending": self._reviews(e, ("open", "running"))[:CHECKS_MAX],
            "checked": "" if text in none else text,
            "review": review,
            **({"by": _critic(e.owner)} if review else {}),
        }

    def marked(self, eid: str) -> trace_pkg.shapes.Marked:
        """Whether entry `eid` rests on a decision that no longer counts."""
        words: str = entry_types.basis.mark(self.ents, self.ents[eid])
        return {"check_again": words} if words else {}

    def stage_note(self, e: core.entry.Entry) -> trace_pkg.shapes.StageNote:
        """The stage of `e` with its status and, once it has ended, the day of that."""
        st: core.entry.Entry | None = self.ents.get(e.stage) if e.stage else None
        if st is None:
            return {"id": "", "status": "", "closed": ""}
        mem: list[core.entry.Entry] = [
            m for m in self.ents.values() if m.stage == st.id]
        end: str = trace_pkg.data.span(st, trace_pkg.data.log(self.con, st.id), mem)[1]
        return {"id": st.id, "status": st.status, "closed": end}


# ---- the walk -----------------------------------------------------------------------
def _carries_out(task: core.entry.Entry, e: core.entry.Entry) -> bool:
    """Whether the ledger records that `task` does what `e` asks for: the task says that
    it repairs this debt, or this decision names in its `then` the task or a debt that
    the task repairs."""
    debts: list[str] = entry_types.status.fixes(task)
    return e.id in debts or (
        task.type == "task"
        and not {task.id, *debts}.isdisjoint(entry_types.status.then_ids(e)))


def _label(parent: core.entry.Entry, n: core.entry.Entry, older: bool) -> str:
    """What `n` is to `parent`; `older`: it was logged before it. Where the ledger
    records who did the work or what rests on a decision, that counts; how sure any
    other label is says `_certainty`, the same from both ends."""
    if _carries_out(parent, n):
        return "REPAIRS" if n.type == "debt" else UP_LABELS.get(n.type, "EARLIER")
    if _carries_out(n, parent):
        return "BUILT BY"
    if parent.id in entry_types.basis.rests_on(n):
        return "RESTS ON IT"
    if n.id in entry_types.basis.rests_on(parent):  # recorded: never a guess
        return UP_LABELS.get(n.type, "EARLIER")
    certainty: str = _certainty(n, parent) if older else _certainty(parent, n)
    if certainty == "LINKED":
        return certainty
    if older:
        word: str = UP_LABELS.get(n.type, "EARLIER")
    elif entry_types.status.is_review(n):
        word = "CHECKED BY"
    elif n.type == "task" and parent.type == "task":
        word = "THEN"
    else:
        word = DOWN_LABELS.get(n.type, "LATER")
    return word if word in ORDER_LABELS else word + certainty


def _certainty(first: core.entry.Entry, later: core.entry.Entry) -> str:
    """How sure the link of two entries is, neither of which the ledger records as the
    work on the other: "LINKED", a mere link, for a task beside a debt or a decision
    that says what carries it out; GUESSED for any other later task, a review among
    them; "" where rk has no field that could say more than the link."""
    if later.type != "task":
        return ""
    if entry_types.status.is_review(later):  # known by its title or owner only
        return GUESSED
    beside: bool = first.type == "debt" or bool(first.extra.get("then"))
    return "LINKED" if beside else GUESSED


def _tnode(
    e: core.entry.Entry, depth: int, side: str, label: str, parent: str
) -> trace_pkg.shapes.Node:
    """Entry `e` as a node; `more`: how many under it no card shows."""
    out: trace_pkg.shapes.Node = {
        **trace_pkg.data.brief(e),
        "depth": depth,
        "side": side,
        "label": label,
        "parent": parent,
        "pin": trace_pkg.data.pinned(e),
        "more": 0,
        "date": trace_pkg.data.day_of(e.created),
    }
    if e.status == "superseded":
        out["replaced"] = trace_pkg.data.replacement(e)
    if e.type == "task":
        out["branch"] = e.branch
        out["commits"] = len(e.commits)
        out["files"] = len(e.files)
    return out


class _Walk:
    """What was reached from one root: each entry once, and what was left out.

    The walk goes by age alone, so what is recorded of a task and its debt or decision
    hides no entry; it only gives the label and, next to the root, the side."""

    def __init__(
        self, graph: _Graph, seen: set[str], sides: tuple[str, ...] = ("up", "down")
    ) -> None:
        """Nothing is reached yet; `seen`: the entries that never become a node;
        `sides`: those of the root that are wanted."""
        self.graph: _Graph = graph
        self.seen: set[str] = seen
        self.sides: tuple[str, ...] = sides
        self.side: dict[str, str] = {}  # node: its side of the root
        self.nodes: list[trace_pkg.shapes.Node] = []
        self.cut: list[trace_pkg.shapes.Cut] = []
        self.left: dict[str, list[str]] = {}  # node -> what was left out under it
        self.room: int = TRACE_NODES

    def add(self, n: str, parent: str, level: int, side: str) -> None:
        """Entry `n` becomes a node under `parent`, on `side` of the root."""
        e, p = self.graph.ents[n], self.graph.ents[parent]
        older: bool = self._older(n, parent)
        self.seen.add(n)
        self.side[n] = side
        self.nodes.append(_tnode(e, level, side, _label(p, e, older), parent))

    def extend(self, root: str, to: str) -> None:
        """Draws the way to entry `to` from its last card that is there."""
        path: list[str] = self.graph.way(root, to, self.seen)
        level: dict[str, int] = {x["id"]: x["depth"] for x in self.nodes}
        last: int = max((i for i, n in enumerate(path) if n in self.seen), default=-1)
        for i in range(last + 1, len(path)):
            parent: str = path[i - 1] if i else root
            side: str = self.side.get(parent) or self._side(parent, path[i])
            level[path[i]] = level.get(parent, 0) + 1
            self.add(path[i], parent, level[path[i]], side)

    def go(self, root: str, older: bool, depth: int) -> None:
        """Walks `depth` steps from `root`, each to `older` entries or each to newer
        ones."""
        self.room = TRACE_NODES  # each way its own: much above must not hide below
        frontier: list[str] = [root]
        for level in range(1, max(depth, 1) + 1):
            frontier = [n for p in frontier for n in self._step(p, level, older)]

    def _step(self, p: str, level: int, older: bool) -> list[str]:
        """The new nodes one step from `p`; none from a hub that is not the root. A
        neighbour of the root may stand on the other side than its age says, a decision
        above its older task: what lies that way is not walked, but counted."""
        links: int = len(self.graph.nbr[p])
        if level > 1 and links > HUB:
            self.cut.append({"id": p, "why": f"hub: {links} links"})
            return []
        if level == 2 and older != (self.side[p] == "up"):
            self.left[p] = self._beyond(p, not older)
        return self._take(p, self._beyond(p, older), level)

    def _take(self, p: str, found: list[str], level: int) -> list[str]:
        """The entries of `found` that become nodes under `p`: on a side that is wanted
        and as far as there is room."""
        out: list[str] = []
        for n in found:
            side: str = self.side.get(p) or self._side(p, n)
            if side not in self.sides:
                continue
            if level > 1 and len(out) >= TRACE_PER_PARENT:
                break
            if self.room <= 0:
                self.cut.append({"id": n, "why": "node cap", "side": side})
                continue
            self.add(n, p, level, side)
            self.room -= 1
            out.append(n)
        if level > 1:
            self.left[p] = core.entry.union(
                self.left.get(p, []), [n for n in found if n not in out])
        return out

    def _older(self, n: str, p: str) -> bool:
        """Whether entry `n` was logged before `p`."""
        return self.graph.age(n) < self.graph.age(p)

    def _side(self, root: str, n: str) -> str:
        """The side of `root` on which its neighbour `n` stands: older ones up, newer
        ones down, but a debt always above the task that repairs it, which often found
        it, and a decision above the task it names, which often was planned before, and
        above what says that it rests on it."""
        r, e = self.graph.ents[root], self.graph.ents[n]
        if _carries_out(e, r) or root in entry_types.basis.rests_on(e):
            return "down"
        if _carries_out(r, e) or n in entry_types.basis.rests_on(r):
            return "up"
        return "up" if self._older(n, root) else "down"

    def _beyond(self, p: str, older: bool) -> list[str]:
        """The neighbours of `p` not reached yet, the `older` or the newer ones."""
        near: list[str] = self.graph.by_age(self.graph.nbr[p] - self.seen)
        return [i for i in near if self._older(i, p) == older]

    def partners(self, depth: int) -> None:
        """Adds under each debt that was reached from a task that repairs it the other
        tasks that do, unless that is more than `depth` steps away or the debt is a
        hub. They are not walked further: `more` counts what the next step would add."""
        for x in list(self.nodes):
            links: set[str] = self.graph.nbr[x["id"]]
            if x["label"] != "REPAIRS" or x["depth"] >= depth or len(links) > HUB:
                continue
            debt: core.entry.Entry = self.graph.ents[x["id"]]
            tasks: set[str] = {
                i for i in links - self.seen if _carries_out(self.graph.ents[i], debt)}
            for n in self._take(x["id"], self.graph.by_age(tasks), x["depth"] + 1):
                if x["depth"] + 1 < depth:
                    self.left[n] = self._beyond(n, older=x["side"] == "up")

    def reasons(self, i: str) -> None:
        """Adds the decisions and events that stand above entry `i`, by `_side` (a
        decision may have become an event, D-641)."""
        for n in self.graph.by_age(self.graph.nbr[i] - self.seen):
            if self.graph.ents[n].type not in ("decision", "event"):
                continue
            if self._side(i, n) == "down":
                continue
            if len(self.nodes) >= TRACE_NODES:
                self.cut.append({"id": n, "why": "node cap"})
            else:
                self.add(n, i, 2, "up")

    def result(self, ends: int = 0) -> trace_pkg.shapes.Walked:
        """What every trace ends with; `ends`: open ends only of this depth. `more` is
        counted here: a later card may draw what an earlier one left out (T-713)."""
        drawn: set[str] = {x["id"] for x in self.nodes}
        unfinished: tuple[str, ...] = (*ledger.constants.OPEN_STATUSES, "planned")
        return {
            "nodes": [{
                **x, **self.graph.built(x["id"]), **self.graph.marked(x["id"]),
                "more": sum(n not in drawn for n in self.left.get(x["id"], [])),
            } for x in self.nodes],
            "cut": self.cut,
            "open_ends": [
                x["id"] for x in self.nodes
                if x["status"] in unfinished and ends in (0, x["depth"])
            ],
        }


# ---- the three kinds of root --------------------------------------------------------
def trace(
    con: sqlite3.Connection, root: str, depth: int = 2, side: str = "both",
    repo: Path | None = None, ways: list[str] | None = None,
) -> trace_pkg.shapes.Trace:
    """The lineage of an entry (`root` anything that `rk show` takes), of a file (`root`
    a repo path) or, with `repo`, of a commit (`root` 7 to 40 hex digits that neither
    name an entry nor are a path in the index).

    Entry: `up` = what it links to and came from, `down` = what links to it, each
    side walked `depth` steps in time order (a neighbour created before the root is
    upstream of it, after is downstream; a debt is upstream of the tasks that repair
    it and a decision of those its `then` names or that rest on it, whatever their age);
    under a debt that a task repairs the other tasks that do; the supersede chain
    inline; stages are never walked.
    Path: the entries that name the file (changed it, renamed it or cite it), newest
    first, each with the decisions and events behind it. Commit: the entries that hold
    it or that its message names (`git.commits.of_commit`), each with its own lineage of
    one step in `entries`. Caps: TRACE_NODES nodes, for an entry in each direction; a
    node with more than HUB links is listed but not walked through (`cut`). With `ways`
    (the viewer) an entry's trace also draws the way to each of them and names in
    `reach` all entries that have one. Raises KeyError for an id that is not in the
    ledger and a hash that git does not know, LedgerError for a name that several
    entries have."""
    graph: _Graph = _Graph(con, repo)
    eid: str = _entry_named(con, root)
    if eid:
        return _trace_entry(graph, eid, depth, side, ways)
    if ledger.constants.ID_RE.match(root):
        raise KeyError(root)
    if repo is None or not COMMIT_RE.match(root) or con.execute(
        "SELECT 1 FROM files WHERE path = ?", (root,)
    ).fetchone():
        return _trace_path(graph, root)
    return _trace_commit(graph, repo, root, side)


def _entry_named(con: sqlite3.Connection, ref: str) -> str:
    """The id of the entry that `ref` names, as `rk show` reads it; "" for none."""
    book: core.entry.State = sqlite.book.Book(sqlite.book.Lent(con))
    try:
        return entry_types.naming.resolve(book, ref)
    except ledger.errors.LedgerError:
        if entry_types.naming.matches(book, ref):  # several have that name
            raise
        return ""


def _sentences(text: str, n: int) -> str:
    """The first `n` sentences of a description, on one line."""
    one: str = " ".join(text.split())
    parts: list[str] = re.findall(r".+?[.!?](?:\s|$)|.+$", one)
    return trace_pkg.data.clip(" ".join(p.strip() for p in parts[:n]), 240)


def _came(graph: _Graph, e: core.entry.Entry) -> str:
    """What came of the task or debt `e`: its commits, each once, or that there is none;
    "" for one that was given up."""
    book: sqlite.book.Book = sqlite.book.Book(sqlite.book.Lent(graph.con))
    found: list[str] = []
    for h in (*e.commits, *git.commits.listed_of(graph.ents, book.uid(e.id))):
        if not any(core.change.same_commit(h, x) for x in found):
            found.append(h)
    if found:
        names: str = ", ".join(h[:8] for h in found)
        return f"commit{'s' * (len(found) > 1)} {names}"
    if e.status in FINISHED:
        return NO_COMMIT
    going: bool = e.status in (*ledger.constants.OPEN_STATUSES, "planned")
    return NOTHING_YET if going else ""


def _empty_sides(
    graph: _Graph, e: core.entry.Entry, sides: tuple[str, ...]
) -> trace_pkg.shapes.EmptySides:
    """`came` and `reason` of `e`, for the `sides` that are walked."""
    out: trace_pkg.shapes.EmptySides = {}
    if "down" in sides and e.type in ("task", "debt") and (came := _came(graph, e)):
        out["came"] = came
    if "up" in sides and e.type == "debt":
        files: list[str] = [r.rsplit("/", 1)[-1] for r in e.refs]
        said: list[str] = [f for f in files if REVIEW_RE.search(f)]
        out["reason"] = (
            f"review: {', '.join(said)}" if said else "no review linked")
    return out


def _trace_entry(
    graph: _Graph, root: str, depth: int, side: str, ways: list[str] | None = None
) -> trace_pkg.shapes.EntryTrace:
    """The lineage of entry `root`, to one side or to both."""
    r: core.entry.Entry = graph.ents[root]
    chain: list[str] = entry_types.basis.chain_of(graph.ents, root)
    sides: tuple[str, ...] = ("up", "down") if side == "both" else (side,)
    walk: _Walk = _Walk(graph, {root}, sides)
    walk.go(root, older=True, depth=depth)
    walk.go(root, older=False, depth=depth)
    walk.partners(depth)
    walked: set[str] = set(walk.seen)
    for to in ways or ():
        if to in graph.ents and to not in walk.seen:
            walk.extend(root, to)
    if walk.seen != walked:  # siblings stand in one order, whoever added them
        walk.nodes.sort(key=lambda x: graph.rank(x["id"]))
        walk.cut = [c for c in walk.cut if c["id"] not in walk.seen - walked]
    out: trace_pkg.shapes.EntryTrace = {
        "root": root,
        "kind": "entry",
        "head": {
            **trace_pkg.data.brief(r),
            **graph.built(root),
            **graph.marked(root),
            "pin": trace_pkg.data.pinned(r),
            "created": trace_pkg.data.minute(r.created),
            "desc": _sentences(r.desc, 2),
            "stage": graph.stage_note(r),
            "chain": chain,
            "superseded_by": str(r.extra.get("superseded_by", "")),
            "in_force": chain[-1] if len(chain) > 1 else "",
            **_empty_sides(graph, r, sides),
        },
        **walk.result(),
    }
    if ways is not None:
        out["reach"] = sorted(graph.reach(root))
    return out


def _trace_commit(
    graph: _Graph, repo: Path, h: str, side: str
) -> trace_pkg.shapes.CommitTrace:
    """The entries of commit `h`, each with its lineage; KeyError when git does not know
    it."""
    c: git.commits.Commit | None = git.commits.of_commit(repo, h)
    if c is None:
        raise KeyError(h)
    entries: list[trace_pkg.shapes.EntryTrace] = [
        _trace_entry(graph, i, 1, side) for i in c.tasks]
    for x in entries:  # this commit is a result, though no list in the ledger has it
        if x["head"].get("came") in (NO_COMMIT, NOTHING_YET):
            x["head"]["came"] = f"commit {c.short}"
    return {
        "root": c.short, "kind": "commit",
        "head": {
            "short": c.short, "date": c.date, "subject": c.subject,
            "source": c.source, "why": c.why,
        },
        "entries": entries,
        "nodes": [], "cut": [], "open_ends": [],
    }


def _trace_path(graph: _Graph, path: str) -> trace_pkg.shapes.PathTrace:
    """The entries that name `path`, newest first, with what is behind them."""
    if os.path.isabs(path):  # the index knows the project by its real path
        path = os.path.realpath(path)
    norm: str = search.query.file_key(graph.con, path) or sqlite.transform.norm_path(
        path
    )
    hits: dict[str, str] = _naming(graph, norm)
    walk: _Walk = _Walk(graph, set(hits))
    for i, kind in hits.items():
        if len(walk.nodes) >= TRACE_NODES:
            walk.cut.append({"id": i, "why": "node cap"})
            continue
        walk.nodes.append(_changer(graph.ents[i], norm, PATH_LABELS[kind]))
        walk.reasons(i)
    traced: int = sum(kind != "ref" for kind in hits.values())
    return {
        "root": norm, "kind": "path",
        "head": {"named_by": len(hits), "traced": traced},
        **walk.result(ends=1),
    }


def _naming(graph: _Graph, norm: str) -> dict[str, str]:
    """{id: how it names the path (PATH_LABELS)}, newest first; a change of the file
    goes before the other ways."""
    hits: dict[str, str] = {}
    for eid, kind in graph.con.execute(
        "SELECT id, kind FROM files WHERE path = ?", (norm,)
    ):
        if eid in graph.ents and (eid not in hits or kind == "file"):
            hits[eid] = kind

    def newest(i: str) -> tuple[str, int]:
        """Sorts by the last change, then by the place in the ledger."""
        return graph.ents[i].updated, graph.age(i)

    return {i: hits[i] for i in sorted(hits, key=newest, reverse=True)}


def _changer(e: core.entry.Entry, norm: str, label: str) -> trace_pkg.shapes.Node:
    """Entry `e` as a node of path `norm`, with the lines it added and removed there."""
    mine: list[trace_pkg.shapes.FileChange] = [
        f for f in trace_pkg.data.changes(e) if norm in (f["path"], f["old"])
    ]
    return {
        **_tnode(e, 1, "down", label, ""),
        "add": sum(max(f["add"], 0) for f in mine),  # -1: a binary file
        "del": sum(max(f["del"], 0) for f in mine),
        "commit": mine[0]["commit"] if mine else "",
    }


# ---- text ---------------------------------------------------------------------------
def _tline(n: trace_pkg.shapes.Node) -> str:
    """`T-1 task done (lead) title [pin] [branch, 1 commit, 2 files]`."""
    tail: str = ""
    commits, files = n.get("commits", 0), n.get("files", 0)
    if commits or files:  # only a task has them
        bits: list[str] = [n["branch"]] if n["branch"] else []
        bits += [
            trace_pkg.data.count(k, word)
            for k, word in ((commits, "commit"), (files, "file")) if k
        ]
        tail = f" [{', '.join(bits)}]"
    pin: str = " [pin]" if n["pin"] else ""
    # the heading CHECKED BY? names the review already
    who: str = "" if n["label"] == "CHECKED BY?" else _who(n)
    if "replaced" in n:
        who = f" | {n['replaced']}"
    return (f"{n['id']} {n['type']} {n['status']} ({n['owner'] or '-'}) "
            f"{trace_pkg.data.clip(n['title'], 70)}{pin}{tail}{who}{_mark(n)}")


def _mark(n: trace_pkg.shapes.Traced) -> str:
    """` | check again: D-1 was replaced by D-2`, "" for an entry without a mark."""
    return f" | {n['check_again']}" if "check_again" in n else ""


def _who(n: trace_pkg.shapes.Traced) -> str:
    """` | built by exp33, checked by crit38? (T-539)`, of an unfinished task
    ` | owner: exp33`, of a review ` | reviewed by crit38?`; "" for what is no task. A
    review is known by its title or owner only: GUESSED, unlike the --checked text."""
    if "checks" not in n:
        return ""
    if n["status"] not in FINISHED:
        return f" | owner: {n['owner']}" if n["owner"] else ""
    if n["review"]:
        return (f" | reviewed by {n['by']}" if n["by"] else " | a review") + GUESSED
    bits: list[str] = [f"built by {n['built']}"] if n["built"] else []
    bits.append(_checks(n))
    bits += [f"review {c['status']}: {_review(c)}" for c in n["pending"]]
    return " | " + ", ".join(bits)


def _review(c: trace_pkg.shapes.Check) -> str:
    """`crit2? (T-9)`; of a review that no critic owns only the id, `T-3?`."""
    return f"{c['by']}{GUESSED} ({c['id']})" if c["by"] else c["id"] + GUESSED


def _says_review(n: trace_pkg.shapes.Traced) -> bool:
    """Whether `_who` names a review of `n`, or `n` as one."""
    return "checks" in n and n["status"] in FINISHED and bool(
        n["review"] or n["checks"] or n["pending"])


def _checks(n: trace_pkg.shapes.Traced) -> str:
    """How we know that task `n` works: its reviews, else its own text, else that no
    check is recorded."""
    if not n["checks"]:
        own: str = " ".join(n["checked"].split())
        return (f"checked: {trace_pkg.data.clip(own, 60)}" if n["checked"]
                else "no check recorded")
    said: list[str] = []
    last: str = ""
    for c in n["checks"]:  # "by crit2? (T-9), crit1? (T-8), in T-3?"
        word: str = "by " if c["by"] else "in "
        said.append(_review(c) if word == last else word + _review(c))
        last = word
    more: str = f", + {n['checks_more']} more" if n["checks_more"] else ""
    return "checked " + ", ".join(said) + more


def _heading(n: trace_pkg.shapes.Node) -> str:
    """The word over a node in the text; its label stays the relation."""
    if n["status"] in FINISHED:
        return n["label"]
    return UNFINISHED_HEADS.get(n["label"], n["label"])


class _Tree:
    """Prints the nodes that hang under others; one with several parents only once."""

    def __init__(self, nodes: list[trace_pkg.shapes.Node]) -> None:
        """Nothing is printed yet."""
        self.nodes: list[trace_pkg.shapes.Node] = nodes
        self.printed: set[str] = set()

    def below(self, pid: str, indent: int = 6) -> list[str]:
        """The nodes hanging under `pid`, each deeper step two columns in."""
        pad: str = " " * indent
        out: list[str] = []
        for k in self.nodes:
            if k["parent"] == pid and k["id"] not in self.printed:
                self.printed.add(k["id"])
                out.append(f"{pad}{_heading(k)}: {_tline(k)}")
                out += self.below(k["id"], indent + 2)
        more: int = next((x["more"] for x in self.nodes if x["id"] == pid), 0)
        return [*out, f"{pad}+ {more} more"] if more else out


def _path_lines(tr: trace_pkg.shapes.PathTrace) -> list[str]:
    """The entries that name a file, those that share a commit on one line."""
    named, traced = tr["head"]["named_by"], tr["head"]["traced"]
    out: list[str] = [
        f"{tr['root']}  named by {trace_pkg.data.count(named, 'entry', 'entries')} "
        f"(file trail: {traced} traced, {named - traced} by reference only)"
    ]
    tree: _Tree = _Tree(tr["nodes"])
    for group in _by_commit([x for x in tr["nodes"] if x["depth"] == 1]):
        n: trace_pkg.shapes.Node = group[0]
        size: str = f" +{n['add']} -{n['del']}" if n["label"] != "NAMED BY" else ""
        others: str = ", ".join(x["id"] for x in group[1:])
        same: str = f" (same commit {n['commit']}: {others})" if others else ""
        out.append(f"  {n['label']}  {_tline(n)}{size} {n['date']}{same}")
        for x in group:
            out += tree.below(x["id"])
    if not tr["nodes"]:
        out.append("  no entry names this path (file trail: traced tasks only)")
    return out


def _by_commit(nodes: list[trace_pkg.shapes.Node]) -> list[list[trace_pkg.shapes.Node]]:
    """`nodes` in groups: tasks that carry one commit's +/- (integration lines) print it
    once."""
    groups: dict[object, list[trace_pkg.shapes.Node]] = {}
    for n in nodes:
        shared: bool = n["label"] != "NAMED BY" and bool(n["commit"])
        key: object = (n["commit"], n["add"], n["del"]) if shared else n["id"]
        groups.setdefault(key, []).append(n)
    return list(groups.values())


def _commit_lines(tr: trace_pkg.shapes.CommitTrace) -> list[str]:
    """A commit, then the trace of each entry it belongs to."""
    h: trace_pkg.shapes.CommitHead = tr["head"]
    out: list[str] = [f"commit {h['short']} {h['date'][:10]} {h['subject']}"]
    ids: list[str] = [x["root"] for x in tr["entries"]]
    if len(ids) > 1:  # a release names dozens: the line cap hides most of them
        out.append(f"  names {', '.join(ids)}")
    for x in tr["entries"]:  # the note on guesses stands once, below all of them
        out += [ln for ln in render_trace(x).splitlines() if ln != GUESS_NOTE]
    if h["source"] == "none":
        out.append("  no task needed")
    elif not ids:
        out.append(f"  {h['why']}: rk trail --settle {h['short']}=T-<n>|none")
    return out


def _entry_lines(tr: trace_pkg.shapes.EntryTrace) -> tuple[list[str], list[str]]:
    """An entry with what led to it, and what came of it."""
    tree: _Tree = _Tree(tr["nodes"])
    up: list[str] = _side_lines(tree, "up", "UP: why it exists")
    down: list[str] = _side_lines(tree, "down", "DOWN: what came of it")
    h: trace_pkg.shapes.EntryHead = tr["head"]
    if not up and "reason" in h:
        up = ["UP: why it exists", f"  {h['reason']}"]
    if not down and "came" in h:
        down = ["DOWN: what came of it", f"  {h['came']}"]
    return _head_lines(tr) + up, down


def _head_lines(tr: trace_pkg.shapes.EntryTrace) -> list[str]:
    """The entry itself: its state, what replaced it, title and description."""
    h: trace_pkg.shapes.EntryHead = tr["head"]
    st: trace_pkg.shapes.StageNote = h["stage"]
    ended: str = f"{st['status']} {st['closed']}".rstrip()
    stage: str = f" in {st['id']} ({ended})" if st["id"] else ""
    out: list[str] = [
        f"{tr['root']} {h['type']} {h['status']} ({h['owner'] or '-'}){stage}, "
        f"created {h['created']}{' [pin]' if h['pin'] else ''}{_who(h)}"
        f"{_mark(h)}"
    ]
    if h["superseded_by"]:
        out.append(
            f"  SUPERSEDED by {h['superseded_by']}; in force now: {h['in_force']}")
    if len(h["chain"]) > 1:
        out.append("  chain: " + " -> ".join(h["chain"]))
    out.append(f"  {h['title']}")
    return [*out, f"  {h['desc']}"] if h["desc"] else out


def _side_lines(tree: _Tree, side: str, title: str) -> list[str]:
    """One side of an entry under `title`, grouped by heading; [] when it is empty."""
    mine: list[trace_pkg.shapes.Node] = [
        n for n in tree.nodes if n["side"] == side and n["depth"] == 1]
    heads: list[str] = list(dict.fromkeys(map(_heading, mine)))
    if side == "down":  # headings without a place come last
        heads.sort(key=lambda x: (*DOWN_ORDER, x).index(x))
    out: list[str] = [title] if mine else []
    for head in heads:
        out.append(f"  {head}")
        for n in mine:
            if _heading(n) == head:
                out += [f"    {_tline(n)}", *tree.below(n["id"])]
    return out


def _foot(tr: trace_pkg.shapes.Trace) -> list[str]:
    """What is still open and what was not walked through, the first few of each; before
    them what GUESSED means, if a label or a review has the mark."""
    ends: list[str] = tr["open_ends"]
    cut: list[str] = [f"{c['id']} ({c['why']})" for c in tr["cut"]]
    parts: list[trace_pkg.shapes.EntryTrace] = (
        tr["entries"] if tr["kind"] == "commit" else
        [tr] if tr["kind"] == "entry" else [])
    guessed: bool = any(
        n["label"].endswith(GUESSED) or _says_review(n)
        for x in (tr, *parts) for n in x["nodes"]
    ) or any(_says_review(x["head"]) for x in parts)
    return [GUESS_NOTE] * guessed + [
        f"{word}: {', '.join(items[:most])}"
        + (f" +{len(items) - most}" if len(items) > most else "")
        for word, items, most in (("open ends", ends, 8), ("not expanded", cut, 6))
        if items
    ]


def render_trace(tr: trace_pkg.shapes.Trace) -> str:
    """The trace as text, at most TRACE_LINES lines; a cut ends in the command that
    shows everything."""
    # what came of an entry is a part of its own, so that a cut leaves some of each
    down: list[str] = []
    if tr["kind"] == "path":
        up: list[str] = _path_lines(tr)
    elif tr["kind"] == "commit":
        up = _commit_lines(tr)
    else:
        up, down = _entry_lines(tr)
    foot: list[str] = _foot(tr)
    room: int = TRACE_LINES - len(foot)
    total: int = len(up) + len(down)
    if total > room:
        keep: int = room - 1
        # a long UP part leaves DOWN up to half of the room
        below: int = min(len(down), max(keep // 2, keep - len(up)))
        more: str = f"... {total - keep} more lines: rk trace {tr['root']} --json"
        up, down = up[: keep - below], [*down[:below], more]
    return "\n".join(up + down + foot) + "\n"


# ---- rk trace -----------------------------------------------------------------------
def _options() -> argparse.ArgumentParser:
    """The options of rk trace."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk trace",
        description="What led to an entry and what came of it, which entries touched "
        "a file, or what a commit was for. Reads the ledger's index; writes nothing.",
    )
    p.add_argument("root", metavar="ID|PATH|COMMIT",
                   help="an entry (id, label or stage title), a repo path or a "
                   "commit (7 to 40 hex digits)")
    p.add_argument("--repo", type=Path, help="dir holding pm/ledger.jsonl")
    side = p.add_mutually_exclusive_group()
    side.add_argument("--up", action="store_true", help="only what led to it")
    side.add_argument("--down", action="store_true", help="only what came of it")
    p.add_argument("--depth", type=int, default=2, choices=range(1, 7),
                   metavar="N", help="steps from the root (1 to 6; default 2)")
    p.add_argument("--json", action="store_true", help="the graph as one JSON line")
    return p


def trace_main(argv: list[str]) -> int:
    """rk trace: prints the trace; 1 when there is no such entry, commit or file."""
    a: argparse.Namespace = _options().parse_args(argv)
    is_id: bool = bool(ledger.constants.ID_RE.match(a.root))
    side: str = "up" if a.up else "down" if a.down else "both"
    try:
        repo: Path = arguments.checks.repo_of(a)
        with contextlib.closing(persistence.reading.open_index(repo)) as con:
            root: str = a.root if is_id else search.lookup.from_here(repo, a.root)
            tr: trace_pkg.shapes.Trace = trace(con, root, a.depth, side, repo)
    except ledger.errors.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except sqlite3.Error as e:
        sqlite.database.doubt(e)
        print(sqlite.database.index_error(e), file=sys.stderr)
        return 1
    except KeyError:
        what: str = "entry" if is_id else "commit or file"
        print(f"error: no {what} {a.root}", file=sys.stderr)
        return 1
    if (tr["kind"] == "path" and not tr["nodes"]
            and not os.path.exists(repo / tr["root"])):  # a typo is no answer
        print(f"error: no entry or file {a.root} (rk find {a.root} searches the "
              "ledger)", file=sys.stderr)
        return 1
    search.hook_texts.note_search(repo, project.session.session_id())
    sys.stdout.write(json.dumps(tr) + "\n" if a.json else render_trace(tr))
    return 0

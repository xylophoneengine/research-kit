"""rk trace: the way from one entry, commit or file to its reasons and results."""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git, search, story

# ---- trace -----------------------------------------------------------------

HUB: int = 12  # a node linked from or to more entries is listed, not walked through
TRACE_NODES: int = 30
TRACE_LINES: int = 40
TRACE_PER_PARENT: int = 3  # nodes shown under one parent from the second step on
ID_RE: re.Pattern[str] = re.compile(r"^[A-Z]{1,3}-[1-9][0-9]*$")
COMMIT_RE: re.Pattern[str] = re.compile(r"^[0-9a-fA-F]{7,40}$")
# up: why an entry exists; down: what came of it. Label by the neighbour's type.
UP_LABELS: dict[str, str] = {
    "deferred": "BECAUSE OF", "debt": "BECAUSE OF", "decision": "RULED BY",
    "task": "FOLLOWS",
}
DOWN_LABELS: dict[str, str] = {
    "task": "BUILT BY", "debt": "RAISED", "deferred": "RAISED",
    "decision": "DECIDED AFTER",
}
DOWN_ORDER: tuple[str, ...] = (
    "BUILT BY", "WORK", "CHECKED BY", "REVIEW", "THEN", "RAISED", "DECIDED AFTER")
# nothing is built or checked by a task that is not finished: its heading in the text
UNFINISHED_HEADS: dict[str, str] = {"BUILT BY": "WORK", "CHECKED BY": "REVIEW"}
CHECKER_RE: re.Pattern[str] = re.compile(r"^(crit|blind)\d*$")  # a critic's name
CHECKS_MAX: int = 3  # reviews named for a task, newest first
FINISHED: tuple[str, ...] = ("done", "staged")  # built; a missing check is said
# the tasks a title names: "T-6", "T-2..T-4", "T-120 to T-126", "T-309-T-316"
NAMED_RE: re.Pattern[str] = re.compile(
    r"\bT-(\d+)(?:(?:\s*\.\.\s*(?:T-)?|\s+to\s+T-|\s*-\s*T-)(\d+))?")


def _is_review(e: dict[str, Any]) -> bool:
    return e["type"] == "task" and bool(
        e["title"].lower().startswith("review") or CHECKER_RE.match(e["owner"]))


def _named(title: str) -> set[str]:
    out: set[str] = set()
    for m in NAMED_RE.finditer(title):
        a, b = int(m[1]), int(m[2] or m[1])
        out |= {f"T-{k}" for k in (range(a, b + 1) if 0 < b - a <= 50 else (a, b))}
    return out


def _critic(owner: str) -> str:
    """`owner` if it names who looked: a review of the lead or the user's is mostly
    only kept by them."""
    return owner if owner == "critic" or CHECKER_RE.match(owner) else ""


def _holders(repo: Path) -> dict[str, list[str]]:
    """Who held each entry from its first start on, in order, each once. The index
    keeps no owners, so this reads the ledger."""
    out: dict[str, list[str]] = {}
    owner: dict[str, str] = {}
    events: list[tuple[int, dict[str, Any]]] = core.store.read_events(repo)
    for _, ev in events:
        eid: str = ev["id"]
        f: dict[str, Any] = ev["f"]
        if "owner" in f:
            owner[eid] = str(f["owner"])
        if f.get("status") == "running":
            out.setdefault(eid, [])
        if eid in out and owner.get(eid) and owner[eid] not in out[eid]:
            out[eid].append(owner[eid])
    return out


def _built(
    ents: dict[str, dict[str, Any]], nbr: dict[str, set[str]], eid: str
) -> dict[str, Any]:
    """Who built task `eid` and how we know it works (T-561), {} for any other entry.
    Its reviews are those written after it that are linked with it in either direction
    or name it in their title (only looked at, so a hub has them too): `checks` the
    finished ones, newest first (`checks_more`: how many more), `pending` the open and
    running ones. `by` of a review is the critic, "" for another owner. `checked` =
    the task's own --checked text; `review` = it is a review itself (then only that is
    said of it)."""
    e: dict[str, Any] = ents[eid]
    if e["type"] != "task":
        return {}
    reviews: list[dict[str, Any]] = sorted(
        (r for r in (ents[n] for n in nbr[eid] | e.get("named_in", set()))
         if _is_review(r) and r["first_line"] > e["first_line"]),
        key=lambda r: r["first_line"], reverse=True,
    )
    checks: list[dict[str, str]]
    pending: list[dict[str, str]]
    checks, pending = (
        [{"id": r["id"], "owner": r["owner"], "status": r["status"],
          "by": _critic(r["owner"])} for r in reviews if r["status"] in wanted]
        for wanted in (FINISHED, ("open", "running"))
    )
    entry: Any = SimpleNamespace(**e)
    text: str = core.status.proof(entry)
    review: bool = _is_review(e)
    return {
        "built": ", ".join(e.get("holders") or filter(None, [e["owner"]])),
        "checks": checks[:CHECKS_MAX],
        "checks_more": max(0, len(checks) - CHECKS_MAX),
        "pending": pending[:CHECKS_MAX],
        "checked": (
            "" if text in (ledger.constants.NOT_CHECKED, ledger.constants.NOT_RECORDED)
            else text
        ),
        "review": review,
        **({"by": _critic(e["owner"])} if review else {}),
    }


def _label(side: str, parent: dict[str, Any], n: dict[str, Any]) -> str:
    if side == "up":
        return UP_LABELS.get(n["type"], "EARLIER")
    if _is_review(n):
        return "CHECKED BY"
    if n["type"] == "task" and parent["type"] == "task":
        return "THEN"
    return DOWN_LABELS.get(n["type"], "LATER")


def _graph(
    con: sqlite3.Connection,
) -> tuple[dict[str, dict[str, Any]], dict[str, set[str]]]:
    """Entries by id (stored json plus `first_line`) and the link graph both ways.
    A link that only records a supersede is no edge: the chain is shown inline."""
    ents: dict[str, dict[str, Any]] = {}
    for r in story.story._all(con, "SELECT id, first_line, json FROM entries"):
        d: dict[str, Any] = json.loads(r["json"])
        d["first_line"] = r["first_line"]
        d["pin"] = d["extra"].get("pin") is True
        ents[r["id"]] = d
    nbr: dict[str, set[str]] = {i: set() for i in ents}
    for e in ents.values():
        for dst in e["links"]:
            if dst in ents and dst != e["id"] and dst != e["extra"].get("supersedes"):
                nbr[e["id"]].add(dst)
                nbr[dst].add(e["id"])
    for e in ents.values():  # `named_in`: the reviews whose title names a task
        if _is_review(e):
            for t in _named(e["title"]) - {e["id"]}:
                if t in ents:
                    ents[t].setdefault("named_in", set()).add(e["id"])
    return ents, nbr


def _chain(ents: dict[str, dict[str, Any]], root: str) -> list[str]:
    """The supersede chain through `root`, oldest first: [D-1, D-3, D-8]."""
    out: list[str] = [root]
    seen: set[str] = {root}
    cur: object = ents[root]["extra"].get("supersedes")
    while isinstance(cur, str) and cur in ents and cur not in seen:
        out.insert(0, cur)
        seen.add(cur)
        cur = ents[cur]["extra"].get("supersedes")
    cur = ents[root]["extra"].get("superseded_by")
    while isinstance(cur, str) and cur in ents and cur not in seen:
        out.append(cur)
        seen.add(cur)
        cur = ents[cur]["extra"].get("superseded_by")
    return out


def _tnode(
    e: dict[str, Any], depth: int, side: str, label: str, parent: str
) -> dict[str, Any]:
    out: dict[str, Any] = {
        **story.story._brief(e),
        "depth": depth,
        "side": side,
        "label": label,
        "parent": parent,
        "pin": e["pin"],
        "more": 0,
        "date": story.story._day(e["created"]),
    }
    if e["type"] == "task":
        out["branch"] = e.get("branch") or ""
        out["commits"] = len(e.get("commits") or [])
        out["files"] = len(e.get("files") or [])
    return out


def trace(
    con: sqlite3.Connection, root: str, depth: int = 2, side: str = "both",
    repo: Path | None = None,
) -> dict[str, Any]:
    """The lineage of an entry (`root` an id), of a file (`root` a repo path) or, with
    `repo`, of a commit (`root` 7 to 40 hex digits that are no path in the index).

    Entry: `up` = what it links to and came from, `down` = what links to it, each
    side walked `depth` steps in time order (a neighbour created before a node is
    upstream of it, after is downstream); the supersede chain inline; stages are
    never walked. Path: the entries that name the file (changed it, renamed it or
    cite it), newest first, each with the decisions and events behind it. Commit: the
    entries that hold it or that its message names (`git.commits.of_commit`), each with
    its own lineage of one step in `entries`. Caps: TRACE_NODES nodes, for an entry in
    each direction; a node with more than HUB links is listed but not walked through
    (`cut`). Raises KeyError for an id that is not in the ledger and a hash that git
    does not know."""
    ents, nbr = _graph(con)
    if repo is not None:
        for i, held in _holders(repo).items():
            if i in ents:
                ents[i]["holders"] = held
    if ID_RE.match(root):
        if root not in ents:
            raise KeyError(root)
        return _trace_entry(con, ents, nbr, root, depth, side)
    if repo is None or not COMMIT_RE.match(root) or con.execute(
        "SELECT 1 FROM files WHERE path = ?", (root,)
    ).fetchone():
        return _trace_path(con, ents, nbr, root)
    c: Any = git.commits.of_commit(repo, root)
    if c is None:
        raise KeyError(root)
    return {
        "root": c.short, "kind": "commit",
        "head": {
            "hash": c.hash, "short": c.short, "date": c.date, "subject": c.subject,
            "source": c.source, "why": c.why,
        },
        "entries": [_trace_entry(con, ents, nbr, i, 1, side) for i in c.tasks],
        "nodes": [], "edges": [], "cut": [], "open_ends": [],
    }


def _open_ends(nodes: list[dict[str, Any]]) -> list[str]:
    return [
        n["id"]
        for n in nodes
        if n["status"] in story.story.OPEN_STATUSES + ("planned",)
    ]


def _stage_note(
    con: sqlite3.Connection, ents: dict[str, dict[str, Any]], e: dict[str, Any]
) -> dict[str, str]:
    st: dict[str, Any] | None = ents.get(e["stage"]) if e["stage"] else None
    if st is None:
        return {"id": "", "status": "", "closed": ""}
    ends: list[Any] = con.execute(
        "SELECT ts FROM events WHERE id = ? AND status IN "
        "('done', 'dropped', 'shelved') ORDER BY line DESC LIMIT 1", (st["id"],)
    ).fetchall()
    closed: str = (
        story.story._day(ends[0][0])
        if ends and st["status"] in story.story.CLOSED
        else ""
    )
    return {"id": st["id"], "status": st["status"], "closed": closed}


def _sentences(text: str, n: int) -> str:
    """The first `n` sentences of a description, on one line."""
    one: str = " ".join(text.split())
    parts: list[str] = re.findall(r".+?[.!?](?:\s|$)|.+$", one)
    return story.story._clip(" ".join(p.strip() for p in parts[:n]), 240)


def _trace_entry(
    con: sqlite3.Connection,
    ents: dict[str, dict[str, Any]],
    nbr: dict[str, set[str]],
    root: str,
    depth: int,
    side: str,
) -> dict[str, Any]:
    r: dict[str, Any] = ents[root]
    nodes: list[dict[str, Any]] = []
    cut: list[dict[str, str]] = []
    edges: list[dict[str, str]] = []
    seen: set[str] = {root}
    for sd in ("up", "down"):
        if side not in ("both", sd):
            continue
        budget: int = TRACE_NODES  # each way its own: much above must not hide below
        frontier: list[str] = [root]
        for level in range(1, max(depth, 1) + 1):
            nxt: list[str] = []
            for p in frontier:
                if p != root and len(nbr[p]) > HUB:
                    cut.append({"id": p, "why": f"hub: {len(nbr[p])} links"})
                    continue
                here: int = ents[p]["first_line"]
                found: list[str] = sorted(
                    (n for n in nbr[p] if n not in seen and (
                        ents[n]["first_line"] < here if sd == "up"
                        else ents[n]["first_line"] > here)),
                    key=lambda n: ents[n]["first_line"],
                )
                shown: int = 0
                for n in found:
                    if level >= 2 and shown >= TRACE_PER_PARENT:
                        break
                    if budget <= 0:
                        cut.append({"id": n, "why": "node cap", "side": sd})
                        continue
                    seen.add(n)
                    budget -= 1
                    shown += 1
                    nodes.append(_tnode(
                        ents[n], level, sd, _label(sd, ents[p], ents[n]), p))
                    edges.append({"a": n, "b": p} if sd == "up" else {"a": p, "b": n})
                    nxt.append(n)
                if level >= 2 and len(found) > shown:
                    for x in nodes:
                        if x["id"] == p:
                            x["more"] = len(found) - shown
            frontier = nxt
    for x in nodes:
        x.update(_built(ents, nbr, x["id"]))
    chain: list[str] = _chain(ents, root)
    return {
        "root": root, "kind": "entry",
        "head": {
            **story.story._brief(r), **_built(ents, nbr, root),
            "pin": r["pin"], "created": story.story._minute(r["created"]),
            "desc": _sentences(r.get("desc") or "", 2),
            "stage": _stage_note(con, ents, r),
            "chain": chain,
            "superseded_by": str(r["extra"].get("superseded_by", "")),
            "in_force": chain[-1] if len(chain) > 1 else "",
        },
        "nodes": nodes, "edges": edges, "cut": cut,
        "open_ends": _open_ends(nodes),
    }


def _trace_path(
    con: sqlite3.Connection,
    ents: dict[str, dict[str, Any]],
    nbr: dict[str, set[str]],
    path: str,
) -> dict[str, Any]:
    """Entries that name `path`, newest first, with the decisions and events behind
    them (a decision may have become an event, D-641)."""
    if os.path.isabs(path):  # the index knows the project by its real path
        path = os.path.realpath(path)
    norm: str = search.index._file_key(con, path) or search.index._norm(path)
    hits: dict[str, str] = {}
    for r in con.execute("SELECT id, kind FROM files WHERE path = ?", (norm,)):
        if r[0] in ents and (r[0] not in hits or r[1] == "file"):
            hits[r[0]] = r[1]
    ordered: list[str] = sorted(
        hits, key=lambda i: (ents[i]["updated"], ents[i]["first_line"]), reverse=True
    )
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    cut: list[dict[str, str]] = []
    seen: set[str] = set(ordered)
    labels: dict[str, str] = {
        "file": "CHANGED BY", "old": "RENAMED BY", "ref": "NAMED BY"}
    for i in ordered:
        if len(nodes) >= TRACE_NODES:
            cut.append({"id": i, "why": "node cap"})
            continue
        e: dict[str, Any] = ents[i]
        node: dict[str, Any] = _tnode(e, 1, "down", labels[hits[i]], "")
        mine: list[dict[str, Any]] = [
            f for f in e.get("files") or [] if norm in (f["path"], f["old"])
        ]
        node["add"] = sum(max(f["add"], 0) for f in mine)
        node["del"] = sum(max(f["del"], 0) for f in mine)
        node["commit"] = mine[0]["commit"] if mine else ""
        nodes.append(node)
        for n in sorted(nbr[i], key=lambda x: ents[x]["first_line"]):
            if (ents[n]["type"] not in ("decision", "event") or n in seen
                    or ents[n]["first_line"] > e["first_line"]):
                continue  # what is behind it was created before it
            if len(nodes) >= TRACE_NODES:
                cut.append({"id": n, "why": "node cap"})
                continue
            seen.add(n)
            nodes.append(_tnode(ents[n], 2, "up", _label("up", e, ents[n]), i))
            edges.append({"a": n, "b": i})
    for x in nodes:
        x.update(_built(ents, nbr, x["id"]))
    traced: int = sum(1 for k in hits.values() if k != "ref")
    return {
        "root": norm, "kind": "path",
        "head": {"named_by": len(hits), "traced": traced},
        "nodes": nodes, "edges": edges, "cut": cut,
        "open_ends": _open_ends([n for n in nodes if n["depth"] == 1]),
    }


def _tline(n: dict[str, Any]) -> str:
    """`T-1 task done (lead) title [pin] [branch, 1 commit, 2 files]`."""
    tail: str = ""
    if n["type"] == "task" and (n.get("commits") or n.get("files")):
        bits: list[str] = [n["branch"]] if n.get("branch") else []
        if n.get("commits"):
            bits.append(story.story._count(n["commits"], "commit"))
        if n.get("files"):
            bits.append(story.story._count(n["files"], "file"))
        tail = f" [{', '.join(bits)}]"
    pin: str = " [pin]" if n.get("pin") else ""
    return (f"{n['id']} {n['type']} {n['status']} ({n['owner'] or '-'}) "
            f"{story.story._clip(n['title'], 70)}{pin}{tail}{_who(n)}")


def _who(n: dict[str, Any]) -> str:
    """` | built by exp33, checked by crit38 (T-539)`, of an unfinished task
    ` | owner: exp33`, of a review ` | reviewed by crit38`; "" for what is no task
    and under CHECKED BY, which names the review."""
    if "checks" not in n or n.get("label") == "CHECKED BY":
        return ""
    if n["status"] not in FINISHED:
        return f" | owner: {n['owner']}" if n["owner"] else ""
    if n["review"]:
        return f" | reviewed by {n['by']}" if n["by"] else " | a review"
    bits: list[str] = [f"built by {n['built']}"] if n["built"] else []
    if n["checks"]:
        said: list[str] = []
        last: str = ""
        for c in n["checks"]:  # "by crit2 (T-9), crit1 (T-8), in T-3"
            word: str = "by " if c["by"] else "in "
            who: str = f"{c['by']} ({c['id']})" if c["by"] else c["id"]
            said.append(who if word == last else word + who)
            last = word
        more: str = f", + {n['checks_more']} more" if n["checks_more"] else ""
        bits.append("checked " + ", ".join(said) + more)
    elif n["checked"]:
        bits.append(f"checked: {story.story._clip(' '.join(n['checked'].split()), 60)}")
    else:
        bits.append("no check recorded")
    bits += [
        f"review {c['status']}: " + (f"{c['by']} ({c['id']})" if c["by"] else c["id"])
        for c in n["pending"]
    ]
    return " | " + ", ".join(bits)


def _heading(n: dict[str, Any]) -> str:
    """The word over a node in the text; its label stays the relation."""
    if n["status"] in FINISHED:
        return n["label"]
    return UNFINISHED_HEADS.get(n["label"], n["label"])


def render_trace(tr: dict[str, Any]) -> str:
    """The trace as text, at most TRACE_LINES lines; a cut ends in the command that
    shows everything."""
    out: list[str] = []
    h: dict[str, Any] = tr["head"]
    nodes: list[dict[str, Any]] = tr["nodes"]

    printed: set[str] = set()  # a node hanging under several parents prints once
    down_at: int = 0  # the line where DOWN starts; 0: there is none

    def below(pid: str, indent: int) -> None:
        """The nodes hanging under `pid`, each deeper step two columns in."""
        for k in (x for x in nodes if x["parent"] == pid and x["id"] not in printed):
            printed.add(k["id"])
            out.append(f"{' ' * indent}{_heading(k)}: {_tline(k)}")
            below(k["id"], indent + 2)
        up: dict[str, Any] = next((x for x in nodes if x["id"] == pid), {})
        if up.get("more"):
            out.append(f"{' ' * indent}+ {up['more']} more")

    if tr["kind"] == "path":
        out.append(
            f"{tr['root']}  named by "
            f"{h['named_by']} {'entry' if h['named_by'] == 1 else 'entries'} "
            f"(file trail: {h['traced']} traced, {h['named_by'] - h['traced']} "
            "by reference only)")
        # tasks that carry one commit's +/- (integration lines) print it once
        groups: list[list[dict[str, Any]]] = []
        by_commit: dict[tuple[str, int, int], list[dict[str, Any]]] = {}
        for n in (x for x in nodes if x["depth"] == 1):
            key: tuple[str, int, int] = (n["commit"], n["add"], n["del"])
            if n["label"] != "NAMED BY" and n["commit"] and key in by_commit:
                by_commit[key].append(n)
                continue
            groups.append([n])
            if n["label"] != "NAMED BY" and n["commit"]:
                by_commit[key] = groups[-1]
        for grp in groups:
            n = grp[0]
            size: str = f" +{n['add']} -{n['del']}" if n["label"] != "NAMED BY" else ""
            same: str = (f" (same commit {n['commit']}: "
                         f"{', '.join(x['id'] for x in grp[1:])})"
                         if len(grp) > 1 else "")
            out.append(f"  {n['label']}  {_tline(n)}{size} {n['date']}{same}")
            for x in grp:
                below(x["id"], 6)
        if not nodes:
            out.append("  no entry names this path (file trail: traced tasks only)")
    elif tr["kind"] == "commit":
        out.append(f"commit {h['short']} {h['date'][:10]} {h['subject']}")
        ids: list[str] = [x["root"] for x in tr["entries"]]
        if len(ids) > 1:  # a release names dozens: the line cap hides most of them
            out.append(f"  names {', '.join(ids)}")
        for x in tr["entries"]:
            out += render_trace(x).splitlines()
        if h["source"] == "none":
            out.append("  no task needed")
        elif not ids:
            out.append(f"  {h['why']}: rk trail --settle {h['short']}=T-<n>|none")
    else:
        st: dict[str, str] = h["stage"]
        stage: str = ""
        if st["id"]:
            stage = f" in {st['id']}" + (
                f" (closed {st['closed']})" if st["closed"] else f" ({st['status']})")
        out.append(f"{tr['root']} {h['type']} {h['status']} ({h['owner'] or '-'})"
                   f"{stage}, created {h['created']}" + (" [pin]" if h["pin"] else "")
                   + _who(h))
        if h["superseded_by"]:
            out.append(f"  SUPERSEDED by {h['superseded_by']}; in force now: "
                       f"{h['in_force']}")
        if len(h["chain"]) > 1:
            out.append("  chain: " + " -> ".join(h["chain"]))
        out.append(f"  {h['title']}")
        if h["desc"]:
            out.append(f"  {h['desc']}")
        for sd, title in (("up", "UP: why it exists"),
                          ("down", "DOWN: what came of it")):
            mine: list[dict[str, Any]] = [
                n for n in nodes if n["side"] == sd and n["depth"] == 1]
            if not mine:
                continue
            if sd == "down":
                down_at = len(out)
            out.append(title)
            present: list[str] = list(dict.fromkeys(map(_heading, mine)))
            order: list[str] = (
                present if sd == "up"
                else [x for x in DOWN_ORDER if x in present]
                + [x for x in present if x not in DOWN_ORDER]
            )
            for lab in order:
                out.append(f"  {lab}")
                for n in (x for x in mine if _heading(x) == lab):
                    out.append(f"    {_tline(n)}")
                    below(n["id"], 6)
    foot: list[str] = []
    if tr["open_ends"]:
        ends: list[str] = tr["open_ends"]
        foot.append("open ends: " + ", ".join(ends[:8])
                    + (f" +{len(ends) - 8}" if len(ends) > 8 else ""))
    if tr["cut"]:
        foot.append("not expanded: " + ", ".join(
            f"{c['id']} ({c['why']})" for c in tr["cut"][:6])
            + (f" +{len(tr['cut']) - 6}" if len(tr["cut"]) > 6 else ""))
    room: int = TRACE_LINES - len(foot)
    if len(out) > room:
        keep: int = room - 1
        at: int = down_at or len(out)
        # a long UP part leaves DOWN up to half of the room
        down: int = min(len(out) - at, max(keep // 2, keep - at))
        out = out[: keep - down] + out[at:at + down] + [
            f"... {len(out) - keep} more lines: rk trace {tr['root']} --json"]
    return "\n".join(out + foot) + "\n"


def _trace_main(argv: list[str]) -> int:
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk trace",
        description="What led to an entry and what came of it, which entries touched "
        "a file, or what a commit was for. Reads the ledger's index; writes nothing.",
    )
    p.add_argument("root", metavar="ID|PATH|COMMIT",
                   help="an entry id, a repo path or a commit (7 to 40 hex digits)")
    p.add_argument("--repo", type=Path, help="dir holding pm/ledger.jsonl")
    side: Any = p.add_mutually_exclusive_group()
    side.add_argument("--up", action="store_true", help="only what led to it")
    side.add_argument("--down", action="store_true", help="only what came of it")
    p.add_argument("--depth", type=int, default=2, choices=range(1, 7),
                   metavar="N", help="steps from the root (1 to 6; default 2)")
    p.add_argument("--json", action="store_true", help="the graph as one JSON line")
    a: argparse.Namespace = p.parse_args(argv)
    try:
        repo: Path = (
            core.model.find_repo(a.repo, explicit=True) if a.repo
            else core.model.find_repo(Path.cwd())
        )
        con: sqlite3.Connection = search.index.open_index(repo)
        try:
            tr: dict[str, Any] = trace(
                con,
                a.root
                if ID_RE.match(a.root)
                else search.lookup.from_here(repo, a.root),
                a.depth,
                "up" if a.up else "down" if a.down else "both",
                repo,
            )
        finally:
            con.close()
    except core.model.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except KeyError:
        what: str = "entry" if ID_RE.match(a.root) else "commit or file"
        print(f"error: no {what} {a.root}", file=sys.stderr)
        return 1
    search.lookup.note_search(repo, core.model.session_id())
    if a.json:
        print(json.dumps(tr))
    else:
        sys.stdout.write(render_trace(tr))
    return 0

#!/usr/bin/env python3
"""rk story: how a project evolved, stage by stage, and where it is now.

Reads the derived index (rkindex.py: tables entries, events) and builds one
digest per stage; nothing here folds the ledger or writes a file. Three forms of
the same data: `render_text` (the CLI), the `build` dict itself (`--format json`,
GET /api/story) and `render_html` (`--format html`, GET /story: one
self-contained page, no script, no external URL).

Usage:
  python3 -I rk.py story [--repo DIR] [--stage S-n] [--since YYYY-MM-DD]
                         [--format text|json|html] [--full | --all]
"""

from __future__ import annotations

import argparse
import datetime
import html
import importlib.util
import json
import re
import sqlite3
import sys
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any

COMMANDS: tuple[str, ...] = ("story",)  # the names rk.py hands to main()

CLOSED: tuple[str, ...] = ("done", "dropped", "superseded", "shelved")
OPEN_STATUSES: tuple[str, ...] = ("open", "running", "staged")
DAY_RE: re.Pattern[str] = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TITLE_MAX: int = 100  # clip of a title in the story (concepts 5: 100, not 80)
LIST_MAX: int = 5  # entries per list kept in the data; text shows TEXT_MAX
TEXT_MAX: int = 3
RUNNING_MAX: int = 10  # running entries named in the now block
TEXT_FULL_CLOSED: int = 1  # newest closed stages printed in full by default
TEXT_SHORT_CLOSED: int = 6  # the next ones: two lines each; older: one line
HTML_OPEN_CLOSED: int = 3  # newest closed stages unfolded in the page
HTML_MONTHS: int = 12  # older months fold to one line each
STRIP_STAGES: int = 40  # stage bars in the page's time strip
RELEASES_SHOWN: int = 4  # in the `releases:` line; --all lists them all


def _sibling(name: str, file: str) -> ModuleType:
    """`file` next to this one: python3 -I drops the script dir from sys.path."""
    if name in sys.modules:
        return sys.modules[name]
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(file)
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look the module up here
    spec.loader.exec_module(mod)
    return mod


# ---- build -----------------------------------------------------------------


def _all(con: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    """Rows as dicts, whatever the connection's row factory is."""
    cur: sqlite3.Cursor = con.execute(sql)
    names: list[str] = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _day(ts: str) -> str:
    """`YYYY-MM-DD` of a timestamp or date; '' when it has none."""
    d: str = ts[:10]
    return d if DAY_RE.match(d) else ""


def _num(eid: str) -> int:
    tail: str = eid.rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else 0


def _clip(text: str, width: int = TITLE_MAX) -> str:
    one: str = " ".join(text.split())
    return one if len(one) <= width else one[: width - 3].rstrip() + "..."


def _sentence(text: str) -> str:
    """First sentence of a description, on one line."""
    one: str = " ".join(text.split())
    m: re.Match[str] | None = re.match(r"(.+?[.!?])(\s|$)", one)
    return _clip(m.group(1) if m else one, 160)


def _counts(ids: list[str]) -> dict[str, int]:
    """Entries per id prefix (T, D, DB ...): most first, then by prefix."""
    n: dict[str, int] = {}
    for i in ids:
        pre: str = i.rsplit("-", 1)[0]
        n[pre] = n.get(pre, 0) + 1
    return dict(sorted(n.items(), key=lambda kv: (-kv[1], kv[0])))


def _brief(e: dict[str, Any]) -> dict[str, Any]:
    """The few fields of an entry that a story line needs."""
    return {
        "id": e["id"], "type": e["type"], "status": e["status"],
        "owner": e["owner"], "title": _clip(e["title"]),
    }


def _releases(
    ents: list[dict[str, Any]],
    events: dict[str, list[dict[str, Any]]],
    rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Releases, newest first, and what happened since the newest.

    A release is an entry whose `extra` holds a string `milestone` (its name; set
    with `rk add|set --milestone`). Its date is its `date` field, else the day of
    the event that set the milestone. One record per name, the earliest entry.
    Since the newest: tasks that went done and decisions added on ledger lines
    after the event that marked it."""
    found: dict[str, dict[str, Any]] = {}
    for e in ents:
        name: object = e["extra"].get("milestone")
        if not isinstance(name, str) or not name:
            continue
        marks: list[dict[str, Any]] = [
            v for v in events.get(e["id"], []) if "milestone" in v["keys"].split(",")
        ]
        if not marks:
            continue
        date: object = e["extra"].get("date")
        rec: dict[str, Any] = {
            "name": name, "id": e["id"], "line": marks[-1]["line"],
            "date": date if isinstance(date, str) and DAY_RE.match(date)
            else _day(marks[-1]["ts"]),
            "stage": e["id"] if e["type"] == "stage" else e["stage"],
        }
        if name not in found or marks[0]["line"] < found[name]["first"]:
            found[name] = {**rec, "first": marks[0]["line"]}
    ordered: list[dict[str, Any]] = sorted(
        found.values(), key=lambda r: (r["date"], r["line"]), reverse=True
    )
    if not ordered:
        return [], {}
    kind: dict[str, str] = {e["id"]: e["type"] for e in ents}
    at: int = ordered[0]["line"]
    done: int = sum(
        1 for v in rows
        if v["line"] > at and v["status"] == "done" and kind.get(v["id"]) == "task"
    )
    decided: int = sum(
        1 for v in rows
        if v["line"] > at and v["ev"] == "add" and kind.get(v["id"]) == "decision"
    )
    since: dict[str, Any] = {
        "name": ordered[0]["name"], "done": done, "decisions": decided,
    }
    return [
        {k: r[k] for k in ("name", "date", "id", "stage")} for r in ordered
    ], since


def build(
    con: sqlite3.Connection, stage: str = "", since: str = ""
) -> dict[str, Any]:
    """The story as JSON-ready data, from an open index (rkindex.open_index).

    `stage`: only that stage's block (`stages` is empty for an unknown id).
    `since`: only stages that are open or planned, or have an event on or after
    that day. `releases`, `now`, `project` and `unstaged` always describe the
    whole ledger. Stages are in ledger order (oldest first); a renderer may
    reverse them."""
    rows: list[dict[str, Any]] = _all(
        con,
        "SELECT id, type, title, status, owner, stage, created, updated, "
        "json FROM entries ORDER BY first_line",
    )
    ents: list[dict[str, Any]] = []
    for r in rows:
        e: dict[str, Any] = json.loads(r["json"])
        e["pin"] = e["extra"].get("pin") is True  # the ledger field itself
        ents.append(e)
    imported: set[str] = {e["id"] for e in ents if e["extra"].get("imported")}
    cites: dict[str, int] = {}
    for e in ents:
        for dst in set(e["links"]):
            if dst != e["extra"].get("supersedes"):  # a replacement is no vote
                cites[dst] = cites.get(dst, 0) + 1

    events: dict[str, list[dict[str, Any]]] = {}
    sessions: set[str] = set()
    days: set[str] = set()
    ev_rows: list[dict[str, Any]] = _all(
        con, "SELECT line, ts, ev, id, sid, status, keys FROM events ORDER BY line"
    )
    for v in ev_rows:
        events.setdefault(v["id"], []).append(v)
        if v["sid"]:
            sessions.add(v["sid"])
        if not (v["ev"] == "add" and v["id"] in imported):  # carries the import day
            days.add(_day(v["ts"]))
    days.discard("")

    members: dict[str, list[dict[str, Any]]] = {}
    for e in ents:
        if e["type"] != "stage":
            members.setdefault(e["stage"], []).append(e)
    stage_entries: list[dict[str, Any]] = [e for e in ents if e["type"] == "stage"]
    releases, since_release = _releases(ents, events, ev_rows)
    all_blocks: list[dict[str, Any]] = [
        _block(s, members.get(s["id"], []), events, imported, cites, releases)
        for s in stage_entries
    ]
    blocks: list[dict[str, Any]] = all_blocks
    if stage:
        blocks = [b for b in blocks if b["id"] == stage]
    if since:
        blocks = [
            b for b in blocks
            if b["status"] == "planned" or b["open"] or b["last"] >= since
        ]
    firsts: list[str] = [
        d for d in (_day(e["created"]) for e in ents) if d
    ]
    return {
        "version": 2,
        "query": {"stage": stage, "since": since},
        "project": {
            "entries": len(ents), "events": len(ev_rows),
            "stages": len(stage_entries),
            "first": min(firsts) if firsts else "",
            "last": max(days) if days else "",
            "active_days": len(days), "sessions": len(sessions),
        },
        "releases": releases,
        "since_release": since_release,
        "now": _now(stage_entries, members, events, all_blocks),
        "stages": blocks,
        "unstaged": {
            "entries": len(members.get("", [])),
            "by_type": _counts([e["id"] for e in members.get("", [])]),
            "items": [  # open ones first, newest first
                _brief(e) for e in sorted(
                    members.get("", []),
                    key=lambda e: (e["status"] not in OPEN_STATUSES, -_num(e["id"])),
                )[:LIST_MAX]
            ],
        },
    }


def _block(
    s: dict[str, Any],
    mem: list[dict[str, Any]],
    events: dict[str, list[dict[str, Any]]],
    imported: set[str],
    cites: dict[str, int],
    releases: list[dict[str, Any]],
) -> dict[str, Any]:
    """The digest of one stage: window, counts, decisions, what is left."""
    sid: str = s["id"]
    is_imp: bool = sid in imported
    status: str = s["status"]
    own: list[dict[str, Any]] = events.get(sid, [])
    window: list[dict[str, Any]] = list(own)
    for m in mem:
        window += events.get(m["id"], [])
    window = [
        v for v in window if not (v["ev"] == "add" and v["id"] in imported)
    ]
    window_days: list[str] = sorted({_day(v["ts"]) for v in window} - {""})

    start: str = ""
    to: str = ""
    if status != "planned":
        if is_imp:
            start = _day(s["created"])
        else:
            opened: list[str] = [
                _day(v["ts"]) for v in own if v["status"] in ("open", "running")
            ]
            start = (opened[0] if opened else "") or _day(s["created"])
        if status in CLOSED:
            ends: list[str] = [
                _day(v["ts"]) for v in own
                if v["status"] in CLOSED and not (v["ev"] == "add" and is_imp)
            ]
            member_days: list[str] = [_day(m["created"]) for m in mem]
            to = (
                (ends[-1] if ends else "")
                or max([d for d in member_days if d] or [start])
            )
    if to:  # a later change to a closed stage's entry (a replaced decision) is
        # the later stage's activity, not this one's
        window = [v for v in window if _day(v["ts"]) <= to]
        window_days = sorted({_day(v["ts"]) for v in window} - {""})
    reopened: int = 0
    closed_seen: bool = False
    for v in own:
        if v["status"] in CLOSED:
            closed_seen = True
        elif v["status"] == "open" and closed_seen:
            reopened += 1
            closed_seen = False

    done_tasks: list[dict[str, Any]] = [
        m for m in mem if m["type"] == "task" and m["status"] == "done"
    ]
    tasks: list[dict[str, Any]] = [m for m in mem if m["type"] == "task"]
    changed: dict[str, dict[str, int]] = {}
    for m in mem:
        for f in m.get("files") or []:
            c: dict[str, int] = changed.setdefault(
                f["path"], {"add": 0, "del": 0}
            )
            c["add"] += max(f["add"], 0)  # -1 is a binary file: no lines
            c["del"] += max(f["del"], 0)
    top_files: list[dict[str, Any]] = [
        {"path": p, **c}
        for p, c in sorted(
            changed.items(), key=lambda kv: (-(kv[1]["add"] + kv[1]["del"]), kv[0])
        )
    ]

    decisions: list[dict[str, Any]] = sorted(
        [m for m in mem if m["type"] == "decision"],
        key=lambda m: (-int(m["pin"]), -cites.get(m["id"], 0), -_num(m["id"])),
    )
    replaced: list[dict[str, Any]] = [
        {"old": m["extra"]["supersedes"], "new": m["id"]}
        for m in mem if isinstance(m["extra"].get("supersedes"), str)
    ]
    left: list[dict[str, Any]] = sorted(
        [m for m in mem if m["status"] in OPEN_STATUSES],
        key=lambda m: (m["owner"] != "user", -_num(m["id"])),
    )
    sess: list[str] = sorted({v["sid"][:8] for v in window if v["sid"]})
    claim: str = str(s.get("claim") or "")
    return {
        "id": sid, "title": s["title"], "status": status,
        "open": status == "open",
        "from": start, "to": to,
        "last": window_days[-1] if window_days else (to or start),
        "claim": claim, "claim8": claim[:8],
        "entries": len(mem),
        "by_type": _counts([m["id"] for m in mem]),
        "active_days": len(window_days),
        "sessions": sess,
        "reopened": reopened,
        "goal": _sentence(s.get("desc") or ""),
        "reason": _clip(str(s["extra"].get("reason", ""))),
        "releases": [r["name"] for r in releases if r["stage"] == sid],
        "made": {
            "done": sum(1 for t in tasks if t["status"] == "done"),
            # dropped, superseded, shelved: closed without being done
            "dropped": sum(
                1 for t in tasks
                if t["status"] not in OPEN_STATUSES and t["status"] != "done"
            ),
            "open": sum(1 for t in tasks if t["status"] in OPEN_STATUSES),
        },
        "decided": [
            {
                **_brief(m), "cites": cites.get(m["id"], 0), "pin": m["pin"],
                "replaced_by": str(m["extra"].get("superseded_by", "")),
            }
            for m in decisions[:LIST_MAX]
        ],
        "decided_total": len(decisions),
        "replaced": replaced[:LIST_MAX],
        "replaced_total": len(replaced),
        "left_open": [_brief(m) for m in left[:LIST_MAX]],
        "left_open_total": len(left),
        "files": top_files[:LIST_MAX],
        "files_more": max(len(top_files) - LIST_MAX, 0),
        "files_coverage": [
            sum(1 for t in done_tasks if t.get("files")), len(done_tasks)
        ],
    }


def _now(
    stages: list[dict[str, Any]],
    members: dict[str, list[dict[str, Any]]],
    events: dict[str, list[dict[str, Any]]],
    blocks: list[dict[str, Any]],
) -> dict[str, Any]:
    """Open stages with who claims them, what runs, what waits for the user and
    their decisions (pinned first); planned stages; running entries that belong
    to no open stage."""
    open_ids: set[str] = {s["id"] for s in stages if s["status"] == "open"}
    digest: dict[str, dict[str, Any]] = {b["id"]: b for b in blocks}
    out: list[dict[str, Any]] = []
    for s in stages:
        if s["id"] not in open_ids:
            continue
        mem: list[dict[str, Any]] = members.get(s["id"], [])
        running: list[dict[str, Any]] = [
            {**_brief(m), "started": _day(str(m.get("started") or ""))}
            for m in mem if m["status"] == "running"
        ]
        waits: list[dict[str, Any]] = [
            _brief(m) for m in mem
            if m["status"] in ("open", "staged") and m["owner"] == "user"
            and m["type"] != "decision"
        ]
        claims: list[dict[str, Any]] = [
            v for v in events.get(s["id"], []) if v["ev"] == "claim"
        ]
        claim: str = str(s.get("claim") or "")
        out.append({
            "id": s["id"], "title": s["title"], "claim": claim,
            "claim8": claim[:8],
            "since": _day(claims[-1]["ts"]) if claim and claims else "",
            "running": running[:RUNNING_MAX], "running_total": len(running),
            "needs_you": waits[:LIST_MAX], "needs_you_total": len(waits),
            "decided": digest[s["id"]]["decided"][:TEXT_MAX],
            "decided_total": digest[s["id"]]["decided_total"],
        })
    loose: list[dict[str, Any]] = [
        {**_brief(m), "stage": k}
        for k, ms in members.items() if k not in open_ids
        for m in ms if m["status"] == "running"
    ]
    return {
        "stages": out,
        "planned": [
            {"id": s["id"], "title": s["title"]}
            for s in stages if s["status"] == "planned"
        ],
        "other_running": loose[:RUNNING_MAX],
        "other_running_total": len(loose),
    }


# ---- text ------------------------------------------------------------------


def first_line(b: dict[str, Any]) -> str:
    """The frozen first line of a stage block (R21):
    `S-8 06-x (2026-11-20 .. 2026-12-08, done) 61 entries: 38 T, 14 D`."""
    parts: list[str] = []
    if b["from"]:
        parts.append(b["from"] + " .." + (" " + b["to"] if b["to"] else ""))
    parts.append(b["status"])
    if b["open"] and b["claim8"]:
        parts.append("claimed " + b["claim8"])
    line: str = f"{b['id']} {b['title']} ({', '.join(parts)})"
    if b["entries"]:
        kinds: str = ", ".join(f"{n} {p}" for p, n in b["by_type"].items())
        line += f" {b['entries']} entries: {kinds}"
    return line


def _tags(d: dict[str, Any]) -> list[str]:
    """Why a decision is listed: `pin`, `<n> cites`, `replaced by D-n`."""
    tags: list[str] = []
    if d.get("pin"):
        tags.append("pin")
    if d.get("cites"):
        tags.append(f"{d['cites']} cite" + ("" if d["cites"] == 1 else "s"))
    if d.get("replaced_by"):
        tags.append(f"replaced by {d['replaced_by']}")
    return tags


def _tag(d: dict[str, Any]) -> str:
    tags: list[str] = _tags(d)
    return f" [{', '.join(tags)}]" if tags else ""


def _listing(label: str, items: list[str], total: int, more: str) -> list[str]:
    """`  label: first` then the rest aligned under it; a last cut-off note."""
    if not items:
        return []
    pad: str = " " * (len(label) + 4)
    out: list[str] = [f"  {label}: {items[0]}"] + [pad + x for x in items[1:]]
    if total > len(items):
        out.append(f"{pad}(+{total - len(items)} more: {more})")
    return out


def _detail(b: dict[str, Any]) -> list[str]:
    """The indented lines of a full block."""
    sid: str = b["id"]
    out: list[str] = []
    if b["goal"]:
        out.append(f"  goal: {b['goal']}")
    if b["entries"]:
        m: dict[str, int] = b["made"]
        facts: list[str] = [
            f"tasks {m['done']} done, {m['dropped']} dropped, {m['open']} open",
            f"{b['active_days']} active days",
        ]
        if b["sessions"]:
            facts.append("sessions " + " ".join(b["sessions"]))
        if b["reopened"]:
            facts.append(f"reopened {b['reopened']}x")
        out.append("  made: " + "; ".join(facts))
    if b["releases"]:
        out.append("  released: " + ", ".join(b["releases"]))
    if b["reason"] and not b["open"]:  # on an open stage it is a pause note
        out.append(f"  ended: {b['reason']}")
    out += _listing(
        "decided",
        [
            f"{d['id']} {d['owner'] or '-'}: {d['title']}{_tag(d)}"
            for d in b["decided"][:TEXT_MAX]
        ],
        b["decided_total"],
        f"rk list --stage {sid} --type decision --all",
    )
    out += _listing(
        "replaced",
        [f"{r['old']} -> {r['new']}" for r in b["replaced"][:TEXT_MAX]],
        b["replaced_total"],
        f"rk show {sid}",
    )
    out += _listing(
        "left open",
        [
            f"{x['id']} {x['title']}" + (" (needs you)" if x["owner"] == "user" else "")
            for x in b["left_open"][:TEXT_MAX]
        ],
        b["left_open_total"],
        f"rk list --stage {sid}",
    )
    if b["files"]:
        have, of = b["files_coverage"]
        shown: list[str] = [
            f"{f['path']} +{f['add']} -{f['del']}" for f in b["files"][:TEXT_MAX]
        ]
        more: int = len(b["files"]) - len(shown) + b["files_more"]
        tail: str = f" (+{more} more files)" if more else ""
        trail: str = f" (file trail: {have} of {of} done tasks)" if have < of else ""
        out.append("  files: " + ", ".join(shown) + tail + trail)
    return out


def _short(b: dict[str, Any]) -> list[str]:
    """Two lines at most: what was made and the best decision."""
    out: list[str] = []
    if b["entries"]:
        m: dict[str, int] = b["made"]
        rel: str = f"; released {', '.join(b['releases'])}" if b["releases"] else ""
        out.append(f"  made: tasks {m['done']} done, {m['dropped']} dropped, "
                   f"{m['open']} open{rel}")
    if b["decided"]:
        d: dict[str, Any] = b["decided"][0]
        more: str = (
            f" (+{b['decided_total'] - 1} decisions)" if b["decided_total"] > 1 else ""
        )
        out.append(f"  key: {d['id']} {_clip(d['title'], 70)}{_tag(d)}{more}")
    return out


def _releases_line(story: dict[str, Any], everything: bool) -> str:
    """`releases: 0.2.10 2026-12-01 (D-223) | 0.2.9 ... | +2: rk story --all;
    since 0.2.10: 14 done, 9 decisions`; newest first."""
    rel: list[dict[str, Any]] = story["releases"]
    if not rel:
        return "releases: none marked (rk set <ID> --milestone <name>)"
    shown: list[dict[str, Any]] = rel if everything else rel[:RELEASES_SHOWN]
    parts: list[str] = [f"{r['name']} {r['date']} ({r['id']})" for r in shown]
    if len(rel) > len(shown):
        parts.append(f"+{len(rel) - len(shown)}: rk story --all")
    sr: dict[str, Any] = story["since_release"]
    n: int = sr["decisions"]
    return (f"releases: {' | '.join(parts)}; since {sr['name']}: {sr['done']} done, "
            f"{n} decision" + ("" if n == 1 else "s"))


def render_text(story: dict[str, Any], full: bool = False) -> str:
    """The story as text, stages in ledger order (oldest first). Open stages and
    the newest closed one in full, the next six in two lines, older ones as their
    first line; `full` (or a `--stage` query) prints every block in full, with
    every release."""
    stages: list[dict[str, Any]] = story["stages"]
    one: bool = bool(story["query"]["stage"])
    everything: bool = full
    full = full or one
    closed: list[str] = [b["id"] for b in stages if not b["open"] and b["entries"]]
    newest: list[str] = closed[::-1]  # newest first
    level: dict[str, int] = {}
    for k, sid in enumerate(newest):
        level[sid] = 2 if k < TEXT_FULL_CLOSED else 1 if k < (
            TEXT_FULL_CLOSED + TEXT_SHORT_CLOSED) else 0
    out: list[str] = []
    p: dict[str, Any] = story["project"]
    if not one:
        out.append(
            f"story: {p['stages']} stages, {p['entries']} entries, "
            f"{p['first'] or '?'} .. {p['last'] or '?'}, {p['active_days']} active "
            f"days, {p['sessions']} sessions"
        )
        out.append(_releases_line(story, everything))
        out += _now_text(story["now"])
        out.append("")
    for b in stages:
        out.append(first_line(b))
        lv: int = 2 if (full or b["open"]) else level.get(b["id"], 0)
        if lv == 2:
            out += _detail(b)
        elif lv == 1:
            out += _short(b)
        elif b["reason"] and b["status"] in ("dropped", "shelved"):
            out.append(f"  ended: {b['reason']}")  # why it never ran
    u: dict[str, Any] = story["unstaged"]
    if u["entries"] and not one:
        kinds: str = ", ".join(f"{n} {k}" for k, n in u["by_type"].items())
        out.append(f"unstaged: {u['entries']} entries: {kinds} (rk list --all)")
        out += [f"  {x['id']} {x['status']} {x['title']}" for x in u["items"]]
    if not one:
        out.append("")
        out.append(
            "read an entry: rk show <ID>; one stage in full: rk story --stage S-n; "
            "as a page: rk story --format html, or /story in rk ui"
        )
    return "\n".join(out) + "\n"


def _now_text(now: dict[str, Any]) -> list[str]:
    out: list[str] = ["now:"]
    for s in now["stages"]:
        who: str = (
            f"claimed by {s['claim8']}" + (f" since {s['since']}" if s["since"] else "")
            if s["claim"] else "not claimed"
        )
        out.append(f"  {s['id']} {s['title']}: {who}")
        for r in s["running"]:
            out.append(f"    running {r['id']} {r['owner'] or '-'}: {r['title']}")
        if s["running_total"] > len(s["running"]):
            out.append(f"    (+{s['running_total'] - len(s['running'])} more running)")
        for r in s["needs_you"]:
            out.append(f"    needs you {r['id']}: {r['title']}")
    for r in now["other_running"]:
        out.append(f"  running {r['id']} {r['owner'] or '-'}: {r['title']}"
                   f" (stage {r['stage'] or '-'})")
    if now["planned"]:
        out.append("  planned: " + ", ".join(
            f"{x['id']} {x['title']}" for x in now["planned"]))
    if len(out) == 1:
        out.append("  nothing open")
    return out


# ---- html ------------------------------------------------------------------

CSS: str = """
:root{color-scheme:light dark;--fg:#1c1c1c;--bg:#fafaf8;--mute:#6a6a66;--line:#d8d6cf;
--card:#fff;--acc:#2a5db0;--ok:#3a7d44;--warn:#b5651d;--bar:#9db7e0;--pin:#8a4fd0}
@media (prefers-color-scheme:dark){:root{--fg:#e6e6e2;--bg:#161618;--mute:#9a9a94;
--line:#34343a;--card:#1e1e22;--acc:#7aa7ec;--ok:#74c083;--warn:#e0a060;--bar:#3e5c8f;
--pin:#b48af0}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}
main{max-width:70rem;margin:0 auto;padding:1rem 1.2rem 4rem}
h1{font-size:1.5rem;margin:.4rem 0}h2{font-size:1.15rem;margin:2rem 0 .6rem;
border-bottom:1px solid var(--line);padding-bottom:.2rem}h3{font-size:1rem;
margin:1.4rem 0 .4rem;color:var(--mute)}
code,.id{font:13px ui-monospace,monospace}a.id{color:var(--acc);text-decoration:none}
a.id:hover{text-decoration:underline}.mute{color:var(--mute)}
.card{background:var(--card);border:1px solid var(--line);border-radius:6px;
padding:.6rem .9rem;margin:.6rem 0}
.live{border-left:4px solid var(--ok)}.wait{border-left:4px solid var(--warn)}
details.stage{background:var(--card);border:1px solid var(--line);border-radius:6px;
margin:.5rem 0}details.stage>summary{cursor:pointer;padding:.5rem .8rem;
list-style-position:inside}
details.stage[open]>summary{border-bottom:1px solid var(--line)}
.body{padding:.4rem .9rem .7rem}dl{display:grid;grid-template-columns:7.5rem 1fr;
gap:.2rem .8rem;margin:.3rem 0}dt{color:var(--mute)}dd{margin:0}
ul{margin:.1rem 0;padding-left:1.1rem}li{margin:.1rem 0}
.tag{font-size:12px;color:var(--mute)}.st-done{color:var(--ok)}
.st-open{color:var(--warn)}
.st-planned,.st-dropped,.st-shelved,.st-superseded{color:var(--mute)}
.pin{font-size:11px;font-weight:600;color:#fff;background:var(--pin);
border-radius:3px;padding:0 .35rem}
.rel{font-size:12px;font-weight:600;border:1px solid var(--ok);color:var(--ok);
border-radius:3px;padding:0 .35rem}
.rels{display:flex;flex-wrap:wrap;gap:.5rem;margin:.4rem 0}
.rels .card{margin:0;padding:.3rem .7rem}
.strip{position:relative;margin:.6rem 0;border:1px solid var(--line);border-radius:6px;
background:var(--card);padding:.4rem 0}.row{position:relative;height:16px;margin:2px 0}
.row a{position:absolute;top:0;height:14px;border-radius:3px;background:var(--bar);
font-size:10px;line-height:14px;color:#fff;overflow:hidden;white-space:nowrap;
text-decoration:none;padding:0 3px;min-width:6px}.row a.open{background:var(--ok)}
.axis{display:flex;justify-content:space-between;font-size:11px;color:var(--mute);
padding:0 .4rem}
"""


def _e(text: object) -> str:
    return html.escape(str(text), quote=True)


def _id(eid: str, links: bool) -> str:
    """An entry id a human can find: a link into the viewer, or plain code."""
    t: str = _e(eid)
    if links:
        return f'<a class="id" href="/#/{t}" title="rk show {t}">{t}</a>'
    return f'<code class="id" title="rk show {t}">{t}</code>'


def _items(lst: list[dict[str, Any]], links: bool, show: str = "") -> str:
    out: list[str] = []
    for x in lst:
        tags: str = " ".join(
            '<span class="pin">pin</span>' if t == "pin"
            else f'<span class="tag">{_e(t)}</span>'
            for t in _tags(x)
        )
        out.append(
            f"<li>{_id(x['id'], links)} <span class=\"mute\">{_e(x['owner'] or '-')}"
            f"</span> {_e(x['title'])}"
            f"{' ' + tags if tags else ''}"
            f"{' <b>needs you</b>' if show == 'wait' and x['owner'] == 'user' else ''}"
            "</li>"
        )
    return "<ul>" + "".join(out) + "</ul>" if out else ""


def _more(shown: int, total: int, cmd: str) -> str:
    if total <= shown:
        return ""
    return (f'<p class="tag">+{total - shown} more: '
            f"<code>{_e(cmd)}</code></p>")


def _head(b: dict[str, Any], links: bool) -> str:
    """The first line of a stage, as markup (id, title, window, status, counts)."""
    win: str = (
        f"{_e(b['from'])} .. {_e(b['to'])}" if b["from"] else "no dates"
    )
    kinds: str = ", ".join(f"{n} {_e(p)}" for p, n in b["by_type"].items())
    claim: str = f", claimed {_e(b['claim8'])}" if b["open"] and b["claim8"] else ""
    rels: str = "".join(
        f' <span class="rel">release {_e(r)}</span>' for r in b["releases"])
    return (
        f"{_id(b['id'], links)} <b>{_e(b['title'])}</b> "
        f"<span class=\"mute\">({win}, <span class=\"st-{_e(b['status'])}\">"
        f"{_e(b['status'])}</span>{claim})</span>{rels}"
        + (f" <span class=\"tag\">{b['entries']} entries: {kinds}</span>"
           if b["entries"] else "")
    )


def _body(b: dict[str, Any], links: bool) -> str:
    sid: str = b["id"]
    rows: list[tuple[str, str]] = []
    if b["goal"]:
        rows.append(("goal", _e(b["goal"])))
    if b["entries"]:
        m: dict[str, int] = b["made"]
        facts: list[str] = [
            f"tasks {m['done']} done, {m['dropped']} dropped, {m['open']} open",
            f"{b['active_days']} active days",
        ]
        if b["sessions"]:
            facts.append("sessions " + " ".join(
                f"<code>{_e(s)}</code>" for s in b["sessions"]))
        if b["reopened"]:
            facts.append(f"reopened {b['reopened']}x")
        rows.append(("made", "; ".join(facts)))
    if b["releases"]:
        rows.append(("released", " ".join(
            f'<span class="rel">{_e(r)}</span>' for r in b["releases"])))
    if b["reason"] and not b["open"]:
        rows.append(("ended", _e(b["reason"])))
    if b["decided"]:
        rows.append(("decided", _items(b["decided"], links) + _more(
            len(b["decided"]), b["decided_total"],
            f"rk list --stage {sid} --type decision --all")))
    if b["replaced"]:
        rows.append(("replaced", "<ul>" + "".join(
            f"<li>{_id(r['old'], links)} &rarr; {_id(r['new'], links)}</li>"
            for r in b["replaced"]) + "</ul>" + _more(
                len(b["replaced"]), b["replaced_total"], f"rk show {sid}")))
    if b["left_open"]:
        rows.append(("left open", _items(b["left_open"], links, "wait") + _more(
            len(b["left_open"]), b["left_open_total"], f"rk list --stage {sid}")))
    if b["files"]:
        have, of = b["files_coverage"]
        trail: str = f" (file trail: {have} of {of} done tasks)" if have < of else ""
        rows.append(("files", "<ul>" + "".join(
            f"<li><code>{_e(f['path'])}</code> <span class=\"tag\">+{f['add']} "
            f"-{f['del']}</span></li>" for f in b["files"]) + "</ul>"
            + (f'<p class="tag">+{b["files_more"]} more files</p>'
               if b["files_more"] else "") + _e(trail)))
    rows.append(("more", f"<code>rk story --stage {_e(sid)}</code> &middot; "
                         f"<code>rk list --stage {_e(sid)} --all</code>"))
    return ('<div class="body"><dl>' + "".join(
        f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl></div>")


def _strip(stages: list[dict[str, Any]], last: str) -> str:
    """Stage bars on one time axis, newest stages (STRIP_STAGES at most)."""
    dated: list[dict[str, Any]] = [b for b in stages if b["from"]][-STRIP_STAGES:]
    if not dated:
        return ""
    ords: list[int] = [
        datetime.date.fromisoformat(b["from"]).toordinal() for b in dated
    ]
    end_day: str = max([b["to"] or last or b["from"] for b in dated] + [last])
    lo: int = min(ords)
    hi: int = max(datetime.date.fromisoformat(end_day).toordinal(), lo + 1)
    span: int = hi - lo
    rows: list[str] = []
    for b, o in zip(dated, ords):
        stop: int = datetime.date.fromisoformat(
            b["to"] or end_day
        ).toordinal()
        left: float = (o - lo) * 100.0 / span
        width: float = max((stop - o) * 100.0 / span, 0.8)
        cls: str = "open" if b["open"] else "done"
        rows.append(
            f'<div class="row"><a class="{cls}" href="#stage-{_e(b["id"])}" '
            f'style="left:{left:.2f}%;width:{width:.2f}%" '
            f'title="{_e(b["id"])} {_e(b["title"])} {_e(b["from"])} .. '
            f'{_e(b["to"] or "now")}">{_e(b["id"])}</a></div>'
        )
    first: str = datetime.date.fromordinal(lo).isoformat()
    return (
        '<div class="strip" aria-label="stages on a time axis">'
        + "".join(rows)
        + f'<div class="axis"><span>{_e(first)}</span><span>{_e(end_day)}</span>'
        "</div></div>"
    )


def _releases_html(story: dict[str, Any], links: bool) -> str:
    """The Releases strip: one card per release, newest first, with its date, its
    entry and the stage it belongs to; and what happened since the newest."""
    rel: list[dict[str, Any]] = story["releases"]
    if not rel:
        return ('<section id="releases"><h2>Releases</h2><p class="mute">No release '
                "marked. Mark one with <code>rk set &lt;ID&gt; --milestone "
                "&lt;name&gt;</code>.</p></section>")
    cards: str = "".join(
        '<div class="card"><span class="rel">' + _e(r["name"]) + "</span> "
        f"{_e(r['date'])} {_id(r['id'], links)}"
        + (f' <a class="id" href="#stage-{_e(r["stage"])}">{_e(r["stage"])}</a>'
           if r["stage"] else "")
        + "</div>"
        for r in rel[:HTML_MONTHS]
    )
    more: str = (f'<p class="tag">+{len(rel) - HTML_MONTHS} older: '
                 "<code>rk story --all</code></p>" if len(rel) > HTML_MONTHS else "")
    sr: dict[str, Any] = story["since_release"]
    n: int = sr["decisions"]
    return (
        f'<section id="releases"><h2>Releases</h2><div class="rels">{cards}</div>'
        f'{more}<p class="mute">Since {_e(sr["name"])}: {sr["done"]} '
        f'{"task" if sr["done"] == 1 else "tasks"} done, '
        f'{n} decision{"" if n == 1 else "s"}.</p></section>'
    )


def _now_html(now: dict[str, Any], links: bool) -> str:
    out: list[str] = ['<section id="now"><h2>Now</h2>']
    for s in now["stages"]:
        who: str = (
            f"claimed by <code>{_e(s['claim8'])}</code>"
            + (f" since {_e(s['since'])}" if s["since"] else "")
            if s["claim"] else "not claimed by a session"
        )
        out.append(
            f'<div class="card live" id="stage-{_e(s["id"])}">'
            f"{_id(s['id'], links)} <b>{_e(s['title'])}</b> "
            f'<span class="mute">{who}</span>'
        )
        if s["running"]:
            out.append("<h3>Running</h3>" + _items(s["running"], links) + _more(
                len(s["running"]), s["running_total"],
                f"rk list --stage {s['id']} --status running"))
        else:
            out.append('<p class="mute">nothing running</p>')
        if s["needs_you"]:
            out.append('<h3>Waiting for you</h3>' + _items(
                s["needs_you"], links) + _more(
                    len(s["needs_you"]), s["needs_you_total"],
                    f"rk list --stage {s['id']} --owner user"))
        if s["decided"]:
            out.append("<h3>Decided (pinned first)</h3>" + _items(
                s["decided"], links) + _more(
                    len(s["decided"]), s["decided_total"],
                    f"rk list --stage {s['id']} --type decision --all"))
        out.append("</div>")
    if now["other_running"]:
        out.append('<div class="card live"><h3>Running outside an open stage</h3>'
                   + _items(now["other_running"], links) + "</div>")
    if not now["stages"] and not now["other_running"]:
        out.append('<p class="mute">no stage is open</p>')
    if now["planned"]:
        out.append('<div class="card"><h3>Planned</h3><ul>' + "".join(
            f"<li>{_id(x['id'], links)} {_e(x['title'])}</li>"
            for x in now["planned"]) + "</ul></div>")
    out.append("</section>")
    return "".join(out)


def _month(b: dict[str, Any]) -> str:
    return (b["to"] or b["from"] or b["last"])[:7] or "undated"


def render_html(story: dict[str, Any], app_links: bool = True) -> str:
    """One self-contained page: summary, releases, time strip, the now block, then
    the closed stages newest first by month; older stages fold, the oldest months
    to one line. `app_links`: ids link to the viewer (`/#/<ID>`); without them
    (a saved file) an id is text with `rk show <ID>` as its hint."""
    p: dict[str, Any] = story["project"]
    stages: list[dict[str, Any]] = story["stages"]
    # newest month first, inside a month the later stage first (sorted is stable)
    past: list[dict[str, Any]] = sorted(
        [b for b in stages if not b["open"] and b["status"] != "planned"][::-1],
        key=_month, reverse=True,
    )
    by_month: dict[str, list[dict[str, Any]]] = {}
    for b in past:
        by_month.setdefault(_month(b), []).append(b)
    months: list[str] = list(by_month)  # newest first: past is newest first
    parts: list[str] = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>Project story</title><style>{CSS}</style></head><body><main>",
        "<h1>Project story</h1>",
        f'<p class="mute">{p["stages"]} stages, {p["entries"]} entries, '
        f'{_e(p["first"] or "?")} .. {_e(p["last"] or "?")}, {p["active_days"]} '
        f'active days, {p["sessions"]} sessions. Find any entry with '
        "<code>rk show &lt;ID&gt;</code>"
        + (" or click its id." if app_links else ".") + "</p>",
        _releases_html(story, app_links),
        _strip(stages, p["last"]),
        _now_html(story["now"], app_links),
        '<section id="past"><h2>Past stages, newest first</h2>',
    ]
    shown: int = 0
    if not past:
        parts.append('<p class="mute">no closed stage yet</p>')
    for k, mo in enumerate(months):
        group: list[dict[str, Any]] = by_month[mo]
        if k >= HTML_MONTHS:  # one line per old month
            ids: str = ", ".join(_id(b["id"], app_links) for b in group)
            n: int = sum(b["entries"] for b in group)
            parts.append(f'<p><b>{_e(mo)}</b> {ids} <span class="tag">{n} entries'
                         "</span></p>")
            continue
        parts.append(f"<h3>{_e(mo)}</h3>")
        for b in group:
            op: str = " open" if shown < HTML_OPEN_CLOSED else ""
            shown += 1
            parts.append(
                f'<details class="stage" id="stage-{_e(b["id"])}"{op}>'
                f"<summary>{_head(b, app_links)}</summary>"
                f"{_body(b, app_links)}</details>"
            )
    u: dict[str, Any] = story["unstaged"]
    if u["entries"]:
        kinds: str = ", ".join(f"{n} {_e(k)}" for k, n in u["by_type"].items())
        parts.append(f'<p class="mute">Without a stage: {u["entries"]} entries '
                     f"({kinds}). <code>rk list --all</code></p>"
                     + _items(u["items"], app_links))
    parts.append("</section></main></body></html>\n")
    return "".join(parts)


# ---- cli -------------------------------------------------------------------


def _since(value: str) -> str:
    if value == "":  # the default
        return value
    if not DAY_RE.match(value):
        raise argparse.ArgumentTypeError(f"want YYYY-MM-DD, got {value!r}")
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a day: {value!r}") from None
    return value


def main(argv: list[str]) -> int:
    """`rk story ...`; `argv[0]` is the command name when rk.py passes it."""
    if argv and argv[0] in COMMANDS:
        argv = argv[1:]
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk story",
        description="How the project evolved, stage by stage, and where it is "
        "now. Reads the ledger's index; writes nothing.",
    )
    p.add_argument("--repo", type=Path, help="dir holding pm/ledger.jsonl")
    p.add_argument("--stage", default="", metavar="S-n",
                   help="one stage, in full")
    p.add_argument("--since", type=_since, default="", metavar="YYYY-MM-DD",
                   help="only stages open, planned or active since that day")
    p.add_argument("--format", choices=("text", "json", "html"), default="text")
    p.add_argument("--full", "--all", dest="full", action="store_true",
                   help="every stage in full, every release (text)")
    a: argparse.Namespace = p.parse_args(argv)
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    try:
        repo: Path = (
            ledger.find_repo(a.repo, explicit=True) if a.repo
            else ledger.find_repo(Path.cwd())
        )
        con: sqlite3.Connection = _sibling("rk_index", "rkindex.py").open_index(repo)
        try:
            data: dict[str, Any] = build(con, a.stage, a.since)
        finally:
            con.close()
    except ledger.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if a.stage and not data["stages"]:
        print(f"error: no stage {a.stage}", file=sys.stderr)
        return 1
    if a.format == "json":
        print(json.dumps(data))
    elif a.format == "html":
        sys.stdout.write(render_html(data, app_links=False))
    else:
        sys.stdout.write(render_text(data, full=a.full))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""List, show, search, recent, render.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import json
import posixpath
import re
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from research_kit.scripts import ledger

DRAFT_KEYS: tuple[str, ...] = ("result_key", "check_key")  # `_checks_another`
LIST_LIMIT: int = 30
LIST_MAX_BYTES: int = 2600  # proposed bound (spec 9), pinned by test_list_size_bound


# ---- views ------------------------------------------------------------------


def _list_key(
    state: dict[str, ledger.model.Entry], e: ledger.model.Entry
) -> tuple[int, int, tuple[int, int, str, int]]:
    """Shown open before the rest (D-56); within each: stages, handoffs, owner
    user, the rest."""
    group: int = (
        0 if e.type == "stage"
        else 1 if e.type == "handoff"
        else 2 if e.owner == "user"
        else 3
    )
    return (
        0 if ledger.status._shown_open(state, e) else 1,
        group,
        ledger.status._sort_key(e),
    )


def _more(k: int) -> str:
    return f"+{k} more: narrow with --type/--owner/--stage, or --limit 0"


def list_rows(
    state: dict[str, ledger.model.Entry],
    *,
    type_: str | None,
    owner: str | None,
    stage: str | None,
    include_closed: bool,
    status: str | None = None,
) -> tuple[list[ledger.model.Entry], list[ledger.model.Entry]]:
    """The selection of `rk list`, before its limit: (the shown-open entries,
    the entries the list shows, in its order). `list --json` uses it too."""
    rows: list[ledger.model.Entry] = [
        e
        for e in state.values()
        if (type_ is None or e.type == type_)
        and (owner is None or e.owner == owner)
        and (stage is None or e.stage == stage)
        and (status is None or ledger.status._has_status(state, e, status))
    ]
    # D-56
    opens: list[ledger.model.Entry] = [
        e for e in rows if ledger.status._shown_open(state, e)
    ]
    # --stage: its entries too
    listed: list[ledger.model.Entry] = opens if stage is None else [
        e for e in rows if ledger.model._is_open(e)
    ]
    shown: list[ledger.model.Entry] = sorted(
        rows if include_closed or status is not None else listed,
        key=lambda e: _list_key(state, e),
    )
    if status in ("planned", "shelved"):  # each stage, then its entries (D-56)
        order: list[str] = (
            # queue order
            [x.id for x in ledger.status._queue(state)] if status == "planned"
            else [x.id for x in shown if x.type == "stage"]
        )

        def at(e: ledger.model.Entry) -> tuple[int, int]:
            anchor: str = e.id if e.type == "stage" else e.stage
            pos: int = order.index(anchor) if anchor in order else len(order)
            return (pos, 0 if e.type == "stage" else 1)

        shown.sort(key=at)  # stable: the list order within one stage
    return opens, shown


def format_list(
    state: dict[str, ledger.model.Entry],
    now: datetime,
    *,
    type_: str | None,
    owner: str | None,
    stage: str | None,
    limit: int,
    include_closed: bool,
    status: str | None = None,
    own: str,
) -> str:
    opens, shown = list_rows(
        state, type_=type_, owner=owner, stage=stage,
        include_closed=include_closed, status=status,
    )
    fc: dict[str, str] = ledger.status._forecast(state)
    # --status of a not-open status: its own head, counts in list order (DB-41)
    closed_view: bool = (
        status is not None and status not in ledger.constants.OPEN_STATUSES
    )
    counts: dict[str, int] = {}
    for e in shown if closed_view else sorted(opens, key=ledger.status._sort_key):
        counts[e.type] = counts.get(e.type, 0) + 1
    running: int = sum(
        1 for e in opens if ledger.status.shown_status(state, e) == "running"
    )
    staged: int = sum(1 for e in opens if e.status == "staged")
    parts: list[str] = [f"{t} {c}" for t, c in counts.items()]
    head: str = ""
    for k in range(len(parts), -1, -1):  # within LINE_MAX, cut between counts
        shown_parts: list[str] = parts[:k] + (["..."] if k < len(parts) else [])
        if closed_view:
            head = f"{status} {len(shown)}"
        else:
            head = f"open {len(opens)} (running {running}"
            head += f", staged {staged})" if staged else ")"
        head += ": " + ", ".join(shown_parts) if shown_parts else ""
        if len(head) <= ledger.constants.LINE_MAX:
            break
    lines: list[str] = [head]
    unfiltered: bool = type_ is None and owner is None and stage is None
    planned: str = (
        ledger.status._planned_line(state) if unfiltered and status is None else ""
    )
    if planned:  # line 2: the session-start hook prints this list as it is
        lines.append(planned)
    cap: list[ledger.model.Entry] = shown[:limit] if limit else shown
    sw: int = max(  # DB-111 F6: the status column fits `running <sid8>`
        [7, *(len(ledger.status._shown_with_claim(state, e)) for e in cap)]
    )
    for e in cap:
        title: str = ("[imp] " if ledger.model._imported(e) else "") + e.title
        if e.status == "planned":  # forecast and entries, as in STATUS.md (D-56)
            m: int = ledger.status._open_entries(state, e)
            title = f"{fc.get(e.id, '~?')} {title} ({m} entr{'y' if m == 1 else 'ies'})"
        word: str = ledger.status._line_word(
            e, ledger.status._shown_with_claim(state, e), own
        )
        lines.append(
            ledger.status._clip(
                f"{e.id:<5} {word:<{sw}} {e.owner[:8]:<8} "
                f"{ledger.status.age(ledger.status._since(e), now):>4}  {title}"
            )
        )
    if len(cap) < len(shown):
        lines.append(_more(len(shown) - len(cap)))
    return "\n".join(lines)


def entry_json(
    state: dict[str, ledger.model.Entry], e: ledger.model.Entry
) -> dict[str, object]:
    """JSON-OUT: every field of the entry plus `shown`, the status to display;
    the object `rk ui` serves in /api/ledger `entries[]` (a new `Entry` field
    shows up in both by itself)."""
    return {**asdict(e), "shown": ledger.status.shown_status(state, e)}


FIELD_ALIAS: dict[str, str] = {"label": "legacy_id"}  # show prints it as label


def field_lines(
    state: dict[str, ledger.model.Entry], e: ledger.model.Entry, name: str
) -> list[str]:
    """T-422 `show --field NAME`: the value of one field of `e` as plain lines (a
    list: one item per line; a file or other object: one JSON line each; empty:
    no line). The names are those of `show --json`, plus `label` and the keys
    an entry keeps beside them (reason, milestone, pin, ...)."""
    d: dict[str, object] = entry_json(state, e)
    extra: object = d.pop("extra", {})
    more: dict[str, object] = dict(extra) if isinstance(extra, dict) else {}
    more.update(ledger.record.stage_texts(e))
    more["checked"] = ledger.status.proof(e)  # worked out, as show prints them
    if e.type == "decision":
        more["state"] = ledger.status.decision_state(state, e)
    key: str = FIELD_ALIAS.get(name, name)
    if key in d:
        v: object = d[key]
    elif key in more:
        v = more[key]
    elif name in (  # known, not set here
        "label", "reason", "milestone", "pin", "then", "because", "rejected", "state",
        "next", *ledger.constants.STAGE_FIELDS,
    ):
        v = None
    else:
        known: list[str] = sorted({*d, *more, "label"} - {"lines"})
        raise ledger.model.LedgerError(
            f"--field {name}: no such field; known: {', '.join(known)}"
        )
    if v is None or v == "" or v == []:
        return []
    if isinstance(v, list):
        return [x if isinstance(x, str) else json.dumps(x) for x in v]
    if isinstance(v, (dict, bool)):
        return [json.dumps(v)]
    return str(v).splitlines() or [""]


def _print_json(entries: list[dict[str, object]]) -> None:
    """`--json`: one line, one ASCII object `{"entries": [...]}`, nothing else."""
    print(json.dumps({"entries": entries}))


def _cmd_list(a: argparse.Namespace) -> int:
    repo: Path = ledger.inputs._repo(a)
    state: dict[str, ledger.model.Entry] = ledger.store.load(repo)
    typ: str | None = (
        ledger.model.check_type(a.type, ledger.model.known_types(repo))
        if a.type
        else None
    )
    stage: str | None = (
        ledger.model.resolve(state, a.stage, stage=True) if a.stage else None
    )
    if a.json:  # the text list's selection; cut only by an explicit --limit
        _, shown = list_rows(
            state, type_=typ, owner=a.owner, stage=stage,
            include_closed=a.all, status=a.status,
        )
        cut: int = (
            ledger.inputs._nonneg(a.limit, "--limit") if a.limit is not None else 0
        )
        _print_json([entry_json(state, e) for e in (shown[:cut] if cut else shown)])
        return 0
    print(
        format_list(
            state,
            datetime.now().astimezone(),
            type_=typ,
            owner=a.owner,
            stage=stage,
            limit=ledger.inputs._nonneg(
                LIST_LIMIT if a.limit is None else a.limit, "--limit"
            ),
            include_closed=a.all,
            status=a.status,
            own=ledger.model.own_event(repo),
        )
    )
    return 0


def _val(v: object) -> str:
    s: str = v if isinstance(v, str) else json.dumps(v)
    return s.replace("\n", "\\n")[:60]


def _meta(ev: dict[str, object]) -> str:
    """kit, sid and rules of an event as one line ('' when it has none)."""
    parts: list[str] = []
    for k in ("kit", "sid", "rules"):
        v: object = ev.get(k)
        if k == "rules" and isinstance(v, dict):
            v = ",".join(f"{f}:{s}" for f, s in v.items()) or "none"
        if v is not None:
            parts.append(f"{k}={v if isinstance(v, str) else json.dumps(v)}")
    return " ".join(parts)


def _cmd_show(a: argparse.Namespace) -> int:
    repo: Path = ledger.inputs._repo(a)
    events: list[tuple[int, dict[str, object]]] = ledger.store.read_events(repo)
    state: dict[str, ledger.model.Entry] = ledger.model.fold(events)
    # all or none
    entries: list[ledger.model.Entry] = [
        ledger.inputs._entry(state, ref) for ref in a.id
    ]
    if a.json:  # JSON-OUT: argument order, no history (the events are the ledger)
        _print_json([entry_json(state, e) for e in entries])
        return 0
    if a.field is not None:  # T-422: one field per entry, an id line when several
        blocks: list[list[str]] = [field_lines(state, e, a.field) for e in entries]
        for e, lines in zip(entries, blocks):
            if len(entries) > 1:
                print(f"{e.id}:")
            for line in lines:
                print(line)
        return 0
    from research_kit.scripts import notes  # here: it imports this module

    own: str = ledger.model.own_event(repo)
    for i, e in enumerate(entries):
        if i:
            print()
        _show_one(e, state, events, notes.show_lines(repo, e.id, state), own)
    return 0


def _work_line(e: ledger.model.Entry) -> str:
    """`branch t/T-1, commits a1b2c3d, ...` of an entry with traced files."""
    parts: list[str] = [f"branch {e.branch}"] * bool(e.branch)
    parts += [f"commits {', '.join(e.commits)}"] * bool(e.commits)
    return "; ".join(parts) or "no branch or commit"


def _file_line(x: dict[str, object]) -> str:
    """One file of the `files:` block of show, like `git diff --stat`: status
    letter, path (`old -> new` for a rename), +add -del or `binary`."""
    name: str = f"{x['old']} -> {x['path']}" if x["status"] == "R" else str(x["path"])
    count: str = "binary" if x["add"] == -1 else f"+{x['add']} -{x['del']}"
    at: str = f" ({x['commit']})" if x["commit"] else ""
    return f"  {x['status']} {name}  {count}{at}"


def _paused_reason(
    e: ledger.model.Entry, events: list[tuple[int, dict[str, object]]]
) -> bool:
    """`e`'s reason was set by rk stage-unclaim: the last line that sets a
    reason is followed by an empty claim (blind9 3: show prints it only while
    the stage is `unclaimed`)."""
    mine: list[dict[str, object]] = [ev for _, ev in events if ev.get("id") == e.id]
    k: int = max(
        (i for i, ev in enumerate(mine)
         if isinstance(f := ev.get("f"), dict) and "reason" in f),
        default=-1,
    )
    nxt: dict[str, object] | None = mine[k + 1] if 0 <= k < len(mine) - 1 else None
    return nxt is not None and nxt.get("ev") == "claim" and nxt.get("f") == {
        "session": ""
    }


def _show_one(
    e: ledger.model.Entry,
    state: dict[str, ledger.model.Entry],
    events: list[tuple[int, dict[str, object]]],
    notes: list[str],
    own: str,
) -> None:
    hide: str = "" if e.unclaimed or not _paused_reason(e, events) else "reason"
    more: dict[str, str | bool] = {**e.extra, "checked": ledger.status.proof(e)}
    if e.type == "decision":  # D-636: also when an older kit logged it
        more = {
            "then": ledger.constants.NOT_RECORDED,
            "because": ledger.constants.NOT_RECORDED,
            **more,
            "state": ledger.status.decision_state(state, e),
        }
    for k in ("checked", "changes"):  # changes: empty after a --commit-drop
        if not more.get(k, True):
            del more[k]
    if e.type == "stage":  # T-508
        more = {
            **{
                k: v
                for k, v in more.items()
                if k not in ledger.constants.STAGE_FIELDS + DRAFT_KEYS
            },
            **ledger.record.stage_texts(e),
        }
    fields: list[tuple[str, str]] = [  # the legacy_id field shows as label
        ("id", e.id),
        ("label", str(e.extra.get("legacy_id", ""))),
        ("type", e.type),
        ("title", e.title),
        *([("desc", e.desc.replace("\n", "\\n"))] if e.desc else []),
        ("status", e.status),
        *(  # D-56: one line when the shown status differs; R4: a claimed stage
            [
                (
                    "shown",
                    f"running {ledger.model.sid_token(e.claim)} (claimed by session "
                    f"{e.claim})",
                )
            ]
            if e.claim
            else [("shown", f"{s} (stage {e.stage} is {s})")]
            if (s := ledger.status.shown_status(state, e)) != e.status
            else []
        ),
        ("owner", e.owner),
        ("stage", e.stage),
        ("note", e.note.replace("\n", "\\n")),
        ("links", ", ".join(e.links)),
        ("refs", ", ".join(e.refs)),
        ("created", e.created),
        ("updated", e.updated),
        *(
            (k, str(v).replace("\n", "\\n"))
            for k, v in more.items()
            if k not in ("legacy_id", hide) and (k != "queue" or e.status == "planned")
        ),
    ]
    for k, v in fields:
        print(f"{k}: {v}")
    for other in state.values():
        if e.id in ledger.model.numbers_before(other):
            until: str = str(other.extra["was"]).partition(" until ")[2]
            print(f"also {e.id} until {until}: {other.id} {other.title}")
    if e.files or e.branch or e.commits:
        print(f"files: ({_work_line(e)})")
        for changed in e.files:
            print(_file_line(changed))
    linked: list[str] = ledger.model._union(
        e.links, [x.id for x in state.values() if e.id in x.links]
    )
    if linked:
        print("linked:")
        for lid in linked:
            x: ledger.model.Entry | None = state.get(lid)
            word: str = (
                ledger.status._line_word(
                    x, ledger.status._shown_with_claim(state, x), own
                )
                if x
                else ""
            )
            print(
                ledger.status._clip(f"  {lid} {word}: {x.title}")
                if x
                else f"  {lid} unknown"
            )
    for line in notes:  # SHOW-NOTES: the live viewer notes linking this entry
        print(line)
    print("history:")
    held: str = ""  # the last claiming session: an unclaim names it (D-215)
    for _, ev in events:
        if ev.get("id") != e.id:
            continue
        f: object = ev.get("f")
        pairs: str = ", ".join(
            f"{k}={_val(v)}" for k, v in (f.items() if isinstance(f, dict) else [])
        )
        if ev.get("ev") == "claim" and isinstance(f, dict):
            sess: object = f.get("session")
            if sess == "":
                pairs += f" (unclaimed from session {held or '-'})"
            elif isinstance(sess, str):
                held = sess
        print(f"  {ev.get('ts')} {ev.get('who')} {ev.get('ev')} {pairs}")
        meta: str = _meta(ev)
        if meta:
            print(f"    {meta}")


def _names_file(e: ledger.model.Entry, path: str) -> bool:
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


def _cmd_search(a: argparse.Namespace) -> int:
    repo: Path = ledger.inputs._repo(a)
    state: dict[str, ledger.model.Entry] = ledger.store.load(repo)
    typ: str | None = (
        ledger.model.check_type(a.type, ledger.model.known_types(repo))
        if a.type
        else None
    )
    exact: bool = (
        a.source is not None or a.legacy_id is not None or a.file is not None
    )
    if a.text is None and not exact:
        raise ledger.model.LedgerError("search needs TEXT, --source, --label or --file")
    needle: str = (a.text or "").lower()
    path: str | None = None if a.file is None else posixpath.normpath(
        # DB-133: absolute too
        ledger.refs._rel_refs(repo, [a.file], "--file", strict=False)[0]
    )
    if path == ".":
        raise ledger.model.LedgerError(
            "--file needs a file path, not a folder or empty"
        )
    hits: list[
        ledger.model.Entry
    ] = [  # newest first (DB-133): the limit cuts the oldest
        e
        for e in reversed(list(state.values()))
        if (typ is None or e.type == typ)
        and (a.source is None or e.extra.get("source") == a.source)
        and (a.legacy_id is None or e.extra.get("legacy_id") == a.legacy_id)
        and (path is None or _names_file(e, path))
        and any(
            needle in str(s).lower()
            for s in (
                e.title,
                e.note,
                e.desc,
                e.extra.get("legacy_id", ""),
                e.extra.get("source", ""),
            )
        )
    ]
    limit: int = ledger.inputs._nonneg(a.limit, "--limit")
    cap: list[ledger.model.Entry] = hits[:limit] if limit else hits
    own: str = ledger.model.own_event(repo)
    for e in cap:
        src: str = f" [src {e.extra['source']}]" if ledger.model._imported(e) else ""
        word: str = ledger.status._line_word(
            e, ledger.status._shown_with_claim(state, e), own
        )
        print(f"{e.id} {word}: {e.title}{src}")
    if len(cap) < len(hits):
        print(_more(len(hits) - len(cap)))
    from research_kit.scripts import recall

    # a search of this session: its next question may be asked (D-640)
    recall.note_search(repo, ledger.model.session_id())
    return 0


def _cmd_recent(a: argparse.Namespace) -> int:
    repo: Path = ledger.inputs._repo(a)
    events: list[tuple[int, dict[str, object]]] = ledger.store.read_events(repo)
    state: dict[str, ledger.model.Entry] = ledger.model.fold(events)
    if a.n < 1:
        raise ledger.model.LedgerError("-n must be at least 1")
    own: str = ledger.model.own_event(repo)
    seen: set[str] = set()
    for _, ev in reversed(events):
        eid: str = str(ev["id"])
        if eid in seen:
            continue
        seen.add(eid)
        e: ledger.model.Entry = state[eid]
        print(
            ledger.status._clip(
                f"{str(ev['ts'])[:16]} {ev['who']} {ev['ev']} {eid} "
                f"{ledger.status._line_word(e, e.status, own)}: {e.title}"
            )
        )
        if len(seen) == a.n:
            break
    return 0


def _cmd_render(a: argparse.Namespace) -> int:
    repo: Path = ledger.inputs._repo(a)
    state: dict[str, ledger.model.Entry] = ledger.store.append(repo, lambda s: [])
    # D-56
    n: int = sum(1 for e in state.values() if ledger.status._shown_open(state, e))
    print(f"wrote {ledger.constants.STATUS_REL} ({n} open)")
    return 0

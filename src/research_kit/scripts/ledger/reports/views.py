"""rk list, show, search, recent and render: the ledger as text or JSON.

A part of the ledger store: __init__.py lists all of them.

The functions above the commands give lines or objects back; only the commands print.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, persistence, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import sqlite

DRAFT_KEYS: tuple[str, ...] = ("result_key", "check_key")  # `checks_another`
LIST_LIMIT: int = 30
SEARCH_LIMIT: int = 20
FIELD_ALIAS: dict[str, str] = {"label": "legacy_id"}  # show prints it as label

# fields of `show --field` that an entry has only when they were set
MAY_BE_UNSET: tuple[str, ...] = (
    "label", "reason", "milestone", "pin", "then", "because", "rejected", "state",
    "next", "fixes", "fixed_by", "corrections_list", "rests_on", "carries_on",
    ledger.constants.DROPPED, ledger.constants.ANSWERS, *ledger.constants.STAGE_FIELDS,
)

Events = list[tuple[int, dict[str, object]]]  # (line in the file, event)


# ---- what several commands need -----------------------------------------------------
def more_line(k: int) -> str:
    """The last line of a list that was cut by `k` entries."""
    return f"+{k} more: narrow with --type/--owner/--stage, or --limit 0"


def word(state: core.entry.State, e: core.entry.Entry, own: str) -> str:
    """The status of `e` in a line; `own`: `own_event` of the repo."""
    return entry_types.status.line_word(
        e, entry_types.status.shown_with_claim(state, e), own
    )


def _one_line(text: str) -> str:
    """`text` with its line ends written out."""
    return text.replace("\n", "\\n")


def asked_type(a: argparse.Namespace, repo: Path) -> str | None:
    """The type asked for, None for all; refuses one the repo does not know."""
    if not a.type:
        return None
    return project.config.check_type(a.type, project.config.known_types(repo))


def entry_json(state: core.entry.State, e: core.entry.Entry) -> dict[str, object]:
    """JSON-OUT: every field of the entry plus `shown`, the status to display;
    the object `rk ui` serves in /api/ledger `entries[]` (a new `Entry` field
    shows up in both by itself)."""
    return {**asdict(e), "shown": entry_types.status.shown_status(state, e)}


def _print_json(entries: list[dict[str, object]]) -> None:
    """`--json`: one line, one ASCII object `{"entries": [...]}`, nothing else."""
    print(json.dumps({"entries": entries}))


# ---- rk list ------------------------------------------------------------------------
@dataclass(frozen=True)
class Wanted:
    """Which entries rk list was asked for."""

    type: str | None
    owner: str | None
    stage: str | None
    status: str | None
    closed: bool  # --all: also those that are not open

    def has(self, state: core.entry.State, e: core.entry.Entry) -> bool:
        """Whether `e` is of the type, owner, stage and status asked for."""
        return (
            self.type in (None, e.type)
            and self.owner in (None, e.owner)
            and self.stage in (None, e.stage)
            and (
                self.status is None
                or entry_types.status.has_status(state, e, self.status)
            )
        )

    @property
    def not_open(self) -> bool:
        """Whether a status was asked for that is not an open one: such a list has its
        own head, and its counts go in list order (DB-41)."""
        return self.status not in (None, *ledger.constants.OPEN_STATUSES)

    @property
    def everything(self) -> bool:
        """Whether nothing narrows the list."""
        return (self.type, self.owner, self.stage, self.status) == (None,) * 4


def _list_key(
    state: core.entry.State, e: core.entry.Entry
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
        0 if entry_types.status.shown_open(state, e) else 1,
        group,
        entry_types.status.sort_key(e),
    )


def list_rows(
    state: core.entry.State, want: Wanted
) -> tuple[list[core.entry.Entry], list[core.entry.Entry]]:
    """The selection of `rk list`, before its limit: (the shown-open entries,
    the entries the list shows, in its order). `list --json` uses it too."""
    rows: list[core.entry.Entry] = [e for e in state.values() if want.has(state, e)]
    # D-56
    opens: list[core.entry.Entry] = [
        e for e in rows if entry_types.status.shown_open(state, e)
    ]
    shown: list[core.entry.Entry] = opens
    if want.closed or want.status is not None:
        shown = rows
    elif want.stage is not None:  # its entries too, when it is planned or shelved
        shown = [e for e in rows if core.entry.is_open(e)]
    shown = sorted(shown, key=lambda e: _list_key(state, e))
    if want.status in ("planned", "shelved"):
        shown = _by_stage(state, shown, want.status)
    return opens, shown


def _by_stage(
    state: core.entry.State, shown: list[core.entry.Entry], status: str
) -> list[core.entry.Entry]:
    """`shown` with each stage before its entries (D-56): planned stages in the order
    of the queue, others as they stand."""
    stages: list[core.entry.Entry] = (
        entry_types.stage.plan_queue(state)
        if status == "planned"
        else sorted(  # from the state: --type may leave the stages out of `shown`
            entry_types.stage.stages(state, status),
            key=lambda x: _list_key(state, x),
        )
    )
    order: dict[str, int] = {x.id: k for k, x in enumerate(stages)}

    def at(e: core.entry.Entry) -> tuple[int, int]:
        """The place of its stage; the stage itself first, no such stage last."""
        if e.type == "stage":
            return order.get(e.id, len(order)), 0
        return order.get(e.stage, len(order)), 1

    return sorted(shown, key=at)  # stable: the list order within one stage


def _head(
    state: core.entry.State,
    want: Wanted,
    opens: list[core.entry.Entry],
    shown: list[core.entry.Entry],
) -> str:
    """The first line of the list: how many entries, how many of each type; cut
    between two counts to stay within LINE_MAX."""
    start: str = f"{want.status} {len(shown)}"
    counted: list[core.entry.Entry] = shown
    if not want.not_open:
        counted = sorted(opens, key=entry_types.status.sort_key)
        running: int = sum(
            entry_types.status.shown_status(state, e) == "running" for e in opens
        )
        staged: int = sum(e.status == "staged" for e in opens)
        also: str = f", staged {staged}" if staged else ""
        start = f"open {len(opens)} (running {running}{also})"
    parts: list[str] = [f"{t} {n}" for t, n in Counter(e.type for e in counted).items()]
    head: str = f"{start}: {', '.join(parts)}" if parts else start
    while parts and len(head) > ledger.constants.LINE_MAX:
        parts.pop()
        head = f"{start}: {', '.join([*parts, '...'])}"
    return head


def format_list(
    state: core.entry.State, now: datetime, want: Wanted, limit: int, own: str
) -> str:
    """The text of rk list: the head, the planned stages when nothing narrows the list,
    at most `limit` entries (0: all). `own`: `own_event` of the repo."""
    opens, shown = list_rows(state, want)
    lines: list[str] = [_head(state, want, opens, shown)]
    planned: str = entry_types.stage.planned_line(state) if want.everything else ""
    if planned:  # line 2: the session-start hook prints this list as it is
        lines.append(planned)
    cap: list[core.entry.Entry] = shown[:limit] if limit else shown
    width: int = max(  # DB-111 F6: the status column fits `running <sid8>`
        [7, *(len(entry_types.status.shown_with_claim(state, e)) for e in cap)]
    )
    wide: int = max([5, *(len(e.id) for e in cap)])  # DB-373: DB-315 has six
    forecast: dict[str, str] = entry_types.stage.plan_forecast(state)
    for e in cap:
        age: str = entry_types.status.age(entry_types.status.since(e), now)
        lines.append(
            entry_types.status.clip(
                f"{e.id:<{wide}} {word(state, e, own):<{width}} {e.owner[:8]:<8} "
                f"{age:>4}  {_list_title(state, e, forecast)}"
            )
        )
    if len(cap) < len(shown):
        lines.append(more_line(len(shown) - len(cap)))
    return "\n".join(lines)


def _list_title(
    state: core.entry.State, e: core.entry.Entry, forecast: dict[str, str]
) -> str:
    """The title in the list; a planned stage with the number it would get and its
    entries, as in STATUS.md (D-56)."""
    title: str = ("[imp] " if core.entry.is_imported(e) else "") + e.title
    if e.status != "planned":
        return title
    n: int = entry_types.status.open_entries(state, e)
    return f"{forecast.get(e.id, '~?')} {title} ({n} entr{'y' if n == 1 else 'ies'})"


# ---- rk show --field ----------------------------------------------------------------
def field_lines(
    state: core.entry.State, e: core.entry.Entry, name: str
) -> list[str]:
    """T-422 `show --field NAME`: the value of one field of `e` as plain lines (a
    list: one item per line; a file or other object: one JSON line each; empty:
    no line). The names are those of `show --json`, plus `label` and the keys
    an entry keeps beside them (reason, milestone, pin, ...)."""
    fields: dict[str, object] = entry_json(state, e)
    del fields["extra"]
    more: dict[str, object] = {
        k.replace(" ", "_"): v for k, v in _worked_out(state, e).items()
    }
    found: dict[str, object] = {**more, **fields}
    key: str = FIELD_ALIAS.get(name, name)
    if key not in found and name not in MAY_BE_UNSET:
        known: list[str] = sorted({*found, "label"} - {"lines"})
        raise ledger.errors.LedgerError(
            f"--field {name}: no such field; known: {', '.join(known)}"
        )
    return _value_lines(found.get(key))


def _value_lines(v: object) -> list[str]:
    """The value of a field as lines, none for an empty one."""
    if v is None or v == "" or v == []:
        return []
    if isinstance(v, list):
        return [x if isinstance(x, str) else json.dumps(x) for x in v]
    if isinstance(v, (dict, bool)):
        return [json.dumps(v)]
    return str(v).splitlines() or [""]


# ---- rk show ------------------------------------------------------------------------
def _show_lines(
    e: core.entry.Entry,
    state: core.entry.State,
    events: Events,
    notes: list[str],
    own: str,
) -> list[str]:
    """All that rk show prints of one entry. `notes`: the lines of the live viewer notes
    that link it; `own`: `own_event` of the repo."""
    mark: str = entry_types.basis.mark(state, e)
    last: list[str] = list(entry_types.basis.answered(e).values())
    return [
        *(f"{k}: {v}" for k, v in _fields(e, state, events)),
        *([mark] if mark else []),
        *(
            f"{'checked again' if x in last else 'earlier answer, replaced'}: {x}"
            for x in entry_types.basis.answers(e)
        ),
        *_same_number(e, state),
        *_work(e),
        *_linked(e, state, own),
        *notes,
        "history:",
        *_history([ev for _, ev in events if ev.get("id") == e.id]),
    ]


def _fields(
    e: core.entry.Entry, state: core.entry.State, events: Events
) -> list[tuple[str, str]]:
    """The fields as show names them, in its order."""
    paused: bool = not e.unclaimed and paused_reason(
        [ev for _, ev in events if ev.get("id") == e.id]
    )
    # shows as label; each answer has a line of its own (`_show_lines`)
    hidden: set[str] = {"legacy_id", ledger.constants.ANSWERS}
    if paused:
        hidden.add("reason")
    if e.status != "planned":
        hidden.add("queue")
    return [
        ("id", e.id),
        ("label", str(e.extra.get("legacy_id", ""))),
        ("type", e.type),
        ("title", e.title),
        *([("desc", _one_line(e.desc))] if e.desc else []),
        ("status", e.status),
        *_shown_field(e, state),
        ("owner", e.owner),
        ("stage", e.stage),
        ("note", _one_line(e.note)),
        ("links", ", ".join(e.links)),
        ("refs", ", ".join(e.refs)),
        ("created", e.created),
        ("updated", e.updated),
        *(
            (k, _one_line(str(v)))
            for k, v in _extra_fields(e, state).items()
            if k not in hidden
        ),
    ]


def _shown_field(
    e: core.entry.Entry, state: core.entry.State
) -> list[tuple[str, str]]:
    """The status that lists show, when it is not the stored one, and why (D-56, R4)."""
    shown: str = entry_types.status.shown_status(state, e)
    if shown == e.status:
        return []
    if e.claim:
        token: str = core.entry.sid_token(e.claim)
        return [("shown", f"running {token} (claimed by session {e.claim})")]
    return [("shown", f"{shown} (stage {e.stage} is {shown})")]


def _worked_out(
    state: core.entry.State, e: core.entry.Entry
) -> dict[str, object]:
    """{name: value} of what an entry keeps beside the fields that every one has,
    and of what is worked out: how it was checked, what became of a decision, what
    it repairs, the texts of a stage."""
    more: dict[str, object] = {**e.extra, "checked": entry_types.status.proof(e)}
    if e.type == "decision":  # D-636: also when an older kit logged it
        more = {
            "then": ledger.constants.NOT_RECORDED,
            "because": ledger.constants.NOT_RECORDED,
            **more,
            "state": entry_types.status.decision_state(state, e),
        }
    return {**more, **_repairs(state, e), **entry_types.stage.stage_texts(e)}


def _extra_fields(
    e: core.entry.Entry, state: core.entry.State
) -> dict[str, object]:
    """`_worked_out` as rk show prints it: empty ones left out, long ones short."""
    more: dict[str, object] = {
        k: ", ".join(v) if isinstance(v, list) else v  # what repairs what
        for k, v in _worked_out(state, e).items()
    }
    # empty after an option that takes away, or for a debt no task names
    for k in (
        "checked", "changes", "fixes", "fixed by", "rests_on", "carries_on",
        ledger.constants.DROPPED,
    ):
        if not more.get(k, True):
            del more[k]
    if "old_commits" in more:  # one item for each commit, too long to print
        count: int = len(str(more["old_commits"]).split(", "))
        more["old_commits"] = f"{count} commits (all of them: rk show {e.id} --json)"
    if not entry_types.corrections.listed(
        e
    ):  # a replaced one keeps the mark, off the list
        more.pop(entry_types.corrections.FIELD, None)
    if e.type != "stage":
        return more
    own: tuple[str, ...] = ledger.constants.STAGE_FIELDS + DRAFT_KEYS
    return {  # T-508
        **{k: v for k, v in more.items() if k not in own},
        **entry_types.stage.stage_texts(e),
    }


def _repairs(state: core.entry.State, e: core.entry.Entry) -> dict[str, list[str]]:
    """{field: entries with their status}: the debts that a task repairs, the tasks
    that repair a debt; {} for any other entry."""

    def words(entries: list[core.entry.Entry]) -> list[str]:
        """Each of `entries` as "T-5 staged"."""
        return [f"{x.id} {entry_types.status.shown_status(state, x)}" for x in entries]

    if e.type == "task":
        return {
            "fixes": words(
                [state[i] for i in entry_types.status.fixes(e) if i in state]
            )
        }
    if e.type == "debt":
        return {
            "fixed by": words(entry_types.status.repairers(state, [e.id]).get(e.id, []))
        }
    return {}


def paused_reason(mine: Sequence[Mapping[str, object]]) -> bool:
    """The reason in the lines `mine` of one entry was set by rk stage-unclaim: the
    last line that sets one is followed by an empty claim (blind9 3: show prints it
    only while the stage is `unclaimed`)."""
    k: int = max(
        (i for i, ev in enumerate(mine)
         if isinstance(f := ev.get("f"), dict) and "reason" in f),
        default=-1,
    )
    nxt: Mapping[str, object] | None = mine[k + 1] if 0 <= k < len(mine) - 1 else None
    return nxt is not None and nxt.get("ev") == "claim" and nxt.get("f") == {
        "session": ""
    }


def _same_number(e: core.entry.Entry, state: core.entry.State) -> list[str]:
    """A line for each entry that had the number of `e` before, and until when."""
    # leaves out entries without `was`, which never moved; none when no line moved one
    moved: core.entry.State = sqlite.book.some(
        state,
        "EXISTS (SELECT 1 FROM moves) AND instr(json, '\"was\": ') > 0",
    )
    return [
        f"also {e.id} until {str(x.extra['was']).partition(' until ')[2]}: "
        f"{x.id} {x.title}"
        for x in moved.values()
        if e.id in core.entry.numbers_before(x)
    ]


def _work(e: core.entry.Entry) -> list[str]:
    """The block of the traced files, with the branch and commits they are from."""
    if not (e.files or e.branch or e.commits):
        return []
    parts: list[str] = [f"branch {e.branch}"] * bool(e.branch)
    parts += [f"commits {', '.join(e.commits)}"] * bool(e.commits)
    source: str = "; ".join(parts) or "no branch or commit"
    return [f"files: ({source})", *map(_file_line, e.files)]


def _file_line(x: dict[str, object]) -> str:
    """One file of the `files:` block of show, like `git diff --stat`: status
    letter, path (`old -> new` for a rename), +add -del or `binary`."""
    name: str = f"{x['old']} -> {x['path']}" if x["status"] == "R" else str(x["path"])
    count: str = "binary" if x["add"] == -1 else f"+{x['add']} -{x['del']}"
    at: str = f" ({x['commit']})" if x["commit"] else ""
    return f"  {x['status']} {name}  {count}{at}"


def _linked(e: core.entry.Entry, state: core.entry.State, own: str) -> list[str]:
    """The block of the entries it links and of those that link it."""
    # leaves out entries without a link to `e`: the block names only those that have one
    linking: core.entry.State = sqlite.book.some(
        state,
        "id IN (SELECT src FROM links WHERE kind = 'link' AND dst = "
        f"{sqlite.book.text(e.id)})",
    )
    ids: list[str] = core.entry.union(
        e.links, [x.id for x in linking.values() if e.id in x.links]
    )
    lines: list[str] = []
    for i in ids:
        x: core.entry.Entry | None = state.get(i)
        lines.append(
            entry_types.status.clip(f"  {i} {word(state, x, own)}: {x.title}")
            if x
            else f"  {i} unknown"
        )
    return ["linked:", *lines] if lines else []


def _history(events: list[dict[str, object]]) -> list[str]:
    """The `events` of one entry, each with what it set and where it was written."""
    out: list[str] = []
    held: str = ""  # the last claiming session: an unclaim names it (D-215)
    for ev in events:
        f: object = ev.get("f")
        fields: dict[str, object] = dict(f) if isinstance(f, dict) else {}
        pairs: str = ", ".join(f"{k}={_val(v)}" for k, v in fields.items())
        session: object = fields.get("session")
        if ev.get("ev") == "claim" and isinstance(session, str):
            if session:
                held = session
            else:
                pairs += f" (unclaimed from session {held or '-'})"
        out.append(f"  {ev.get('ts')} {ev.get('who')} {ev.get('ev')} {pairs}")
        meta: str = _meta(ev)
        if meta:
            out.append(f"    {meta}")
    return out


def _val(v: object) -> str:
    """The start of a value, in one line."""
    return _one_line(v if isinstance(v, str) else json.dumps(v))[:60]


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


# ---- the commands -------------------------------------------------------------------
def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk list, show, search, recent and render."""
    p: argparse.ArgumentParser = commands.add_parser("list", parents=[common])
    p.add_argument("--type", default=None)
    p.add_argument("--owner", default=None)
    p.add_argument("--stage", default=None)
    p.add_argument("--status", choices=ledger.constants.STATUSES, default=None)
    p.add_argument("--limit", type=int, default=None)  # text: LIST_LIMIT; --json: all
    p.add_argument("--all", action="store_true")
    p.add_argument("--json", action="store_true", help="entries as one JSON line")

    p = commands.add_parser(
        "show", parents=[common], description="A line `shown:` gives the status that "
        "the lists show, where it differs from the stored one.",
    )
    p.add_argument("id", nargs="+")
    form = p.add_mutually_exclusive_group()
    form.add_argument("--json", action="store_true", help="entries as one JSON line")
    form.add_argument(  # T-422: no `| sed` to pick one line out of the show text
        "--field", default=None, metavar="NAME",
        help="only this field of each entry, plain text (title, status, note, "
        "desc, owner, stage, links, refs, files, commits, branch, label, ...)",
    )

    p = commands.add_parser("search", parents=[common])
    p.add_argument("text", nargs="?", default=None)
    p.add_argument("--source", default=None, help="exact source of an imported entry")
    p.add_argument(
        "--label", "--legacy-id", dest="legacy_id", default=None, metavar="LABEL",
        help="exact label (= legacy id)",
    )
    p.add_argument(
        "--file", default=None, metavar="PATH",
        help="entries whose traced files (or old names) or refs name this path",
    )
    p.add_argument("--type", default=None)
    p.add_argument("--limit", type=int, default=SEARCH_LIMIT)

    p = commands.add_parser("recent", parents=[common])
    p.add_argument("-n", type=int, default=10)

    commands.add_parser("render", parents=[common])


def cmd_list(a: argparse.Namespace) -> int:
    """rk list: the entries asked for, by default the open ones."""
    repo: Path = arguments.checks.repo_of(a)
    state: core.entry.State = persistence.reading.load(repo)
    want: Wanted = Wanted(
        type=asked_type(a, repo),
        owner=a.owner,
        stage=entry_types.naming.resolve(state, a.stage, stage=True)
        if a.stage
        else None,
        status=a.status,
        closed=a.all,
    )
    # leaves out finished entries, which no list without --all or such a --status has
    listed: tuple[str | None, ...] = (
        None, "open", "running", "staged", "planned", "shelved",
    )
    if not a.all and a.status in listed:
        state = sqlite.book.some(state, sqlite.book.SHOWN)
    # --json is cut only by an explicit --limit
    default: int = 0 if a.json else LIST_LIMIT
    limit: int = arguments.checks.nonneg(
        default if a.limit is None else a.limit, "--limit"
    )
    if a.json:
        _, shown = list_rows(state, want)
        _print_json([entry_json(state, e) for e in shown[:limit or None]])
        return 0
    now: datetime = datetime.now().astimezone()
    print(format_list(state, now, want, limit, project.config.own_event(repo)))
    return 0


def cmd_show(
    a: argparse.Namespace,
    show_lines: Callable[[Path, str, core.entry.State], list[str]],
) -> int:
    """rk show: all of each entry, or one field of it; refuses all when one id is
    unknown."""
    repo: Path = arguments.checks.repo_of(a)
    state: core.entry.State = persistence.reading.load(repo)
    entries: list[core.entry.Entry] = [
        arguments.checks.entry_of(state, ref) for ref in a.id
    ]
    if a.json:  # JSON-OUT: argument order, no history (the events are the ledger)
        _print_json([entry_json(state, e) for e in entries])
        return 0
    if a.field is not None:  # T-422: one field per entry, an id line when several
        blocks: list[list[str]] = [field_lines(state, e, a.field) for e in entries]
        for e, lines in zip(entries, blocks):
            for line in [f"{e.id}:"] * (len(entries) > 1) + lines:
                print(line)
        return 0
    own: str = project.config.own_event(repo)
    history: dict[str, Events] = persistence.reading.lines_of(
        repo, [e.id for e in entries]
    )
    print("\n\n".join([
        "\n".join(_show_lines(
            e, state, history[e.id], show_lines(repo, e.id, state), own
        )) for e in entries
    ]))
    return 0


def _newest(book: sqlite.book.Book, n: int) -> Events:
    """The newest lines out of the index, back until `n` entries have one, the oldest
    first."""
    out: Events = []
    ids: set[str] = set()
    # CROSS JOIN: SQLite goes back from the last line, and sorts nothing
    for r in book.source.con.execute(
        "SELECT line, ts, who, ev, events.id, first_line FROM events "
        "CROSS JOIN entries ON entries.id = events.id ORDER BY line DESC"
    ):
        if r["line"] < r["first_line"]:
            continue  # it comes with its add
        ids.add(r["id"])
        if len(ids) > n:
            break
        if r["line"] == r["first_line"]:
            # a change dated before its add (a clock that was behind) counts at the
            # add's place, and after the add
            out += [(x["line"], dict(x)) for x in book.source.con.execute(
                "SELECT line, ts, who, ev, id FROM events WHERE id = ? AND line < ? "
                "ORDER BY line DESC", (r["id"], r["line"])
            )]
        out.append((r["line"], dict(r)))
    return out[::-1]


def cmd_recent(a: argparse.Namespace) -> int:
    """rk recent: the last event of each of the -n entries that changed last."""
    repo: Path = arguments.checks.repo_of(a)
    state: core.entry.State = persistence.reading.load(repo)
    events: Events = (  # to read all lines costs the most
        _newest(state, a.n)
        if isinstance(state, sqlite.book.Book)
        else persistence.reading.read_events(repo)
    )
    if a.n < 1:
        raise ledger.errors.LedgerError("-n must be at least 1")
    own: str = project.config.own_event(repo)
    last: dict[str, dict[str, object]] = {}
    for _, ev in reversed(events):
        # a renumber line may point to an add that was edited or is gone
        if str(ev["id"]) in state:
            last.setdefault(str(ev["id"]), ev)
    lines: list[str] = []
    for eid, ev in list(last.items())[:a.n]:
        e: core.entry.Entry = state[eid]
        lines.append(entry_types.status.clip(
            f"{str(ev['ts'])[:16]} {ev['who']} {ev['ev']} {eid} "
            f"{entry_types.status.line_word(e, e.status, own)}: {e.title}"
        ))
    if lines:
        print("\n".join(lines))
    return 0


def cmd_render(a: argparse.Namespace) -> int:
    """rk render: writes STATUS.md anew, adds nothing to the ledger."""
    repo: Path = arguments.checks.repo_of(a)
    state: core.entry.State = persistence.writing.append(repo, lambda s: [])
    # D-56
    # leaves out finished entries, which are never shown open
    some: core.entry.State = sqlite.book.some(state, sqlite.book.SHOWN)
    n: int = sum(1 for e in some.values() if entry_types.status.shown_open(state, e))
    print(f"wrote {ledger.constants.STATUS_REL} ({n} open)")
    return 0

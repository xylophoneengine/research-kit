"""The story and a thread as text, as `rk story` prints them.

The rows of the strip and of the chapters are made here for page.py too.
"""

from __future__ import annotations

import collections
import datetime
import textwrap
from collections.abc import Sequence

from research_kit.scripts import ledger
from research_kit.scripts.ledger import trace

TEXT_CHAPTERS: int = 12  # newest stages printed as a chapter; older ones: one line
TEXT_WIDTH: int = 100  # where the lines of strip and chapters wrap
STRIP_LINES: int = 12  # items of the strip that text and page print
SILENT_IDS: int = 10  # decisions without a follow-up named in a thread's one line
COMMITS_SHOWN: int = 4  # commits of a piece of work named in a thread
RELEASES_SHOWN: int = 4  # in the `releases:` line; --all lists them all
# rows of a chapter that rk story leaves to --stage, --full and the page
DETAILS: tuple[str, ...] = ("Goal", "Spec", "Entries", "Files")

Rows = list[tuple[str, list[str]]]  # what text and page print: a label, its lines

# ---- rows: the strip and the chapters, for text and page ----------------------------


def by_type(b: trace.shapes.Counted) -> str:
    """`38 T, 14 D`: the entries of a stage by the prefix of their type."""
    return ", ".join(f"{n} {p}" for p, n in b["by_type"].items())


def _date(ts: str, year: str) -> str:
    """`22 Dec`; with its year when that is not `year`."""
    day: str = trace.data.minute(ts)[:10]  # in the reader's zone
    if not day:
        return "?"
    d: datetime.date = datetime.date.fromisoformat(day)
    return f"{d.day} {d:%b}" + ("" if day[:4] == year else f" {d.year}")


def _first(lines: list[str], most: int, more: str) -> list[str]:
    """The first `most` of `lines` and how to see the rest."""
    rest: int = len(lines) - most
    return lines if rest <= 0 else [*lines[:most], f"(+{rest} more: {more})"]


def strip_rows(told: trace.shapes.Story, full: bool = False) -> tuple[str, Rows]:
    """(headline, rows) of the strip: the first STRIP_LINES of what it shows by
    default (`full`: all of it), what matters most first (KINDS), then the newest."""
    st: trace.shapes.Strip = told["strip"]
    year: str = told["project"]["last"][:4]
    return _strip_head(st, year), [
        ("You were on", _on_lines(st, year)),
        ("Then", _then_lines(st, year, full)),
        ("Next", _next_lines(st, year)),
        ("Needs you", _needs_lines(st, full)),
    ]


def _at(ts: str, year: str) -> str:
    """`22 Dec 16:14`; with its year when that is not `year`."""
    return f"{_date(ts, year)} {trace.data.minute(ts)[11:16]}"


def _dated(ts: str, year: str, text: str) -> str:
    """`text` after its time, cut to one line: _wrapped leaves TEXT_WIDTH - 15."""
    at: str = f"{_at(ts, year):>12} "
    return at + textwrap.shorten(text, TEXT_WIDTH - 15 - len(at), placeholder="...")


def _step_lines(steps: trace.shapes.Steps, year: str, more: str) -> list[str]:
    """A line for each of the first STEPS_MAX of `steps`, and how many more there are,
    which `more` lists."""
    shown: list[trace.shapes.Step] = steps["items"][:trace.overview.STEPS_MAX]
    left: int = steps["total"] - len(shown)
    return [
        _dated(x["ts"], year, f"{x['id']}"
               f"{' waits to land' if x['status'] == 'staged' else ''}: {x['title']}")
        for x in shown
    ] + ([f"(+{left} more: {more})"] if left else [])


def _on_lines(st: trace.shapes.Strip, year: str) -> list[str]:
    """An agent's note while it is the newest, then what is in work."""
    on: trace.shapes.StoppedOn = st["on"]
    lines: list[str] = [
        f"{on['title']} ({on['id']}), noted {_at(on['ts'], year)}"] if on else []
    if any(x["status"] == "done" for x in st["work"]["items"]):
        lines.append("no task or debt is in work; last finished:")
    lines += _step_lines(st["work"], year, "rk list --status running")
    return lines or ["no task or debt is in work, none was finished yet"]


def _next_lines(st: trace.shapes.Strip, year: str) -> list[str]:
    """The next step of that note, then what waits to land and the open tasks. No list
    has the same entries: the line says what the closest one lacks."""
    lines: list[str] = [st["next"]] if st["next"] else []
    lines += _step_lines(
        st["coming"], year, "rk list --type task; it leaves out staged debts and the "
        "tasks of planned or shelved stages")
    return lines or ["nothing waits to land, no task is open but yours"]


def _strip_head(st: trace.shapes.Strip, year: str) -> str:
    """Since when the strip tells what happened."""
    day: str = _date(st["since"], year)
    if not st["known"]:
        return f"The last seven days (since {day}; no earlier visit is known)"
    visit: datetime.datetime | None = trace.data.when(st["since"])
    if visit is not None and visit > datetime.datetime.now().astimezone():
        return "Since your last visit (dated ahead of this computer's clock)"
    moment: str = ", ".join(
        filter(None, (day, trace.data.minute(st["since"])[11:16])))
    return f"Since your last visit ({moment})"


def _then_lines(st: trace.shapes.Strip, year: str, full: bool) -> list[str]:
    """What happened: the numbers, then one line for each change that is shown."""
    # what a release marked stands there once, as the release
    out: set[str] = {x["id"] for x in st["items"] if x["kind"] == "release"}
    order: list[str] = [kind for kind, _, _ in trace.overview.KINDS]
    shown: list[trace.shapes.Item] = sorted(
        (x for x in reversed(st["items"])
         if x["shown"] and (x["kind"] == "release" or x["id"] not in out)),
        key=lambda x: order.index(x["kind"]),
    )
    total: int = st["items_total"]
    counts: str = ", ".join(
        trace.data.count(n, one, more) for kind, one, more in trace.overview.KINDS
        if (n := st["counts"].get(kind, 0))
    ) or "nothing decided, finished or released"
    lines: list[str] = [
        f"of {trace.data.count(total, 'change')}: {counts}" if total else counts
    ]
    first: list[trace.shapes.Item] = shown if full else shown[:STRIP_LINES]
    kept: int = len(st["items"])  # the data hold ITEMS_MAX at most
    if kept < total or len(first) < len(shown):
        pool: str = str(kept) if kept < total else "them"
        more_in: str = "" if full else " (more: rk story --full)"
        lines.append(f"{len(first)} of {pool}, what matters first{more_in}:")
    return lines + [
        _dated(x["ts"], year, f"{x['id']} {x['what']}: {x['title']}") for x in first]


def _needs_lines(st: trace.shapes.Strip, full: bool) -> list[str]:
    """What waits for the user, and how many questions they put off."""
    needs: list[str] = _first(
        [f"{x['id']} {trace.data.cut(x['title'])}: {x['why']}" for x in st["needs"]],
        99 if full else trace.data.LIST_MAX,
        "rk check-again, rk list --owner user"
        if any(x["why"].startswith("check again") for x in st["needs"])
        else "rk list --owner user")
    if st["put_off"]:
        needs.append(
            f"{'and ' if needs else ''}{trace.data.count(st['put_off'], 'question')} "
            "put off for later (rk list --type deferred --owner user)")
    return needs or ["nothing"]


def chapter_head(b: trace.shapes.Block, year: str) -> str:
    """`12 Dec - 22 Dec, released 0.3.2 to 0.3.8`, `open since 22 Dec`, `planned`."""
    start, end = _date(b["from"], year), _date(b["to"], year)
    span: str = {
        "open": f"open since {start}", "planned": "planned",
        "dropped": f"dropped {end}", "shelved": f"put aside {end}",
    }.get(b["status"], start if start == end else f"{start} - {end}")
    rel: list[str] = b["releases"]  # newest first
    if rel:
        span += f", released {rel[-1]}" + (f" to {rel[0]}" if len(rel) > 1 else "")
    return span


def chapter_rows(b: trace.shapes.Block) -> Rows:
    """The chapter of a stage: what it was for, why, result, turning points, what is
    open, its entries in numbers and the files it changed most."""
    c: trace.shapes.Chapter = b["chapter"]
    old: str = ledger.constants.NOT_RECORDED
    neither: bool = c["why"] == c["checked"] == old
    work: list[str] = [_work(c)] if _work(c) else []
    if c["to_do"]:
        work.append(f"{trace.data.count(c['to_do'], 'decision')} still to carry out")
    turns: set[str] = {t["id"] for t in c["turns"]}
    dropped: list[str] = [
        f"{x['id']} {trace.data.cut(x['title'])}"
        for x in c["dropped"] if x["id"] not in turns]
    show: str = f"rk list --stage {b['id']}"
    spec: trace.shapes.MaybeRef = b["spec"]
    tasks: int = b["made"]["open"]
    left: str = trace.data.count(tasks, "task")
    if tasks != c["open"]:
        left = f"{c['open']}, among them {left}" if tasks else str(c["open"])
    rows: Rows = [
        ("Goal", [b["goal"]] if b["goal"] else []),
        ("Spec", [f"{spec['title']} ({spec['id']})"] if spec else []),
        ("Why, result", [old] if neither else []),
        ("Why", [] if neither else _why_lines(c)),
        ("Result", [] if neither else _result_lines(c)),
        ("Check again", c["again"]),
        ("Corrected", c["corrections"]),
        ("So far" if b["open"] else "Work", ["; ".join(work)] if work else []),
        ("Turns", [
            f"{t['id']} {t['how']}{': ' if t['how'] else ''}"
            f"{trace.data.cut(t['title'])}"
            for t in c["turns"]]),
        ("Dropped", _first(dropped, trace.data.TEXT_MAX, f"{show} --all")),
        ("Open", [f"{left} ({show})"] if c["open"] else []),
        ("Entries", [_numbers(b)] if b["entries"] else []),
        ("Files", _file_lines(b)),
    ]
    return [(label, lines) for label, lines in rows if lines]


def _numbers(b: trace.shapes.Block) -> str:
    """`104: 38 T, 32 D; 3 active days, 2 sessions, reopened 1x`."""
    facts: list[str] = [
        trace.data.count(n, word) for n, word in (
            (b["active_days"], "active day"), (len(b["sessions"]), "session")) if n]
    if b["reopened"]:
        facts.append(f"reopened {b['reopened']}x")
    return "; ".join(filter(None, (
        f"{b['entries']}: {by_type(b)}", ", ".join(facts))))


def _file_lines(b: trace.shapes.ChangedFiles) -> list[str]:
    """The files that changed most, how many more there are, and how many of the done
    tasks they come from when that is not all."""
    shown: list[str] = [
        f"{f['path']} +{f['add']} -{f['del']}"
        for f in b["files"][:trace.data.TEXT_MAX]]
    more: int = len(b["files"]) - len(shown) + b["files_more"]
    have, of = b["files_coverage"]
    rest: list[str] = [f"+{more} more"] if more else []
    if have < of:
        rest.append(f"known of {have} of {trace.data.count(of, 'done task')}")
    return [*shown, f"({'; '.join(rest)})"] if shown and rest else shown


def _why_lines(c: trace.shapes.Chapter) -> list[str]:
    """Why the stage was opened, who wrote that down and what it comes from."""
    why: str = c["why"]
    if why and why != ledger.constants.NOT_RECORDED:
        why = {"user": f'"{why}"', "agent": f"{why} (written by the agent)"}.get(
            c["why_by"], f"{why} (written afterwards)")
    if c["why_from"]:
        why += f" ({', '.join(c['why_from'])})"
    return [why] if why else []


def _result_lines(c: trace.shapes.Chapter) -> list[str]:
    """Each sentence of the result with its records and a verdict against it; whether it
    was checked."""
    out: list[str] = [
        r["text"] + (f" ({', '.join(r['ids'])})" if r["ids"] else "")
        + (f" [{r['verdict']}]" if r["verdict"] not in ("", "supported") else "")
        for r in c["result"]
    ]
    if c["checked"] == "yes":
        out.append("checked")
    elif c["checked"]:
        out.append(c["checked"] + (f": {c['unchecked']}" if c["unchecked"] else ""))
    return out


def _work(c: trace.shapes.Chapter) -> str:
    """What of a chapter is finished and how much of it was checked, "" for nothing;
    the viewer says it in the same words (overview.ts)."""
    checked, done = c["proof"]
    none: bool = c["unrecorded"] == done  # every task is from before rk asked
    old: str = f", {c['unrecorded']} without a record" if c["unrecorded"] else ""
    if c["finished"]:
        said: str = f"{_kinds({'task': done, **c['finished']})} finished"
        if not done:
            return said
        return f"{said}, " + (
            f"no check recorded for the task{'' if done == 1 else 's'}" if none
            else f"{checked} of {trace.data.count(done, 'task')} checked{old}")
    if not done:
        return ""
    return (f"{trace.data.count(done, 'task')} finished, no check recorded" if none
            else f"{checked} of {trace.data.count(done, 'finished task')} checked"
                 f"{old}")


def _kinds(n: dict[str, int]) -> str:
    """`4 tasks, 25 debts and 1 deferred entry`, of {type: number}, in this order."""
    types: list[str] = [*(x for x in trace.overview.WORK if x in n), *(
        x for x in n if x not in trace.overview.WORK
    )]
    out: list[str] = [
        trace.data.count(n[x], x) if x in ("task", "debt")
        else trace.data.count(n[x], f"{x} entry", f"{x} entries")
        for x in types if n[x]
    ]
    return " and ".join(filter(None, (", ".join(out[:-1]), out[-1])))


# ---- text: a thread -----------------------------------------------------------------


def render_thread(t: trace.shapes.Thread) -> list[str]:
    """A thread as text: each decision with its state, under it the work, its
    commits and how we know it worked."""
    out: list[str] = [f"{t['stage'] or 'outside a stage'}, from decision to proof:"]
    out += [
        f"  comes from {o['id']} {o['by'] or '-'}: {trace.data.cut(o['title'])}"
        for o in t["origin"]
    ]
    for r in t["rows"]:
        out += [*_reason_lines(r, t["stage"]), *map(_work_line, r["work"])]
    if t["silent"]:
        n: int = len(t["silent"])
        out.append(
            f"  {trace.data.count(n, 'decision')} without work that names "
            f"{'it' if n == 1 else 'them'}, and no word on what followed: "
            + _some(t["silent"]))
    if t["rest"]:
        kinds: dict[str, int] = dict(collections.Counter(x["type"] for x in t["rest"]))
        out.append(f"  {_kinds(kinds)} finished, in no line above: {_some(t['rest'])}")
    if t["why"]:
        out.append(f"  commits were not judged: {t['why']}")
    if t["commits"]:
        out.append("  commits without a task:")
    out += [
        f"      {c['short']} {c['date'][:10]} {trace.data.cut(c['subject'])}"
        for c in t["commits"]
    ]
    return out + _before_lines(t["rows"])


def _some(rows: Sequence[trace.shapes.Ref]) -> str:
    """The ids of the first SILENT_IDS of `rows` and how many more there are."""
    more: int = len(rows) - SILENT_IDS
    return ", ".join(x["id"] for x in rows[:SILENT_IDS]) + (
        f" +{more}" if more > 0 else "")


def _reason_lines(r: trace.shapes.Row, stage: str) -> list[str]:
    """The reason of a row in the thread of `stage`, with what is missing."""
    old: str = ledger.constants.NOT_RECORDED
    d: trace.shapes.Reason = r["decision"]
    marks: list[str] = [g for g in r["gaps"] if g not in (r["state"], "no reason")]
    if r["state"] not in ("", old):  # the last line counts what is from before
        marks.insert(0, r["state"] + (f": {r['then']}" if r["then"] else ""))
    tag: str = f" [{'; '.join(marks)}]" if marks else ""
    if not d:
        return [f"  no reason recorded{tag}:"]
    kind: str = "" if d["type"] == "decision" else f"{d['type']} "
    home: str = f" ({d['stage'] or 'outside a stage'})" if d["stage"] != stage else ""
    out: list[str] = [
        f"  {d['id']} {kind}{d['by'] or '-'}: {trace.data.cut(d['title'])}{home}{tag}"]
    if r["because"] not in ("", old):
        out.append(f"      because: {trace.data.clip(r['because'], 240)}")
    return out


def _work_line(w: trace.shapes.Work) -> str:
    """A piece of work with its commits, its files and how we know it worked."""
    facts: list[str] = [f"through {w['via']}"] if w["via"] else []
    if w["commits"]:
        more: int = len(w["commits"]) - COMMITS_SHOWN
        facts.append("commits " + ", ".join(
            f"{c['short']}{' ' + c['mark'] if c['mark'] else ''}"
            for c in w["commits"][:COMMITS_SHOWN]
        ) + (f" +{more}" if more > 0 else ""))
    if w["files"]:
        facts.append(trace.data.count(w["files"], "file"))
    if w["proof"] not in ("", ledger.constants.NOT_RECORDED):
        facts.append(f"check: {w['proof']}")
    return (f"      {w['id']} {w['status']} ({w['by'] or '-'}) "
            f"{trace.data.cut(w['title'])}"
            + (f" [{'; '.join(facts)}]" if facts else ""))


def _before_lines(rows: list[trace.shapes.Row]) -> list[str]:
    """One line on what rk did not ask for at the time, none when there is nothing; the
    viewer says it in the same words (overview.ts)."""
    old: str = ledger.constants.NOT_RECORDED
    before: str = ", ".join(
        f"{what} {trace.data.count(n, word)}" for what, word, n in (
            ("the reason of", "decision", sum(r["because"] == old for r in rows)),
            ("what followed from", "decision", sum(r["state"] == old for r in rows)),
            ("the check of", "finished task",
             sum(w["proof"] == old for r in rows for w in r["work"])),
        ) if n
    )
    return [f"  {old}: {before}"] if before else []


# ---- text: the whole story ----------------------------------------------------------


def _wrapped(rows: Rows) -> list[str]:
    """`rows` as text: the label, its lines beside it, long ones wrapped."""
    out: list[str] = []
    for label, lines in rows:
        for k, x in enumerate(lines):
            out += textwrap.wrap(
                x, TEXT_WIDTH, initial_indent=f"  {'' if k else label:<13}",
                subsequent_indent=" " * 15, break_long_words=False,
                break_on_hyphens=False,
            )
    return out


def _chapters_text(told: trace.shapes.Story, full: bool) -> list[str]:
    """The chapters, newest first; unless `full` without their DETAILS, and beyond
    TEXT_CHAPTERS only their first line."""
    out: list[str] = []
    for k, b in enumerate(reversed(told["stages"])):
        whole: bool = full or k < TEXT_CHAPTERS
        out.append(f"{b['id']} {b['title']}   "
                   + chapter_head(b, told["project"]["last"][:4]))
        rows: Rows = [x for x in chapter_rows(b) if full or x[0] not in DETAILS]
        out += [*_wrapped(rows), ""] if whole else []
    return out


def _unstaged_text(u: trace.shapes.Unstaged) -> list[str]:
    """What stands outside a stage, and an empty line; nothing for nothing."""
    if not u["entries"]:
        return []
    many: str = trace.data.count(u["entries"], "entry", "entries")
    return [
        f"outside a stage: {many}: {by_type(u)} (rk list --all)",
        *(f"  {x['id']} {x['status']} {x['title']}" for x in u["items"]), "",
    ]


def _releases_line(told: trace.shapes.Story, everything: bool) -> str:
    """`releases: 0.2.10 2026-12-01 (D-223) | 0.2.9 ... | +2: rk story --all;
    since 0.2.10: 14 done, 9 decisions`; newest first."""
    rel: list[trace.shapes.Release] = told["releases"]
    if not rel:
        return "releases: none marked (rk set <ID> --milestone <name>)"
    shown: list[trace.shapes.Release] = rel if everything else rel[:RELEASES_SHOWN]
    parts: list[str] = [f"{r['name']} {r['date']} ({r['id']})" for r in shown]
    if len(rel) > len(shown):
        parts.append(f"+{len(rel) - len(shown)}: rk story --all")
    sr: trace.shapes.SinceRelease = told["since_release"]
    return (f"releases: {' | '.join(parts)}; since {sr['name']}: {sr['done']} done, "
            + trace.data.count(sr["decisions"], "decision"))


def render_text(
    told: trace.shapes.Story, full: bool = False,
    threads: list[trace.shapes.Thread] | None = None,
) -> str:
    """The story as text: the strip, the chapters (newest first), what stands outside
    a stage. `full` leaves nothing out; a `--stage` query prints the chapter of that
    one. `threads` come last."""
    one: bool = bool(told["query"]["stage"])
    out: list[str] = _chapters_text(told, full or one)
    if not one:
        head, rows = strip_rows(told, full)
        p: trace.shapes.Project = told["project"]
        out = [
            head, *_wrapped(rows), "", *out, *_unstaged_text(told["unstaged"]),
            _releases_line(told, full),
            f"story: {p['stages']} stages, {p['entries']} entries, "
            f"{p['first'] or '?'} .. {p['last'] or '?'}, {p['active_days']} active "
            f"days, {p['sessions']} sessions",
        ]
    for t in threads or []:
        out += [*([""] if out[-1] else []), *render_thread(t)]
    if not one:
        out += [
            "",
            "read an entry: rk show <ID>; one stage in full: rk story --stage S-n; "
            "as a page: rk story --format html; rk ui opens on the status page",
        ]
    return "\n".join(out) + "\n"

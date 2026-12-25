"""The story as one page to save (`rk story --format html`): no script, no
external URL.
"""

from __future__ import annotations

import datetime
import html

from research_kit.scripts import ledger
from research_kit.scripts.ledger import story

HTML_OPEN_CLOSED: int = 3  # newest closed stages unfolded in the page
HTML_MONTHS: int = 12  # older months fold to one line each
STRIP_STAGES: int = 40  # stage bars in the page's time strip

# ---- html: small parts --------------------------------------------------------------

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
text-decoration:none;padding:0 3px;min-width:3.4em}.row a.open{background:var(--ok)}
.axis{display:flex;justify-content:space-between;font-size:11px;color:var(--mute);
padding:0 .4rem}
"""


def _e(text: object) -> str:
    """`text` as it may stand in the page and in an attribute."""
    return html.escape(str(text), quote=True)


def _id(eid: str) -> str:
    """An entry id with the command that shows it: a saved file has no server that a
    link could lead to."""
    t: str = _e(eid)
    return f'<code class="id" title="rk show {t}">{t}</code>'


def _item(x: story.shapes.Brief, marks: str = "") -> str:
    """Entry `x` as a line of a list, with the markup `marks` behind it."""
    return (f"<li>{_id(x['id'])} <span class=\"mute\">{_e(x['owner'] or '-')}"
            f"</span> {_e(x['title'])}{marks}</li>")


def _items(items: list[str], total: int = 0, cmd: str = "") -> str:
    """Lines as a list, "" for none; with `total` how many more there are and the
    command `cmd` that lists them."""
    return (f"<ul>{''.join(items)}</ul>" if items else "") + _more(
        len(items), total, cmd)


def _decided(b: story.shapes.Decisions, listed: str) -> str:
    """The decisions of a stage, each with why it is listed; `listed`: the command that
    lists the stage."""
    return _items([
        _item(d, "".join(
            ' <span class="pin">pin</span>' if t == "pin"
            else f' <span class="tag">{_e(t)}</span>'
            for t in story.text.tags_of(d)
        ))
        for d in b["decided"]
    ], b["decided_total"], f"{listed} --type decision --all")


def _more(shown: int, total: int, cmd: str) -> str:
    """How many of `total` are not shown and the command that lists them."""
    if total <= shown:
        return ""
    return f'<p class="tag">+{total - shown} more: <code>{_e(cmd)}</code></p>'


def _rel(name: str, word: str = "") -> str:
    """The mark of a release."""
    return f'<span class="rel">{word}{_e(name)}</span>'


def _defs(rows: list[tuple[str, str]]) -> str:
    """Labels with their markup beside them: the body of a stage or of the strip."""
    return '<div class="body"><dl>' + "".join(
        f"<dt>{_e(k)}</dt><dd>{v}</dd>" for k, v in rows) + "</dl></div>"


def _fold(name: str, is_open: bool, head: str, body: str) -> str:
    """A stage that folds, with `name` as its anchor."""
    return (f'<details class="stage" id="{_e(name)}"{" open" if is_open else ""}>'
            f"<summary>{head}</summary>{body}</details>")


# ---- html: the block of a stage -----------------------------------------------------


def _head(b: story.shapes.Block) -> str:
    """The first line of a stage, as markup (id, title, window, status, counts)."""
    win: str = f"{_e(b['from'])} .. {_e(b['to'])}" if b["from"] else "no dates"
    claim: str = f", claimed {_e(b['claim8'])}" if b["open"] and b["claim8"] else ""
    rels: str = "".join(" " + _rel(r, "release ") for r in b["releases"])
    counts: str = (
        f" <span class=\"tag\">{b['entries']} entries: "
        f"{_e(story.text.by_type(b))}</span>"
        if b["entries"] else "")
    return (
        f"{_id(b['id'])} <b>{_e(b['title'])}</b> "
        f"<span class=\"mute\">({win}, <span class=\"st-{_e(b['status'])}\">"
        f"{_e(b['status'])}</span>{claim})</span>{rels}{counts}{_goal_html(b)}"
    )


def _goal_html(b: story.shapes.Goal) -> str:
    """Under the stage's head (also when it is folded): `goal` = its own
    description, `spec` = its spec approval with the id; nothing for neither."""
    out: str = ""
    if b["goal"]:
        out += f'<br><span class="goal">goal: {_e(b["goal"])}</span>'
    if b["spec"]:
        out += (f'<br><span class="goal">spec: {_e(b["spec"]["title"])} '
                f'({_id(b["spec"]["id"])})</span>')
    return out


def _body(b: story.shapes.Block) -> str:
    """What a stage shows when it is unfolded."""
    sid: str = b["id"]
    listed: str = f"rk list --stage {sid}"
    rows: list[tuple[str, str]] = []
    if b["entries"]:
        rows.append(("made", story.text.facts_line(
            b, [f"<code>{_e(s)}</code>" for s in b["sessions"]])))
    if b["releases"]:
        rows.append(("released", " ".join(map(_rel, b["releases"]))))
    if b["reason"] and not b["open"]:
        rows.append(("ended", _e(b["reason"])))
    if b["decided"]:
        rows.append(("decided", _decided(b, listed)))
    if b["replaced"]:
        pairs: str = "".join(
            f"<li>{_id(r['old'])} &rarr; {_id(r['new'])}</li>" for r in b["replaced"])
        rows.append(("replaced", f"<ul>{pairs}</ul>" + _more(
            len(b["replaced"]), b["replaced_total"], f"rk show {sid}")))
    if b["left_open"]:
        rows.append(("left open", _items([
            _item(x, " <b>needs you</b>" if x["owner"] == "user" else "")
            for x in b["left_open"]
        ], b["left_open_total"], listed)))
    if b["files"]:
        rows.append(("files", _files_html(b)))
    rows.append(("more", f"<code>rk story --stage {_e(sid)}</code> &middot; "
                         f"<code>rk list --stage {_e(sid)} --all</code>"))
    return _defs(rows)


def _files_html(b: story.shapes.ChangedFiles) -> str:
    """The files that changed most, and how many of the tasks say so."""
    files: str = "".join(
        f"<li><code>{_e(f['path'])}</code> <span class=\"tag\">+{f['add']} "
        f"-{f['del']}</span></li>" for f in b["files"])
    more: str = (
        f'<p class="tag">+{b["files_more"]} more files</p>' if b["files_more"] else "")
    return f"<ul>{files}</ul>{more}{_e(story.text.trail_note(b))}"


# ---- html: the sections of the page -------------------------------------------------


def _rows_html(rows: story.text.Rows) -> str:
    """`rows` as markup, each id in them as `_id` shows one."""

    def line(text: str) -> str:
        """One line of a row."""
        return ledger.constants.ANY_ID_RE.sub(lambda m: _id(m[0]), _e(text))

    return _defs([(label, "<br>".join(map(line, lines))) for label, lines in rows])


def _overview_html(told: story.shapes.Story) -> str:
    """The strip and the chapters, newest first: what `rk story` prints."""
    head, rows = story.text.strip_rows(told)
    year: str = told["project"]["last"][:4]
    chapters: str = "".join(
        _fold(
            f"chapter-{b['id']}", b["open"] or k < HTML_OPEN_CLOSED,
            f"{_id(b['id'])} <b>{_e(b['title'])}</b> "
            f'<span class="mute">{_e(story.text.chapter_head(b, year))}</span>',
            _rows_html(story.text.chapter_rows(b)),
        )
        for k, b in enumerate(reversed(told["stages"]))
    )
    none: str = '<p class="mute">no stage yet</p>'
    return (
        f'<section id="overview"><h2>{_e(head)}</h2><div class="card">'
        f"{_rows_html(rows)}</div></section>"
        '<section id="chapters"><h2>Stages, newest first</h2>'
        f"{chapters or none}</section>"
    )


def _releases_html(told: story.shapes.Story) -> str:
    """The Releases strip: one card per release, newest first, with its date, its
    entry and the stage it belongs to; and what happened since the newest."""
    rel: list[story.shapes.Release] = told["releases"]
    if not rel:
        return ('<section id="releases"><h2>Releases</h2><p class="mute">No release '
                "marked. Mark one with <code>rk set &lt;ID&gt; --milestone "
                "&lt;name&gt;</code>.</p></section>")
    cards: str = "".join(
        f'<div class="card">{_rel(r["name"])} {_e(r["date"])} {_id(r["id"])}'
        + (f' <a class="id" href="#stage-{_e(r["stage"])}">{_e(r["stage"])}</a>'
           if r["stage"] else "")
        + "</div>"
        for r in rel[:HTML_MONTHS]
    )
    more: str = (f'<p class="tag">+{len(rel) - HTML_MONTHS} older: '
                 "<code>rk story --all</code></p>" if len(rel) > HTML_MONTHS else "")
    sr: story.shapes.SinceRelease = told["since_release"]
    return (
        f'<section id="releases"><h2>Releases</h2><div class="rels">{cards}</div>'
        f'{more}<p class="mute">Since {_e(sr["name"])}: '
        f'{story.data.count(sr["done"], "task")} '
        f'done, {story.data.count(sr["decisions"], "decision")}.</p></section>'
    )


def _strip(stages: list[story.shapes.Block], last: str) -> str:
    """Stage bars on one time axis, newest stages (STRIP_STAGES at most)."""
    dated: list[story.shapes.Block] = [b for b in stages if b["from"]][-STRIP_STAGES:]
    if not dated:
        return ""

    def day(iso: str) -> int:
        """The day as a number."""
        return datetime.date.fromisoformat(iso).toordinal()

    first: str = min(b["from"] for b in dated)
    end: str = max([b["to"] or last or b["from"] for b in dated] + [last])
    lo: int = day(first)
    span: int = max(day(end) - lo, 1)
    rows: list[str] = []
    for b in dated:
        at: int = day(b["from"])
        left: float = (at - lo) * 100.0 / span
        width: float = max((day(b["to"] or end) - at) * 100.0 / span, 0.8)
        # DB-137: a short bar keeps CSS min-width (the id fits); `min()` keeps a
        # late one from running past the strip's right end
        rows.append(
            f'<div class="row"><a class="{"open" if b["open"] else "done"}" '
            f'href="#stage-{_e(b["id"])}" '
            f'style="left:min({left:.2f}%,calc(100% - 3.4em));width:{width:.2f}%" '
            f'title="{_e(b["id"])} {_e(b["title"])} {_e(b["from"])} .. '
            f'{_e(b["to"] or "now")}">{_e(b["id"])}</a></div>'
        )
    return (
        f'<div class="strip" aria-label="stages on a time axis">{"".join(rows)}'
        f'<div class="axis"><span>{_e(first)}</span><span>{_e(end)}</span></div></div>'
    )


def _now_html(now: story.shapes.Now) -> str:
    """The now block: open stages, what runs outside them, what is planned."""
    out: list[str] = ['<section id="now"><h2>Now</h2>', *map(_live, now["stages"])]
    if now["other_running"]:
        out.append('<div class="card live"><h3>Running outside an open stage</h3>'
                   + _items([_item(x) for x in now["other_running"]],
                            now["other_running_total"], "rk list --status running")
                   + "</div>")
    if not now["stages"] and not now["other_running"]:
        out.append('<p class="mute">no stage is open</p>')
    if now["planned"]:
        out.append('<div class="card"><h3>Planned</h3><ul>' + "".join(
            f"<li>{_id(x['id'])} {_e(x['title'])}</li>"
            for x in now["planned"]) + "</ul></div>")
    return "".join([*out, "</section>"])


def _live(s: story.shapes.NowStage) -> str:
    """The card of an open stage: who works on it, what runs, what waits for the
    user."""
    listed: str = f"rk list --stage {s['id']}"
    since: str = f" since {_e(s['since'])}" if s["since"] else ""
    who: str = (f"claimed by <code>{_e(s['claim8'])}</code>{since}" if s["claim"]
                else "not claimed by a session")
    out: str = (
        f'<div class="card live" id="stage-{_e(s["id"])}">'
        f"{_id(s['id'])} <b>{_e(s['title'])}</b> "
        f'<span class="mute">{who}</span>{_goal_html(s)}'
    )
    if s["running"]:
        out += "<h3>Running</h3>" + _items(
            [_item(x) for x in s["running"]], s["running_total"],
            f"{listed} --status running")
    else:
        out += '<p class="mute">nothing running</p>'
    if s["needs_you"]:
        out += "<h3>Waiting for you</h3>" + _items(
            [_item(x) for x in s["needs_you"]], s["needs_you_total"],
            f"{listed} --owner user")
    if s["decided"]:
        out += "<h3>Decided (pinned first)</h3>" + _decided(s, listed)
    return out + "</div>"


def _month(b: story.shapes.Block) -> str:
    """The month a stage belongs to: that of its end, else of its start."""
    return (b["to"] or b["from"] or b["last"])[:7] or "undated"


def _past_html(stages: list[story.shapes.Block]) -> str:
    """The closed stages by month, newest first; the oldest months one line each."""
    # newest month first, inside a month the later stage first (sorted is stable)
    past: list[story.shapes.Block] = sorted(
        [b for b in stages if not b["open"] and b["status"] != "planned"][::-1],
        key=_month, reverse=True,
    )
    if not past:
        return '<p class="mute">no closed stage yet</p>'
    unfolded: list[str] = [b["id"] for b in past[:HTML_OPEN_CLOSED]]
    out: list[str] = []
    for k, month in enumerate(dict.fromkeys(map(_month, past))):
        group: list[story.shapes.Block] = [b for b in past if _month(b) == month]
        if k < HTML_MONTHS:
            out.append(f"<h3>{_e(month)}</h3>")
            out += [
                _fold(f"stage-{b['id']}", b["id"] in unfolded, _head(b), _body(b))
                for b in group
            ]
            continue
        ids: str = ", ".join(_id(b["id"]) for b in group)
        n: int = sum(b["entries"] for b in group)
        out.append(
            f'<p><b>{_e(month)}</b> {ids} <span class="tag">{n} entries</span></p>')
    return "".join(out)


def _unstaged_html(u: story.shapes.Unstaged) -> str:
    """What stands outside a stage, "" for nothing."""
    if not u["entries"]:
        return ""
    return (f'<p class="mute">Outside a stage: '
            f"{story.data.count(u['entries'], 'entry', 'entries')} "
            f"({_e(story.text.by_type(u))}). <code>rk list --all</code></p>"
            + _items([_item(x) for x in u["items"]]))


def render_html(told: story.shapes.Story) -> str:
    """One self-contained page to save: summary, the status (strip and chapters),
    releases, the stages on a time axis, the now block, then the closed stages newest
    first by month; older stages fold, the oldest months to one line. An id is text
    with `rk show <ID>` as its hint."""
    p: story.shapes.Project = told["project"]
    return "".join([
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>Project story</title><style>{CSS}</style></head><body><main>",
        "<h1>Project story</h1>",
        '<p class="mute">A saved copy, its ids are plain text. <code>rk ui</code> '
        "opens on the status page, where they are links.</p>",
        f'<p class="mute">{p["stages"]} stages, {p["entries"]} entries, '
        f'{_e(p["first"] or "?")} .. {_e(p["last"] or "?")}, {p["active_days"]} '
        f'active days, {p["sessions"]} sessions. Find any entry with '
        "<code>rk show &lt;ID&gt;</code>.</p>",
        _overview_html(told),
        _releases_html(told),
        _strip(told["stages"], p["last"]),
        _now_html(told["now"]),
        '<section id="past"><h2>Past stages, newest first</h2>',
        _past_html(told["stages"]),
        _unstaged_html(told["unstaged"]),
        "</section></main></body></html>\n",
    ])

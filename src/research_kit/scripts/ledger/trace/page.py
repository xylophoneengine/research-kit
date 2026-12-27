"""The story as one page to save (`rk story --format html`): no script, no
external URL.
"""

from __future__ import annotations

import html
import re

from research_kit.scripts.ledger import trace

HTML_OPEN_CLOSED: int = 3  # newest closed stages unfolded in the page
HTML_RELEASES: int = 12  # newest releases with a card

# ---- html: small parts --------------------------------------------------------------

CSS: str = """
:root{color-scheme:light dark;--fg:#1c1c1c;--bg:#fafaf8;--mute:#6a6a66;--line:#d8d6cf;
--card:#fff;--acc:#2a5db0;--ok:#3a7d44}
@media (prefers-color-scheme:dark){:root{--fg:#e6e6e2;--bg:#161618;--mute:#9a9a94;
--line:#34343a;--card:#1e1e22;--acc:#7aa7ec;--ok:#74c083}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}
main{max-width:70rem;margin:0 auto;padding:1rem 1.2rem 4rem}
h1{font-size:1.5rem;margin:.4rem 0}h2{font-size:1.15rem;margin:2rem 0 .6rem;
border-bottom:1px solid var(--line);padding-bottom:.2rem}
code,.id{font:13px ui-monospace,monospace}a.id{color:var(--acc);text-decoration:none}
a.id:hover{text-decoration:underline}.mute{color:var(--mute)}
.card{background:var(--card);border:1px solid var(--line);border-radius:6px;
padding:.6rem .9rem;margin:.6rem 0}
details.stage{background:var(--card);border:1px solid var(--line);border-radius:6px;
margin:.5rem 0}details.stage>summary{cursor:pointer;padding:.5rem .8rem;
list-style-position:inside}
details.stage[open]>summary{border-bottom:1px solid var(--line)}
.body{padding:.4rem .9rem .7rem}dl{display:grid;grid-template-columns:7.5rem 1fr;
gap:.2rem .8rem;margin:.3rem 0}dt{color:var(--mute)}dd{margin:0}
ul{margin:.1rem 0;padding-left:1.1rem}li{margin:.1rem 0}
.tag{font-size:12px;color:var(--mute)}
.rel{font-size:12px;font-weight:600;border:1px solid var(--ok);color:var(--ok);
border-radius:3px;padding:0 .35rem}
.rels{display:flex;flex-wrap:wrap;gap:.5rem;margin:.4rem 0}
.rels .card{margin:0;padding:.3rem .7rem}
"""


def _e(text: object) -> str:
    """`text` as it may stand in the page and in an attribute."""
    return html.escape(str(text), quote=True)


def _id(eid: str) -> str:
    """An entry id with the command that shows it: a saved file has no server that a
    link could lead to."""
    t: str = _e(eid)
    return f'<code class="id" title="rk show {t}">{t}</code>'


def _item(x: trace.shapes.Brief) -> str:
    """Entry `x` as a line of a list."""
    return (f"<li>{_id(x['id'])} <span class=\"mute\">{_e(x['owner'] or '-')}"
            f"</span> {_e(x['title'])}</li>")


def _defs(rows: list[tuple[str, str]]) -> str:
    """Labels with their markup beside them: the body of a stage or of the strip."""
    return '<div class="body"><dl>' + "".join(
        f"<dt>{_e(k)}</dt><dd>{v}</dd>" for k, v in rows) + "</dl></div>"


def _fold(name: str, is_open: bool, head: str, body: str) -> str:
    """A stage that folds, with `name` as its anchor."""
    return (f'<details class="stage" id="{_e(name)}"{" open" if is_open else ""}>'
            f"<summary>{head}</summary>{body}</details>")


# ---- html: the sections of the page -------------------------------------------------


def _rows_html(rows: trace.text.Rows, prefixes: list[str]) -> str:
    """`rows` as markup, each id in them as `_id` shows one; an id starts with one of
    `prefixes`, so UTF-8 is none."""
    ids: re.Pattern[str] = re.compile(
        rf"\b(?:{'|'.join(map(re.escape, prefixes))})-[1-9][0-9]*\b")

    def line(text: str) -> str:
        """One line of a row."""
        return ids.sub(lambda m: _id(m[0]), _e(text))

    return _defs([(label, "<br>".join(map(line, lines))) for label, lines in rows])


def _overview_html(told: trace.shapes.Story) -> str:
    """The strip and the chapters, newest first: what `rk story` prints."""
    head, rows = trace.text.strip_rows(told)
    year: str = told["project"]["last"][:4]
    chapters: str = "".join(
        _fold(
            f"chapter-{b['id']}", b["open"] or k < HTML_OPEN_CLOSED,
            f"{_id(b['id'])} <b>{_e(b['title'])}</b> "
            f'<span class="mute">{_e(trace.text.chapter_head(b, year))}</span>',
            _rows_html(trace.text.chapter_rows(b), told["prefixes"]),
        )
        for k, b in enumerate(reversed(told["stages"]))
    )
    none: str = '<p class="mute">no stage yet</p>'
    return (
        f'<section id="overview"><h2>{_e(head)}</h2><div class="card">'
        f"{_rows_html(rows, told['prefixes'])}</div></section>"
        '<section id="chapters"><h2>Stages, newest first</h2>'
        f"{chapters or none}</section>"
    )


def _releases_html(told: trace.shapes.Story) -> str:
    """One card per release, newest first, with its date, its entry and the stage it
    belongs to, a link when that is in the page; and what happened since the newest."""
    rel: list[trace.shapes.Release] = told["releases"]
    here: set[str] = {b["id"] for b in told["stages"]}

    def stage(sid: str) -> str:
        """The stage of a release."""
        if sid in here:
            return f' <a class="id" href="#chapter-{_e(sid)}">{_e(sid)}</a>'
        return f" {_id(sid)}" if sid else ""

    if not rel:
        return ('<section id="releases"><h2>Releases</h2><p class="mute">No release '
                "marked. Mark one with <code>rk set &lt;ID&gt; --milestone "
                "&lt;name&gt;</code>.</p></section>")
    cards: str = "".join(
        f'<div class="card"><span class="rel">{_e(r["name"])}</span> {_e(r["date"])} '
        f'{_id(r["id"])}{stage(r["stage"])}</div>'
        for r in rel[:HTML_RELEASES]
    )
    more: str = (f'<p class="tag">+{len(rel) - HTML_RELEASES} older: '
                 "<code>rk story --all</code></p>" if len(rel) > HTML_RELEASES else "")
    sr: trace.shapes.SinceRelease = told["since_release"]
    return (
        f'<section id="releases"><h2>Releases</h2><div class="rels">{cards}</div>'
        f'{more}<p class="mute">Since {_e(sr["name"])}: '
        f'{trace.data.count(sr["done"], "task")} '
        f'done, {trace.data.count(sr["decisions"], "decision")}.</p></section>'
    )


def _unstaged_html(u: trace.shapes.Unstaged) -> str:
    """What stands outside a stage, "" for nothing."""
    if not u["entries"]:
        return ""
    return (f'<section id="unstaged"><h2>Outside a stage</h2><p class="mute">'
            f"{trace.data.count(u['entries'], 'entry', 'entries')} "
            f"({_e(trace.text.by_type(u))}). <code>rk list --all</code></p>"
            f"<ul>{''.join(map(_item, u['items']))}</ul></section>")


def render_html(told: trace.shapes.Story) -> str:
    """One self-contained page to save: summary, the status (strip and chapters),
    releases, what stands outside a stage; older stages fold. An id is text with
    `rk show <ID>` as its hint."""
    p: trace.shapes.Project = told["project"]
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
        _unstaged_html(told["unstaged"]),
        "</main></body></html>\n",
    ])

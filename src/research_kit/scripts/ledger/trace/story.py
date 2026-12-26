"""rk story: how a project evolved, stage by stage.

The command: its options, and which form of the story it prints. data.py builds the
story, overview.py its strip and chapters, thread.py the way from a stage's decisions
to the proof; text.py and page.py draw it; shapes.py says which fields its data has.

Usage:
  rk story [--repo DIR] [--stage S-n] [--format text|json|html] [--full | --all]
  rk trace <ID | PATH | COMMIT> [--repo DIR] [--up | --down] [--depth N]
           [--json]

`rk trace` (way.py) walks the links of one entry (what led to it, what came of it),
lists the entries that touched or named one file, or says what a commit was for; same
index, nothing written.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sqlite3
import sys
from pathlib import Path

from research_kit.scripts import constants, ledger
from research_kit.scripts.ledger import arguments, persistence, project, search, trace
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import sqlite


# ---- the story as data --------------------------------------------------------------
@search.query.snapshot
def build(
    con: sqlite3.Connection, stage: str = "", repo: Path | None = None,
    visit: str = "", had: frozenset[int] | None = None,
) -> trace.shapes.Story:
    """The story as JSON-ready data, from an open index
    (persistence.reading.open_index).

    `stage`: only that stage's block (`stages` is empty for an unknown id); `releases`,
    `project`, `strip` and `unstaged` always describe the whole ledger. Stages are in
    ledger order (oldest first); a renderer may reverse them. `visit`: when the user
    looked last (`visits.Visits.since`), the strip starts there; `had`: the ledger's
    lines at that visit (`lines_then`), None when they are not known. `repo`: where the
    ledger is, for what changed since a result was checked. Runs no git."""
    led: trace.data.Ledger = trace.data.Ledger(con)
    digests: list[trace.shapes.Digest] = [
        trace.data.digest(led, s) for s in led.stages if stage in ("", s.id)]
    again: dict[str, list[str]] = _again(led, repo)
    new: set[int] | None = (
        None if had is None else trace.visits.new_lines(con, had))
    return {
        "version": 4,
        "query": {"stage": stage},
        "project": trace.data.project_numbers(led),
        "prefixes": sorted(
            {*led.prefixes.values(), *(i.rsplit("-", 1)[0] for i in led.state)}),
        "releases": [
            {"name": r["name"], "date": r["date"], "id": r["id"], "stage": r["stage"]}
            for r in led.releases
        ],
        "since_release": trace.data.since_release(led),
        "strip": trace.overview.strip_data(
            led, trace.overview.Strip(led, visit, new), again
        ),
        "stages": [
            {**b, "chapter": trace.overview.chapter(led, b, again[b["id"]])}
            for b in digests
        ],
        "unstaged": trace.data.unstaged(led),
    }


def _again(led: trace.data.Ledger, repo: Path | None) -> dict[str, list[str]]:
    """What of each stage's result to check again; reads the ledger only when a result
    was checked, and nothing without `repo`."""
    log: list[tuple[int, dict[str, object]]] = []
    if repo is not None and any(s.extra.get("result_check") for s in led.stages):
        log = persistence.reading.read_events(repo)
    return {s.id: entry_types.stage.changed_since_check(log, s) for s in led.stages}

COMMANDS: tuple[str, ...] = ("story", "trace")  # the names rk.py hands to main()

# ---- rk story -----------------------------------------------------------------------
def _options() -> argparse.ArgumentParser:
    """The options of rk story."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk story",
        description="How the project evolved, stage by stage. Reads the ledger's "
        "index; writes nothing.",
    )
    p.add_argument("--repo", type=Path, help="dir holding pm/ledger.jsonl")
    p.add_argument("--stage", default="", metavar="S-n",
                   help="one stage, in full, with the way from its decisions to the "
                   "proof")
    p.add_argument("--format", choices=("text", "json", "html"), default="text")
    p.add_argument("--full", "--all", dest="full", action="store_true",
                   help="every stage in full, every release (text)")
    return p


def main(argv: list[str]) -> int:
    """`rk story ...` or `rk trace ...`; `argv[0]` is the command name when rk.py
    passes it (no name: `story`)."""
    if argv and argv[0] in COMMANDS:
        name, *argv = argv
        if name == "trace":
            return trace.way.trace_main(argv)
    a: argparse.Namespace = _options().parse_args(argv)
    try:
        repo: Path = arguments.checks.repo_of(a)
        with contextlib.closing(persistence.reading.open_index(repo)) as con:
            visits: trace.visits.Visits = trace.visits.Visits(
                constants.STATE_DIR, repo)
            visit: str = visits.since()
            data: trace.shapes.Story = build(
                con, a.stage, repo, visit, visits.lines_then(visit))
            threads: list[trace.shapes.Thread] = [
                trace.thread.thread(con, repo, b["id"]) for b in data["stages"]
                if a.format == "text" and (a.stage or a.full and b["open"])
            ]
    except ledger.errors.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except sqlite3.Error as e:
        sqlite.database.doubt(e)
        print(sqlite.database.index_error(e), file=sys.stderr)
        return 1
    if a.stage and not data["stages"]:
        print(f"error: no stage {a.stage}", file=sys.stderr)
        return 1
    search.hook_texts.note_search(repo, project.session.session_id())
    if a.format == "json":
        print(json.dumps(data))
    elif a.format == "html":
        sys.stdout.write(trace.page.render_html(data))
    else:
        sys.stdout.write(trace.text.render_text(data, a.full, threads))
    return 0

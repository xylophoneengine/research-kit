"""rk story: how a project evolved, stage by stage, and where it is now.

The command: its options, and which form of the story it prints. data.py builds the
story, overview.py its strip and chapters, thread.py the way from a stage's decisions
to the proof; text.py and page.py draw it; shapes.py says which fields its data has.

Usage:
  rk story [--repo DIR] [--stage S-n] [--since YYYY-MM-DD]
           [--format text|json|html] [--full | --all]
  rk trace <ID | PATH | COMMIT> [--repo DIR] [--up | --down] [--depth N]
           [--json]

`rk trace` (trace.py) walks the links of one entry (what led to it, what came of it),
lists the entries that touched or named one file, or says what a commit was for; same
index, nothing written.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import sqlite3
import sys
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, search, story

COMMANDS: tuple[str, ...] = ("story", "trace")  # the names rk.py hands to main()
# where the viewer keeps its files, and so the user's visits (viewer/running.py, a test
# compares)
STATE_DIR: Path = Path.home() / ".cache" / "research-kit" / "ui"

# ---- rk story -----------------------------------------------------------------------


def _since(value: str) -> str:
    """The value of --since; refuses what is no day."""
    if value == "":  # the default
        return value
    if not story.data.DAY_RE.match(value):
        raise argparse.ArgumentTypeError(f"want YYYY-MM-DD, got {value!r}")
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a day: {value!r}") from None
    return value


def _options() -> argparse.ArgumentParser:
    """The options of rk story."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk story",
        description="How the project evolved, stage by stage, and where it is "
        "now. Reads the ledger's index; writes nothing.",
    )
    p.add_argument("--repo", type=Path, help="dir holding pm/ledger.jsonl")
    p.add_argument("--stage", default="", metavar="S-n",
                   help="one stage, in full, with the way from its decisions to the "
                   "proof")
    p.add_argument("--since", type=_since, default="", metavar="YYYY-MM-DD",
                   help="only stages open, planned or active since that day")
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
            return story.trace.trace_main(argv)
    a: argparse.Namespace = _options().parse_args(argv)
    try:
        repo: Path = ledger.inputs.repo_of(a)
        with contextlib.closing(search.index.open_index(repo)) as con:
            visit: str = story.overview.last_visit(repo, STATE_DIR)
            data: story.shapes.Story = story.data.build(
                con, a.stage, a.since, repo, visit,
                story.overview.lines_then(repo, STATE_DIR, visit))
            threads: list[story.shapes.Thread] = [
                story.thread.thread(con, repo, b["id"]) for b in data["stages"]
                if a.format == "text" and (a.stage or a.full and b["open"])
            ]
    except core.model.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except sqlite3.Error as e:
        print(core.store.index_error(e), file=sys.stderr)
        return 1
    if a.stage and not data["stages"]:
        print(f"error: no stage {a.stage}", file=sys.stderr)
        return 1
    search.hook_texts.note_search(repo, core.model.session_id())
    if a.format == "json":
        print(json.dumps(data))
    elif a.format == "html":
        sys.stdout.write(story.page.render_html(data))
    else:
        sys.stdout.write(story.text.render_text(data, a.full, threads))
    return 0

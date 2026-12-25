"""The commands of the lookup with their options, and `main` (rk.py calls it).

find.py has rk find and rk inforce, focus.py rk brief and rk focus, upkeep.py rk index,
entry_ops/pins.py rk pin and rk unpin; what they share is in lookup.py, which knows none
of them.
Reads go through the derived index (search/index.py); only `pin` / `unpin` write the
ledger, as a plain `set` event with the boolean field `pin` (no new event type, so an
older kit still reads the file). Run through rk.py:

  rk find TEXT... [--type T] [--in-force] [--stage S] [--limit N] [--json] [--explain]
  rk inforce [TEXT...] [--file PATH] [--stage S] [--pinned] [--limit N] [--json]
  rk brief [--sid SID] [--budget N]      rk focus [--sid SID] [--compact]
  rk pin ID... [--note WHY]              rk unpin ID... [--note WHY]
  rk index [status | rebuild | drop | path] [--embed]
"""

from __future__ import annotations

import argparse
import sqlite3
from collections.abc import Callable
from pathlib import Path

from research_kit.scripts.ledger import core, entry_ops, search

COMMANDS: tuple[str, ...] = (
    "find", "inforce", "brief", "focus", "index", "pin", "unpin"
)


def _parser() -> argparse.ArgumentParser:
    """The parser of all commands of the lookup."""
    common: argparse.ArgumentParser = argparse.ArgumentParser(
        add_help=False, allow_abbrev=False
    )
    common.add_argument("--repo", type=Path, default=None)
    common.add_argument("--who", default="lead")
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk", allow_abbrev=False
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = p.add_subparsers(
        dest="cmd", required=True
    )
    for options in (
        search.find.find_options, search.find.inforce_options,
        search.focus.brief_options, search.focus.focus_options,
        entry_ops.pins.pin_options,
        search.upkeep.index_options,
    ):
        options(commands, common)
    return p


HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "find": search.find.cmd_find, "inforce": search.find.cmd_inforce,
    "brief": search.focus.cmd_brief,
    "focus": search.focus.cmd_focus, "pin": entry_ops.pins.cmd_pin,
    "unpin": entry_ops.pins.cmd_pin, "index": search.upkeep.cmd_index,
}


def main(argv: list[str]) -> int:
    """Runs the command in `argv`, prints what refuses it; the exit code."""
    a: argparse.Namespace = _parser().parse_args(argv)
    try:
        return HANDLERS[a.cmd](a)
    except (search.lookup.RecallError, core.model.LedgerError) as e:
        print(f"error: {e}")
        return 1
    except sqlite3.Error as e:  # `rk index` asks the file itself: busy, read-only
        print(f"error: the index: {e} (try again; `rk index drop` removes it, the "
              "next command builds a new one)")
        return 1

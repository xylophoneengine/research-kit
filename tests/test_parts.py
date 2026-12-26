#!/usr/bin/env python3
"""Tests for ledger/persistence/jsonl/weekly.py, the ledger as one file per week. Run:
python3 -I test_parts.py (PASS/FAIL per test)."""

from __future__ import annotations

import json
import os
import random
import sys
import tempfile
import traceback
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import ledger_lines  # noqa: E402
import test_story  # noqa: E402

from research_kit.scripts import ledger, migrations
from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import jsonl
from research_kit.scripts.migrations import v0_3_9_to_v0_3_10

PROJECT: str = "2759968089795531"
OTHER: str = "0123456789abcdef"
WEEK: str = "2027/01-W01-ledger.jsonl"


def sample() -> list[str]:
    """The made-up ledger of test_story, and the kinds of line that it has not."""
    return [
        *test_story.ledger_lines(),
        test_story.ev("2026-03-06T09:00", "set", "T-4", note="a } and \"ids\": {"),
        test_story.ev("2026-03-06T09:01", "renumber", "T-4", to="T-9"),
    ]


def refused(call: Callable[[], object]) -> str:
    """What `call` is refused with."""
    try:
        call()
    except ledger.errors.LedgerError as e:
        return str(e)
    raise AssertionError("read, though it needs a newer rk")


def test_a_newer_form_stops() -> None:
    """A higher number in a marker or in a first line of this project, wherever it
    stands, and one that is no number. Not in another project's file."""
    marker: bytes = jsonl.weekly.marker(PROJECT)
    head: bytes = jsonl.weekly.head(PROJECT, WEEK)
    line: bytes = sample()[0].encode() + b"\n"
    said: str = (
        "this ledger has form 3, this rk reads up to form 2: update research-kit"
    )
    for new in (b'"form": 3', b'"form": "x"'):
        later: bytes = marker.replace(b'"form": 2', new)
        assert later != marker, new
        assert refused(lambda: jsonl.weekly.marker_of(later)) == said
    head3: bytes = head.replace(b'"form": 2', b'"form": 3')
    for data in (head3, head + line + head3, head3 + head):
        for name in (WEEK, "copy.jsonl"):
            assert refused(lambda: jsonl.weekly.fault(data, PROJECT, name)) == said
    foreign: jsonl.weekly.Fault | None = jsonl.weekly.fault(head3, OTHER, WEEK)
    assert foreign is not None and not foreign.counts, foreign


def test_the_bytes_that_computers_share() -> None:
    """The move of frozen/form-1.jsonl gives frozen/form-2, byte for byte: the names of
    the files, their first lines, the marker, the ids. Red means that two computers
    would come to other files or other ids, for ever. Then the code changes back, or the
    step keeps a copy of the old code; once 0.3.10 is out, the files in frozen/ never
    change."""
    frozen: Path = Path(__file__).resolve().parent / "frozen"
    want: dict[str, bytes] = {
        p.relative_to(frozen / "form-2").as_posix(): p.read_bytes()
        for p in (frozen / "form-2").rglob("*.jsonl")
    }
    assert len(want) == 5, want.keys()
    with tempfile.TemporaryDirectory() as d:
        pm: Path = Path(d) / "pm"
        pm.mkdir()
        (pm / "ledger.jsonl").write_bytes((frozen / "form-1.jsonl").read_bytes())
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(Path(d) / "cache")}):
            migrations.migrate(Path(d))
        got: dict[str, bytes] = {
            p.relative_to(pm).as_posix(): p.read_bytes()
            for p in (pm / "ledger.jsonl", *(pm / "ledger").rglob("*.jsonl"))
        }
    assert got == want, got
    after: bytes = (  # a line that rk writes after the move has a sum too
        b'{"ts": "2026-12-25T09:00:00+01:00", "who": "lead", "ev": "set", '
        b'"id": "T-1", "f": {"status": "done"}, "ids": {"T-1": "7dc60da36263b0b7"}, '
        b'"sum": "3dd0fc06"}'
    )
    assert jsonl.line.summed(json.loads(after)) == after
    assert jsonl.line.sum_fits(after) is True


def test_more_and_less_give_the_whole_value() -> None:
    """Of two computers that add the same or another link, in either order."""
    old_file: dict[str, object] = {"path": "a", "add": 1}
    new_file: dict[str, object] = {"path": "a", "add": 2}
    state: core.entry.State = entry_types.fold.fold([(1, json.loads(sample()[2]))])
    e: core.entry.Entry = state["T-1"]
    e.files, e.note = [old_file, {"path": "b"}], "n"
    change: core.change.Event = {
        "f": {"status": "done"},
        "less": {"links": ["D-1"], "files": ["b"], "nothing": ["x"]},
        "more": {"links": ["D-9"], "note": " and more", "files": [new_file]},
    }
    got: dict[str, object] = core.entry.whole(change, e)
    assert got == {
        "status": "done", "links": ["D-9"], "files": [new_file], "note": "n and more",
    }, got
    one: core.change.Event = {"f": {}, "more": {"links": ["D-2"]}}
    two: core.change.Event = {"f": {}, "more": {"links": ["D-2", "D-3"]}}
    ends: list[set[str]] = []
    for order in ((one, two), (two, one)):
        e.links = ["D-1"]
        for line in order:
            core.entry.apply_fields(e, core.entry.whole(line, e), 1)
        assert len(e.links) == 3, e.links
        ends.append(set(e.links))
    assert ends[0] == ends[1] == {"D-1", "D-2", "D-3"}, ends


def main() -> int:
    """Runs every test of this file; 1 when one failed."""
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    failed: int = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception:
            failed += 1
            print(f"FAIL {name}")
            traceback.print_exc(limit=-3, file=sys.stdout)
    return int(failed > 0)


if __name__ == "__main__":
    sys.exit(main())

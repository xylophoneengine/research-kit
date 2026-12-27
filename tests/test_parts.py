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
    odd: str = said.replace("form 3", "a form that is no number")  # DB-407
    for new, why in ((b'"form": 3', said), (b'"form": "x"', odd)):
        later: bytes = marker.replace(b'"form": 2', new)
        assert later != marker, new
        assert refused(lambda: jsonl.weekly.marker_of(later)) == why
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

    def row(path: str, commit: str = "", add: int = 1) -> dict[str, object]:
        """A file of an entry."""
        return {"path": path, "old": "", "status": "A", "add": add, "del": 0,
                "commit": commit}

    new_file: dict[str, object] = row("a", add=2)
    state: core.entry.State = entry_types.fold.fold([(1, json.loads(sample()[2]))])
    e: core.entry.Entry = state["T-1"]
    e.files, e.note = [row("a"), row("b")], "n"
    change: core.change.Event = {
        "f": {"status": "done"},
        "less": {"links": ["D-1"], "files": [":b"], "nothing": ["x"]},
        "more": {
            "links": ["D-9"], "note": "and more", "files": [new_file],
            "of a newer rk": ["x", "y"], "too": "a text",
        },
    }
    got: dict[str, object] = core.entry.whole(change, e)
    assert got == {
        "status": "done", "links": ["D-9"], "files": [new_file], "note": "n\nand more",
        "of a newer rk": "x, y", "too": "a text",
    }, got
    core.entry.apply_fields(e, {**got, "files": []}, 1)  # refuses no unknown field
    e.files = [row("a", "1a2b3c4"), row("a", "5d6e7f8")]
    e.extra["fixes"] = "DB-1, DB-2"
    said: core.change.Event = {"ev": "set", "id": "T-1", "f": {  # as a command has it
        "status": "open", "links": ["D-9", "DB-3"], "fixes": "DB-2, DB-3",
        "files": e.files[1:], "note": "n\nand more\nlast", "corrections": "first",
    }, "kit": "0.3.10"}
    line: bytes = jsonl.line.summed(core.entry.parted(said, e))
    assert line == (  # and as it is written; it never changes
        b'{"ev": "set", "id": "T-1", "f": {"status": "open"}, '
        b'"less": {"fixes": ["DB-1"], "files": ["1a2b3c4:a"]}, '
        b'"more": {"links": ["DB-3"], "fixes": ["DB-3"], "note": "last", '
        b'"corrections": "first"}, "kit": "0.3.10", "sum": "5405b1f0"}'
    ), line
    assert core.entry.whole(json.loads(line), e) == said["f"]
    said["f"] = {"note": "another"}  # --note-replace
    assert core.entry.parted(said, e) == said
    same: dict[str, object] = {"note": e.note, "links": e.links, "files": e.files}
    said["f"] = {**same, "title": "x"}  # no empty `less` or `more`, and no whole note
    assert core.entry.parted(said, e) == {**said, "f": {"title": "x"}}
    # what a command named goes into the line, also what is there: it may be gone there
    named: core.change.Event = {**said, "f": {"title": "x"}, core.entry.TYPED: {
        "fixes": ["DB-2"], "note": "n\nand more\nx", "links": [],
    }}
    named["f"] = {"title": "x", "note": "n\nand more\nx"}  # --note-replace, whole
    assert core.entry.parted(named, e) == {
        "ev": "set", "id": "T-1", "f": named["f"], "more": {"fixes": ["DB-2"]},
        "kit": "0.3.10",
    }, core.entry.parted(named, e)
    # one commit by hashes of two lengths, and another one that begins like it
    e.commits, e.files = ["1a2b3c4", "9f"], [row("a", "1a2b3c4"), row("b", "1a2b3c4")]
    e.extra["changes"] = "1a2b3c4:ff, 5d6e7f8:"
    long, other = "1a2b3c4d5e6f", "1a2b3c4d5e70"
    change = {"f": {}, "less": {"files": [f"{long}:b"]}, "more": {
        "commits": [long, other], "changes": [f"{long}:ff", "5d6e7f8:00"],
        "files": [row("a", long, 3)],
    }}
    got = core.entry.whole(change, e)
    assert got == {
        "commits": [long, "9f", other], "files": [row("a", long, 3)],
        "changes": f"{long}:ff, 5d6e7f8:, 5d6e7f8:00",
    }, got
    e.files = [row("a", long)]
    got = core.entry.whole({"f": {}, "more": {"files": [row("a", "1a2b3c4", 9)]}}, e)
    assert got == {"files": [row("a", long, 9)]}, got
    # of a newer rk: a field of any kind, a row with more keys, another status letter
    core.entry.apply_fields(e, {
        "seen": ["Mac", 1], "effort": 5, "by": {"a": [1, 2]},
        "files": [{**row("a"), "status": "T", "mode": "x"}],
    }, 1)
    assert [e.extra[k] for k in ("seen", "effort", "by")] == [
        "Mac, 1", "5", '{"a":[1,2]}'
    ], e.extra
    assert e.files == [{**row("a"), "status": "M"}], e.files
    e.files = [row("a:b", x) for x in ("", "1a2b3c4")]
    change = {  # a path with a colon; an item that goes and comes, one that is there
        "f": {}, "less": {"files": [":a:b"], "links": ["D-9"]},
        "more": {"links": ["D-9", "D-9"], "fixes": ["DB-2"]},
    }
    got = core.entry.whole(change, e)
    assert got == {
        "files": e.files[1:], "links": [*(x for x in e.links if x != "D-9"), "D-9"],
        "fixes": "DB-1, DB-2",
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

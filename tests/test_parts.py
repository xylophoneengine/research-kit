#!/usr/bin/env python3
"""Tests for ledger/core/parts.py, the ledger as one file per week. Run:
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

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import ledger_lines  # noqa: E402
import test_story  # noqa: E402
from research_kit.scripts.ledger.core import model, parts  # noqa: E402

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


def test_a_week_goes_by_the_date_in_the_line() -> None:
    """The turn of the year, and a zone that is already a day further."""
    assert parts.week_name("2027-01-01T09:00:00+01:00") == "2026/12-W53-ledger.jsonl"
    assert parts.week_name("2027-01-04T00:30:00+14:00") == WEEK
    assert parts.week_name("2024-12-30T09:00:00+00:00") == "2025/01-W01-ledger.jsonl"


def test_sixty_years_of_names() -> None:
    """One name per week, and sorted by name is sorted by date."""
    first: date = date(2000, 1, 3)  # a Monday
    names: list[str] = []
    for n in range(60 * 366):
        day: date = first + timedelta(days=n)
        name: str = parts.week_name(day.isoformat())
        if day.isoweekday() == 1:
            names.append(name)
        assert name == names[-1], (day, name)
    assert names == sorted(names) and len(set(names)) == len(names)


def test_old_lines_go_to_their_own_week() -> None:
    """A line of last week, or of a clock that is behind, written after newer ones."""
    late: list[str] = [
        test_story.add("2026-12-28T09:00", "T-1", "task", "a", "open", ""),
        test_story.add("2026-12-24T09:00", "T-2", "task", "b", "open", ""),
        test_story.ev("2020-01-01T09:00", "set", "T-1", status="done"),
    ]
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d)
        ledger_lines.write(repo, late, PROJECT)
        assert sorted(parts.stats(repo)) == [
            "2020/01-W01-ledger.jsonl",
            "2026/12-W52-ledger.jsonl",
            "2026/12-W53-ledger.jsonl",
        ]
        assert ledger_lines.read(repo) == late[::-1]


def test_both_forms_give_the_lines_back() -> None:
    """The helper of the suites: written and appended, then read."""
    lines: list[str] = sample()
    lines.append(json.dumps(
        {"ts": "2026-03-07T09:00:00+01:00", "f": {"note": "a\u2028b"}},
        ensure_ascii=False,
    ))
    for project in ("", PROJECT):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = Path(d)
            ledger_lines.write(repo, lines[:5], project)
            ledger_lines.append(repo, *lines[5:])
            assert ledger_lines.read(repo) == lines, project


def test_the_fixed_lines_read_back() -> None:
    """The marker also between old lines, and behind an editor's mark."""
    old: bytes = sample()[0].encode() + b"\n"
    for raw in (parts.marker(PROJECT), old + parts.marker(PROJECT) + old,
                parts.BOM + parts.marker(PROJECT)):
        assert parts.marker_of(raw) == parts.Marker(PROJECT, parts.FORM), raw
        assert parts.projects(raw) == []
    assert parts.projects(old + parts.head(PROJECT, WEEK)) == [PROJECT]
    first: dict[str, str] = json.loads(parts.head(PROJECT, WEEK))
    assert first["week"] == "2027-W01", first
    assert first["days"] == "2027-01-04 to 2027-01-10", first
    for no_marker in (b"", old, b'{"ev": "form"}\n', b'"ev": "form"\n'):
        assert parts.marker_of(no_marker) is None, no_marker


def test_a_newer_form_stops() -> None:
    """A line from the future: only a higher `needs` stops rk."""
    raw: bytes = parts.marker(PROJECT)
    later: bytes = raw.replace(b'"form": 2', b'"form": 3')
    assert parts.marker_of(later) == parts.Marker(PROJECT, 3)
    try:
        parts.marker_of(later.replace(b'"needs": 2', b'"needs": 3'))
    except model.LedgerError as e:
        assert "update research-kit" in str(e), e
    else:
        raise AssertionError("a form that needs a newer rk was read")


def test_the_bytes_that_computers_share() -> None:
    """Written out here: a change of any of them gives two computers other files or
    other ids."""
    first: bytes = (
        b'{"ledger": "2759968089795531", "week": "2027-W01", '
        b'"days": "2027-01-04 to 2027-01-10", "read me": "one line per change, '
        b'the newest last; rk writes this file, nobody edits it"}\n'
    )
    marker: bytes = (
        b'{"ts": "2027-01-01T00:00:00+00:00", "who": "rk", "ev": "form", "id": "E-1", '
        b'"f": {"form": 2, "needs": 2, "ledger": "2759968089795531", '
        b'"read me": "the ledger is in pm/ledger/, one file per week"}, '
        b'"kit": "0.3.10"}\n'
    )
    old: bytes = (
        b'{"ts": "2026-12-25T09:00:00+01:00", "who": "lead", "ev": "set", '
        b'"id": "T-1", "f": {"status": "done"}}'
    )
    with_ids: bytes = old[:-1] + b', "ids": {"T-1": "7dc60da36263b0b7"}}'
    summed: bytes = with_ids[:-1] + b', "sum": "3dd0fc06"}'
    add: model.Event = {
        "ts": "2026-12-25T09:00:00+01:00", "who": "lead", "ev": "add", "id": "T-1",
        "f": {"type": "task", "title": "x", "status": "open"}, "on": "abcd1234",
    }
    assert parts.head(PROJECT, WEEK) == first
    assert parts.marker(PROJECT) == marker
    assert parts.with_ids(old, {"T-1": "7dc60da36263b0b7"}) == with_ids
    assert parts.summed(json.loads(with_ids)) == summed
    assert parts.sum_fits(summed) is True
    assert parts.old_id(add) == "325e740ee75c25ba"
    assert parts.week_name("2027-01-01T09:00:00+01:00") == "2026/12-W53-ledger.jsonl"


def test_every_marker_line_counts() -> None:
    """Two markers joined by git, in either order: one that needs a newer rk stops.
    Half a marker does not hide the whole one."""
    ours: bytes = parts.marker(PROJECT)
    newer: bytes = ours.replace(b'"needs": 2', b'"needs": 3')
    for raw in (ours + newer, newer + ours):
        try:
            parts.marker_of(raw)
        except model.LedgerError:
            continue
        raise AssertionError(f"read, though one marker needs a newer rk: {raw!r}")
    half: bytes = ours[:120] + b"\n"
    for raw in (half + ours, ours + half):
        assert parts.marker_of(raw) == parts.Marker(PROJECT, parts.FORM), raw


def test_a_year_that_may_not_be_read_is_not_left_out() -> None:
    """Where the system lets a folder be closed: not on Windows, not for root."""
    with tempfile.TemporaryDirectory() as d:
        year: Path = Path(d) / parts.DIR_REL / "2027"
        year.mkdir(parents=True)
        year.chmod(0)
        try:
            if os.access(year, os.R_OK):
                return
            try:
                parts.stats(Path(d))
            except PermissionError:
                return
            raise AssertionError("a closed year was left out")
        finally:
            year.chmod(0o755)


def test_files_and_their_faults() -> None:
    """Size and time of each file; a damaged or foreign first line is named."""
    body: bytes = sample()[0].encode() + b"\n"
    good: bytes = parts.head(PROJECT, WEEK) + body
    spoiled: bytes = b"\0" + good[1:]
    foreign: bytes = parts.head(OTHER, WEEK) + body
    assert parts.fault(good, PROJECT, WEEK) is None
    assert parts.fault(b"", PROJECT, WEEK) is None
    in_copy: parts.Fault | None = parts.fault(spoiled, PROJECT, "copy.jsonl")
    other: parts.Fault | None = parts.fault(foreign, PROJECT, WEEK)
    for bad in (in_copy, other):
        assert bad is not None and not bad.counts and bad.why, bad
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d) / parts.DIR_REL
        assert parts.stats(Path(d)) == {}
        for name in (WEEK, "copy (1).jsonl", ".hidden.jsonl", ".new/a.jsonl", "a.txt"):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(good)
        found: dict[str, tuple[int, int]] = parts.stats(Path(d))
        assert sorted(found) == [WEEK, "copy (1).jsonl"], found
        assert found[WEEK] == (len(good), (root / WEEK).stat().st_mtime_ns)


def test_a_damaged_week_file_still_counts() -> None:
    """Named, and its lines are read: whether the first line is no JSON, names no
    project any more or is gone. A copy like that is not read."""
    body: bytes = sample()[0].encode() + b"\n"
    head: bytes = parts.head(PROJECT, WEEK)
    for first in (b"\0" + head[1:], head.replace(b'"ledger"', b'"ledgex"'), b""):
        in_week: parts.Fault | None = parts.fault(first + body, PROJECT, WEEK)
        assert in_week is not None and in_week.counts and in_week.why, first
        in_copy: parts.Fault | None = parts.fault(first + body, PROJECT, "c.jsonl")
        assert in_copy is not None and not in_copy.counts, first


def test_the_fixed_lines_may_stand_anywhere() -> None:
    """Git can put other lines before them when it joins two sides."""
    old: bytes = sample()[0].encode() + b"\n"
    joined: bytes = old + parts.head(PROJECT, WEEK) + old
    assert parts.fault(joined, PROJECT, WEEK) is None
    assert parts.fault(joined, PROJECT, "copy.jsonl") is None
    found: parts.Marker | None = parts.marker_of(old + parts.marker(PROJECT) + old)
    assert found == parts.Marker(PROJECT, parts.FORM), found


def test_ids_there_and_back() -> None:
    """The old bytes stay letter for letter, on every kind of line."""
    rng: random.Random = random.Random(804)
    lines: list[bytes] = [x.encode() for x in sample()]
    lines.append(b'{"ev": "set", "id": "T-1", "f": {"n": 1, "ids": {"a": "b"}}}')
    for line in lines:
        ev: model.Event = json.loads(line)
        ids: dict[str, str] = {str(ev["id"]): f"{rng.getrandbits(64):016x}"}
        more: bytes = parts.with_ids(line, ids)
        assert more.startswith(line[:-1]) and parts.line_ids(json.loads(more)) == ids
        assert parts.without_ids(more) == line, more
        assert parts.without_ids(line) == line, line
        assert parts.old_id(json.loads(more)) == model.line_key(ev)
        new: bytes = parts.summed(json.loads(more))
        assert parts.without_ids(new) == new, new


def test_a_wrong_sum_is_not_a_missing_one() -> None:
    """A changed line, one as it was written, one from before there were sums."""
    ev: model.Event = json.loads(sample()[2])
    line: bytes = parts.summed(ev)
    assert parts.sum_fits(line) is True
    assert parts.summed(json.loads(line)) == line
    assert parts.sum_fits(line.replace(b"T-1", b"T-7")) is False
    assert parts.sum_fits(sample()[2].encode()) is None
    assert parts.sum_fits(line[:-2] + b"xx") is None
    own: bytes = b'{"ev": "set", "f": {"a": "b", "sum": "1234567"}}'  # a field of f
    assert parts.sum_fits(own) is None


def test_a_new_number_keeps_the_history() -> None:
    """Every number of a line has its id, and by it the lines of one entry are found."""
    uid, two = "e501000000000000", "7dc60da36263b0b7"
    lines: list[model.Event] = [
        {"ev": "add", "id": "T-794", "ids": {"T-794": uid}},
        {"ev": "add", "id": "T-794", "ids": {"T-794": two}},
        {"ev": "renumber", "id": "T-794", "f": {"to": "T-795"},
         "ids": {"T-794": uid, "T-795": uid}},
        {"ev": "set", "id": "T-795", "ids": {"T-795": uid}},
    ]
    read: list[model.Event] = [json.loads(parts.summed(x)) for x in lines]
    mine: list[int] = [
        n for n, x in enumerate(read) if parts.line_ids(x)[str(x["id"])] == uid
    ]
    assert mine == [0, 2, 3], mine
    assert parts.line_ids({"ev": "set", "id": "T-1"}) == {}


def test_what_is_unknown_is_kept_and_named() -> None:
    """A later rk's field stays in the line and its value; its kind of line is named."""
    ev: model.Event = {"ev": "merge", "id": "T-1", "f": {"colour": "red"}, "new": [1]}
    assert parts.unknown_kind(ev) == "merge"
    assert all(parts.unknown_kind({"ev": x}) == "" for x in model.EVENTS)
    line: bytes = parts.summed(ev)
    got: model.Event = json.loads(line)
    assert got == {**ev, "sum": got["sum"]}
    old: bytes = json.dumps(ev).encode()
    assert parts.without_ids(parts.with_ids(old, {"T-1": "a" * 16})) == old
    e: model.Entry = model.fold([(1, json.loads(sample()[2]))])["T-1"]
    assert parts.whole(ev, e) == {"colour": "red"}


def test_more_and_less_give_the_whole_value() -> None:
    """Of two computers that add the same or another link, in either order."""
    old_file: dict[str, object] = {"path": "a", "add": 1}
    new_file: dict[str, object] = {"path": "a", "add": 2}
    state: model.State = model.fold([(1, json.loads(sample()[2]))])
    e: model.Entry = state["T-1"]
    e.files, e.note = [old_file, {"path": "b"}], "n"
    change: model.Event = {
        "f": {"status": "done"},
        "less": {"links": ["D-1"], "files": ["b"], "nothing": ["x"]},
        "more": {"links": ["D-9"], "note": " and more", "files": [new_file]},
    }
    got: dict[str, object] = parts.whole(change, e)
    assert got == {
        "status": "done", "links": ["D-9"], "files": [new_file], "note": "n and more",
    }, got
    one: model.Event = {"f": {}, "more": {"links": ["D-2"]}}
    two: model.Event = {"f": {}, "more": {"links": ["D-2", "D-3"]}}
    ends: list[set[str]] = []
    for order in ((one, two), (two, one)):
        e.links = ["D-1"]
        for line in order:
            model.apply_fields(e, parts.whole(line, e), 1)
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

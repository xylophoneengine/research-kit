#!/usr/bin/env python3
"""Tests for migrations/v0_3_9_to_v0_3_10/move.py and persistence/importing/copies.py:
a ledger in one file, which no other command reads, becomes weekly files, moves that
were broken off, halves that do not go together, second copies. The judge
is the reader of the old form over the old bytes.
Run: python3 -I test_moving.py (PASS/FAIL per test)."""

from __future__ import annotations

import contextlib
import json
import os
import random
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import BinaryIO
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import ledger_lines  # noqa: E402
import test_stand_in as stand  # noqa: E402
import test_story  # noqa: E402
import test_weeks  # noqa: E402

from research_kit.scripts import hook, ledger, migrations, rk
from research_kit.scripts.ledger import core, persistence, project, reports
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import stages
from research_kit.scripts.ledger.persistence import importing, jsonl, sqlite
from research_kit.scripts.migrations import v0_3_9_to_v0_3_10

LEDGER: str = ledger_lines.LEDGER
Line = dict[str, object]
Files = dict[str, bytes]


class PowerCut(Exception):
    """What stops a move in the middle."""


# ---- helpers ------------------------------------------------------------------------


@contextlib.contextmanager
def folder() -> Iterator[Path]:
    """A folder for the projects of one test, with a cache of its own."""
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d).resolve()
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(root / "cache")}):
            yield root


def old_project(repo: Path, raw: bytes = b"") -> Path:
    """A project whose ledger is the one file `raw`, else the one of test_story."""
    ledger_lines.write(repo, [])
    (repo / LEDGER).write_bytes(raw or story())
    return repo


def story() -> bytes:
    """The made-up ledger of test_story."""
    return "".join(x + "\n" for x in test_story.ledger_lines()).encode("utf-8")


def moved(repo: Path, raw: bytes = b"") -> Path:
    """A project that has moved. On Windows the move keeps the old file among the
    joined copies: away with it, so that a test sees only what it puts there."""
    migrations.migrate(old_project(repo, raw))
    shutil.rmtree(repo / jsonl.weekly.COPIES_REL, ignore_errors=True)
    return repo


def weeks(repo: Path) -> Files:
    """name below pm/ledger/ -> its bytes."""
    return {
        x: (repo / ledger.constants.DIR_REL / x).read_bytes()
        for x in jsonl.weekly.week_files(repo)
    }


def all_files(repo: Path) -> Files:
    """Every file of the project but those of the index."""
    return {
        x.relative_to(repo).as_posix(): x.read_bytes()
        for x in sorted(repo.rglob("*")) if x.is_file() and ".index" not in x.parts
    }


def task(eid: str, title: str, ts: str = "2026-03-06T09:00") -> str:
    """A task as an rk of the old form logs it."""
    return test_story.add(ts, eid, "task", title, "open", "", desc="d")


def uid_of(repo: Path, eid: str) -> str:
    """The fixed id of the entry `eid`."""
    with contextlib.closing(persistence.reading.open_index(repo)) as con:
        return str(
            con.execute("SELECT uid FROM entries WHERE id = ?", (eid,)).fetchone()[0]
        )


def since(repo: Path, eid: str, f: Line, ev: str = "set", **more: object) -> str:
    """A line about the entry `eid`, or a new one, as rk writes it after the move."""
    ids: dict[str, str] = {eid: core.change.line_key({"id": eid, "f": f, "new": 1})}
    if ev != "add":
        ids = {eid: uid_of(repo, eid)}
    line: Line = {
        "ts": "2026-03-20T09:00:00+01:00", "who": "lead", "ev": ev, "id": eid, "f": f,
        "kit": "0.3.10", "sid": test_story.SID, **more, "ids": ids,
    }
    return jsonl.line.summed(line).decode("ascii")


def new_task(repo: Path, eid: str, title: str) -> str:
    """The line of a new task after the move."""
    f: Line = {"type": "task", "title": title, "status": "open", "desc": "d"}
    return since(repo, eid, f, "add")


def titles(repo: Path) -> dict[str, str]:
    """title -> number, of every entry."""
    return {str(e["title"]): i for i, e in test_weeks.entries(repo).items()}


def command(repo: Path, *argv: str) -> tuple[int, str]:
    """`rk <argv>`: exit code and output."""
    return rk._inproc([*argv, "--repo", str(repo)], True)


def put(path: Path, data: bytes) -> None:
    """A sync service puts a file there, a minute ago."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    at: float = time.time() - 60
    os.utime(path, (at, at))


@contextlib.contextmanager
def settled() -> Iterator[None]:
    """A second file is joined at once, however young it is."""
    with mock.patch.object(importing.copies, "SETTLE_S", 0.0):
        yield


def refused(what: Callable[[], object]) -> str:
    """The words with which `what` is refused."""
    try:
        what()
    except ledger.errors.LedgerError as err:
        return str(err)
    raise AssertionError("it was not refused")


def git(repo: Path, *argv: str) -> str:
    """git in `repo`, with a name of its own."""
    out: subprocess.CompletedProcess[str] = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *argv],
        cwd=repo, capture_output=True, text=True, check=False,
    )
    assert out.returncode == 0, (argv, out.stdout, out.stderr)
    return out.stdout


# ---- the move -----------------------------------------------------------------------


def test_a_moved_ledger_is_the_same() -> None:
    """Every line and every entry, also where two computers used a number twice; two
    computers that move the same ledger come to the same bytes."""
    ledgers: list[bytes] = [story(), story().replace(b"\n", b"\r\n")]
    ledgers += [test_weeks.joined(random.Random(seed))[0] for seed in range(1, 9)]
    for n, raw in enumerate(ledgers):
        with folder() as root:
            one, two = moved(root / "one", raw), moved(root / "two", raw)
            assert test_weeks.entries(one) == test_weeks.fold_old(raw), n
            assert {
                jsonl.line.without_ids(x)
                for x in jsonl.weekly.lines_here(one, jsonl.weekly.week_names(one))
            } == {*raw.replace(b"\r\n", b"\n").split(b"\n")} - {b""}, n
            assert weeks(one) == weeks(two), n
            (kept,) = (one / jsonl.weekly.BACKUP_REL).glob("before-weeks-*.jsonl")
            assert kept.read_bytes() == raw, n
            before: Files = all_files(one)
            migrations.migrate(one)
            assert all_files(one) == before, n
            assert not (one / jsonl.weekly.SIDE_REL).exists(), n


STEPS: tuple[tuple[object, str], ...] = (  # in the order of the move
    (v0_3_9_to_v0_3_10.move, "_refuse_strangers"),
    (v0_3_9_to_v0_3_10.move, "_read"),
    (v0_3_9_to_v0_3_10.move, "_back_up"),
    (v0_3_9_to_v0_3_10.move, "_write_beside"),
    (v0_3_9_to_v0_3_10.move, "_compare"),
    (persistence.begin, "put_folder"),
    (persistence.begin, "_beside"),
    (persistence.begin, "_change_places"),
    (persistence.reading, "open_index"),
)


@contextlib.contextmanager
def power_cut(where: object, name: str, after: bool) -> Iterator[None]:
    """The step `name` is the last thing that happens; with `after` False it does not
    happen any more."""
    real: Callable[..., object] = getattr(where, name)

    def step(*a: object, **kw: object) -> None:
        """The step, then nothing more."""
        done: object = real(*a, **kw) if after else None
        if isinstance(done, sqlite3.Connection):  # without power nothing is open
            done.close()
        raise PowerCut(name)

    with mock.patch.object(where, name, step):
        yield


def test_a_move_broken_off_anywhere_is_finished() -> None:
    """R13: after each step, and with an entry that an old rk writes before the move is
    begun again. A look at the ledger in between does no harm, and git's files are
    written too, wherever the move stopped."""
    late: str = task("T-9", "written in between")
    for where, name in STEPS:
        for after in (False, True):
            for writes in (False, True):
                case: tuple[object, ...] = (name, after, writes)
                with folder() as root, settled():
                    repo: Path = old_project(root / "repo")
                    with contextlib.suppress(PowerCut), power_cut(where, name, after):
                        migrations.migrate(repo)
                    raw: bytes = story()
                    if (
                        writes
                        and jsonl.weekly.marker_of((repo / LEDGER).read_bytes()) is None
                    ):
                        raw += late.encode() + b"\n"
                        (repo / LEDGER).write_bytes(raw)
                    command(repo, "list")
                    rc, out = command(repo, "migrate")
                    assert rc == 0 and (repo / ".gitattributes").is_file(), (case, out)
                    assert jsonl.weekly.weekly(repo), case
                    assert test_weeks.entries(repo) == test_weeks.fold_old(raw), case
                    assert not (repo / jsonl.weekly.SIDE_REL).exists(), case
                    importing.copies.join_copies(repo)  # as before each command
                    assert not list((repo / "pm").glob("ledger-*")), case


@contextlib.contextmanager
def then(where: object, name: str, do: Callable[[], None]) -> Iterator[None]:
    """What another program does right after the first run of the step `name`."""
    real: Callable[..., object] = getattr(where, name)
    done: list[bool] = []

    def step(*a: object, **kw: object) -> object:
        """The step, then the other program."""
        out: object = real(*a, **kw)
        if not done:
            done.append(True)
            do()
        return out

    with mock.patch.object(where, name, step):
        yield


def arrives(path: Path, line: str, how: str) -> None:
    """Another computer's line comes into the file `path`: a sync service writes behind
    it, or puts a new file there, as git does."""
    data: bytes = line.encode() + b"\n"
    if how == "behind it":
        with path.open("ab") as fh:
            fh.write(data)
        return
    new: Path = path.with_name("arriving.tmp")
    new.write_bytes(path.read_bytes() + data)
    project.place.replace_file(new, path)


def test_a_line_that_comes_before_the_marker() -> None:
    """crit89-r9 1: git or a sync service writes into the old file after rk has compared
    it. The line is taken in and told. Without one nothing is left beside the marker."""
    late: str = task("T-9", "at the last moment")
    for where, name, how in (
        (persistence.begin, "put_folder", "behind it"),
        (persistence.begin, "put_folder", "a new file"),
        (persistence.begin, "_beside", "a new file"),  # DB-409: the last moment
        (persistence.begin, "_beside", "behind it"),
    ):
        if sys.platform == "win32" and (name, how) == ("put_folder", "a new file"):
            continue  # rk still has the old file open: the next test
        with folder() as root:
            repo: Path = old_project(root / "repo")
            with then(
                where, name, lambda: arrives(repo / LEDGER, late, how)
            ):
                rc, out = command(repo, "migrate")
            assert rc == 0 and "T-9" in out, (name, how, out)
            assert "all as they were" not in out, (name, how, out)
            raw: bytes = story() + late.encode() + b"\n"
            assert test_weeks.entries(repo) == test_weeks.fold_old(raw), (name, how)
            assert not list((repo / "pm").glob("ledger-*")), (name, how)
    with folder() as root:
        repo = old_project(root / "repo")
        assert "T-9" not in "".join(migrations.migrate(repo))
        assert not list((repo / "pm").glob("ledger-*"))
        assert not (repo / jsonl.weekly.COPIES_REL).exists()
        (kept,) = (repo / jsonl.weekly.BACKUP_REL).glob("before-weeks-*.jsonl")
        assert kept.read_bytes() == story()


def test_a_new_file_while_windows_has_the_old_one_open() -> None:
    """Windows replaces no open file: while rk compares, git gets the error, not rk,
    whose move goes on. When git tries again after the move, its line is taken in."""
    late: str = task("T-9", "at the last moment")
    told: list[str] = []
    with folder() as root, ledger_lines.open_files_stay():
        repo: Path = old_project(root / "repo")

        def git() -> None:
            """Tries to put its file there."""
            try:
                arrives(repo / LEDGER, late, "a new file")
            except PermissionError as err:
                told.append(str(err))

        with then(persistence.begin, "put_folder", git):
            rc, out = command(repo, "migrate")
        assert len(told) == 1, told
        assert rc == 0 and "all as they were" in out, out
        assert test_weeks.entries(repo) == test_weeks.fold_old(story())
        project.place.replace_file(repo / "pm" / "arriving.tmp", repo / LEDGER)
        rc, out = command(repo, "migrate")
        raw: bytes = story() + late.encode() + b"\n"
        assert rc == 0 and test_weeks.entries(repo) == test_weeks.fold_old(raw), out


def born(repo: Path) -> Path:
    """A project whose ledger was in weekly files from its first entry on."""
    ledger_lines.init(repo)
    for argv in (
        ("add", "task", "one"), ("add", "task", "two", "--link", "T-1"),
        ("add", "decision", "three", "--owner", "user", "--because", "b",
         "--then", "T-1"),
    ):
        rc, out = command(repo, *argv, "--desc", "d", "--note", "n")
        assert rc == 0, out
    return repo


def test_what_the_move_refuses() -> None:
    """A line without a time, a pm/ledger/ or a side folder that holds something else,
    and a ledger that is a link to another place: nothing is changed."""
    for what in ("time", "folder", "side", "link"):
        with folder() as root:
            repo: Path = old_project(root / "repo")
            if what == "time":
                bad: str = task("T-9", "no time").replace("2026-03-06T09:00", "x")
                (repo / LEDGER).write_bytes(story() + bad.encode() + b"\n")
            elif what == "folder":
                put(repo / ledger.constants.DIR_REL / "notes.txt", b"mine")
            elif what == "link":
                (repo / LEDGER).rename(root / "elsewhere.jsonl")
                try:
                    (repo / LEDGER).symlink_to(root / "elsewhere.jsonl")
                except OSError:  # Windows, without the right to make one
                    continue
            else:  # with a number used twice, which a move repairs first
                twice: str = task("T-1", "of another computer")
                (repo / LEDGER).write_bytes(story() + twice.encode() + b"\n")
                name: str = jsonl.weekly.week_name("2020-01-01")
                put(
                    repo / jsonl.weekly.SIDE_REL / ledger.constants.DIR_REL / name,
                    b"{}\n",
                )
            before: Files = all_files(repo)
            rc, out = command(repo, "migrate")
            assert rc == 1, (what, out)
            after: Files = all_files(repo)
            after.pop("pm/STATUS.md", None)  # made from the ledger, at any time
            assert after == before, what
    real: Callable[..., tuple[v0_3_9_to_v0_3_10.move._Move, list[str]]] = (
        v0_3_9_to_v0_3_10.move._read
    )

    def other(*a: object) -> tuple[v0_3_9_to_v0_3_10.move._Move, list[str]]:
        got, said = real(*a)
        got.state["T-1"].title = "read differently"
        return got, said

    def lacks(*a: object) -> tuple[v0_3_9_to_v0_3_10.move._Move, list[str]]:
        got, said = real(*a)
        for name, data in got.files.items():
            rows: list[bytes] = data.splitlines(keepends=True)
            got.files[name] = b"".join(x for x in rows if b"replaced soon" not in x)
        return got, said

    raw: bytes = story() + "".join(
        test_story.ev(f"2026-03-24T09:0{n}", "set", "T-1", note=note) + "\n"
        for n, note in enumerate(("replaced soon", "the last one"))
    ).encode()  # no entry shows that the first of them is missing
    for spoiled in (other, lacks):
        with folder() as root:
            repo = old_project(root / "repo", raw)
            with mock.patch.object(v0_3_9_to_v0_3_10.move, "_read", spoiled):
                refused(lambda: migrations.migrate(repo))
            assert (repo / LEDGER).read_bytes() == raw and not weeks(repo)


def two_numbers(repo: Path, n: int) -> tuple[str, str]:
    """The pair `n` of lines with which two computers gave T-1 another number in the
    same second."""
    uid: str = uid_of(repo, "T-1")
    one, two = (jsonl.line.summed({
        "ts": "2026-03-20T09:00:00+01:00", "who": "rk", "ev": "renumber",
        "id": "T-1", "f": {"to": to}, "kit": "0.3.10", "ids": {"T-1": uid, to: uid},
    }).decode("ascii") for to in (f"T-{900 + n}", f"T-{950 - n}"))
    return one, two


def test_an_entry_by_its_lasting_id() -> None:
    """`rk show` and `rk set` take the 16 digits: of an entry from before the move, of
    one since, of one that has another number now and of one edited by hand."""
    with folder() as root:
        repo: Path = moved(root / "repo")
        ledger_lines.append(repo, new_task(repo, "T-9", "since"))
        uids: dict[str, str] = {i: uid_of(repo, i) for i in ("T-1", "T-2", "T-9")}
        ledger_lines.append(repo, jsonl.line.summed({
            "ts": "2026-03-21T09:00:00+01:00", "who": "rk", "ev": "renumber",
            "id": "T-9", "f": {"to": "T-12"}, "kit": "0.3.10",
            "ids": {"T-9": uids["T-9"], "T-12": uids["T-9"]},
        }).decode("ascii"))
        path: Path = repo / ledger.constants.DIR_REL / next(
            x for x, data in weeks(repo).items() if b"try the slow path" in data
        )
        path.write_bytes(path.read_bytes().replace(b"try the slow path", b"by hand"))
        now: dict[str, str] = {**{i: i for i in uids}, "T-9": "T-12"}
        for was, uid in uids.items():
            rc, out = command(repo, "set", uid, "--note", f"about {was}")
            assert rc == 0 and now[was] in out, out
            rc, out = command(repo, "show", uid, "--json")
            assert rc == 0, out
            (got,) = json.loads(out.splitlines()[0])["entries"]
            assert got["id"] == now[was] and got["note"].endswith(f"about {was}"), got
        assert titles(repo)["by hand"] == "T-2"
        before: Files = weeks(repo)
        rc, out = command(repo, "set", "0" * 16, "--note", "nobody")
        assert rc != 0 and weeks(repo) == before, out
        rc, out = command(repo, "trace", uids["T-1"])
        assert rc == 0 and (rc, out) == command(repo, "trace", "T-1"), out
        stage: str = uid_of(repo, "S-1")
        rc, out = command(repo, "list", "--stage", stage)
        same: tuple[int, str] = command(repo, "list", "--stage", "S-1")
        assert (rc, same[0]) == (0, 0), out
        assert stand.unaged(out) == stand.unaged(same[1]), out
        git(repo, "init", "-q")
        git(repo, "commit", "-qm", "x", "--allow-empty")
        head: str = git(repo, "rev-parse", "HEAD")[:16]
        rc, out = command(repo, "trace", head, "--json")
        assert rc == 0 and '"commit"' in out, out


def beside(repo: Path) -> Files:
    """What is in the side folder of the move."""
    side: Path = repo / jsonl.weekly.SIDE_REL
    return {k: v for k, v in all_files(repo).items() if (repo / k).is_relative_to(side)}


def test_what_a_broken_off_move_left_beside_the_ledger() -> None:
    """Other commands do not touch it and doctor names it. rk migrate finishes the move;
    where the ledger has moved already, it puts all of it, the user's files too, into
    pm/backups/ and says so."""
    with folder() as root:
        repo: Path = moved(root / "repo")
        for name in ("notes.txt", LEDGER, "pm/ledger/mine.jsonl"):
            put(repo / jsonl.weekly.SIDE_REL / name, b"mine\n")
        before: Files = beside(repo)
        rc, out = command(repo, "list")
        assert rc == 0 and beside(repo) == before and len(before) == 3, out
        (said,) = test_weeks.found(repo, reports.doctor.G_SIDE)
        assert "notes.txt" in said, said
        rc, out = command(repo, "migrate")
        (kept,) = (repo / jsonl.weekly.BACKUP_REL).glob("unfinished-*")
        assert rc == 0 and kept.name in out and not beside(repo), out
        assert {x.read_bytes() for x in kept.rglob("*") if x.is_file()} == {b"mine\n"}
        assert (kept / "notes.txt").is_file() and (kept / LEDGER).is_file()
    with folder() as root:
        repo = old_project(root / "repo")
        with (
            contextlib.suppress(PowerCut),
            power_cut(v0_3_9_to_v0_3_10.move, "_compare", True),
        ):
            migrations.migrate(repo)
        before = beside(repo)
        rc, out = command(repo, "list")
        assert rc == 1 and "rk migrate" in out and beside(repo) == before and before
        assert command(repo, "migrate")[0] == 0
        assert not beside(repo) and not test_weeks.found(repo, reports.doctor.G_SIDE)


# ---- a marker and weekly files that do not go together ------------------------------


def test_every_command_stops_at_half_a_ledger() -> None:
    """R12, states a (m: the file is missing), b, c and e: nothing is written, and `rk
    migrate`, which the message names, or the file in it settles it."""
    other: bytes = story().replace(b"2026-", b"2025-")
    for what in "ambce":
        with folder() as root, settled():
            repo: Path = moved(root / "repo")
            files: Files = weeks(repo)
            if what == "a":
                (repo / LEDGER).write_bytes(b"")
            elif what == "m":
                (repo / LEDGER).unlink()
            elif what == "b":
                (repo / ledger.constants.DIR_REL).rename(root / "away")
            elif what == "c":
                late: bytes = task("T-9", "late").encode()
                (repo / LEDGER).write_bytes(story() + late + b"\n")
            else:
                (repo / LEDGER).write_bytes(other)
            before: Files = all_files(repo)
            for argv in (
                ["list"], ["show", "T-1"], ["set", "T-1", "--note", "x"],
                ["add", "task", "x", "--note", "n", "--desc", "d"],
            ):
                rc, out = command(repo, *argv)
                assert rc != 0, (what, argv, out)
                assert what not in "amc" or "rk migrate" in out, (what, argv, out)
                assert all_files(repo) == before, (what, argv)
            assert refused(lambda: persistence.repair.repair_double(repo, "rk")), what
            assert all_files(repo) == before, what
            rc, out = command(repo, "migrate")
            if what in "be":
                assert rc == 1 and all_files(repo) == before, (what, out)
                continue
            assert rc == 0, (what, out)
            raw: bytes = story() + (late + b"\n" if what == "c" else b"")
            assert test_weeks.entries(repo) == test_weeks.fold_old(raw), what
            assert files.keys() <= weeks(repo).keys(), what


def test_an_unmoved_project_at_every_door() -> None:
    """What needs the ledger names rk migrate, the rest works, and no byte changes, also
    of an empty ledger. The viewer: test_ui; git's commit hook: test_commit_hook."""
    for raw in (story(), b""):
        with folder() as root:
            repo: Path = old_project(root / "repo")
            (repo / LEDGER).write_bytes(raw)
            init: list[str] = ["init", str(repo), "--kinds", "paper", "--mode", "light"]
            assert rk._inproc(init, True)[0] == 0  # the kit's files; no ledger line
            assert (repo / LEDGER).read_bytes() == raw
            before: Files = all_files(repo)
            for name in rk.RUN.keys() - {*rk.UNMOVED_TOO, *rk.UNTOLD_BY, "hook"} | {
                "ui"
            }:
                rc, out = command(repo, name)
                (said,) = out.splitlines()  # DB-406: the user decides, a guide says how
                assert rc == 1 and said.startswith(
                    "error: this ledger was written by rk 0.3.9 or older. The user"
                ), (name, rc, out)
                assert "rk guide migrate-weeks" in said and "no way back" in said, said
            for argv in (
                ("--version",), ("--help",), ("caps",), ("guide", "helper"),
                ("migrate", "--help"), ("list", "--help"), ("run", "--help"),
            ):
                rc, out = rk._inproc([*argv], True)
                assert rc == 0 and out, (argv, rc, out)
            assert rk._inproc(["sync", str(repo)], True)[0] == 0
            assert "exists" in rk._inproc(init, True)[1]
            assert all_files(repo) == before
            assert not (repo / "pm/.index").exists()
            rc, out = command(repo, "session-start")
            assert rc == 0 and out.count("rk migrate") == 1 and "user" in out, out
            assert "rk guide migrate-weeks" in out and "no way back" in out, out
            pointers: tuple[str, ...] = ("pointers", "--kind", "file", "--path", "x.py")
            assert command(repo, *pointers) == (0, "")
            assert before.items() <= all_files(repo).items()
            state: subprocess.CompletedProcess[str] = subprocess.run(
                [sys.executable, "-I", str(rk.__file__), "handoff", "snapshot"],
                cwd=repo, capture_output=True, text=True,
            )  # a compact writes its state file here too
            assert state.returncode == 0, state
            assert (repo / state.stdout.strip()).is_file(), state


def test_a_form_number_that_is_not_ours() -> None:
    """DB-402: a marker with a lower number does not send the user round in circles, and
    what is no number stops rk. A copy of a newer rk stays, the others are joined."""
    with folder() as root, settled():
        repo: Path = moved(root / "repo")
        mark: bytes = (repo / LEDGER).read_bytes()
        for form, works in ((b"1", True), (b"true", False), (b'"2"', False)):
            (repo / LEDGER).write_bytes(mark.replace(b'"form": 2', b'"form": ' + form))
            for name in ("list", "migrate"):
                rc, out = command(repo, name)
                assert (rc == 0) == works, (form, name, out)
                assert works or "update research-kit" in out, (form, name, out)
                assert works or "no number" in out and "form 3" not in out, out
        (repo / LEDGER).write_bytes(mark)
        newer: Path = repo / "pm/ledger 2.jsonl"
        put(newer, mark.replace(b'"form": 2', b'"form": 3'))
        theirs: bytes = task("T-9", "theirs").encode() + b"\n"
        put(repo / "pm/ledger 3.jsonl", story() + theirs)
        rc, out = command(repo, "doctor")
        assert "theirs" in titles(repo) and newer.exists(), out
        assert "error:" not in out and "ledger 2.jsonl" in out, out


def test_the_file_is_never_missing() -> None:
    """crit89-r4 2: an old file beside the weekly ones is joined; stopped at any step,
    pm/ledger.jsonl is there. Where two files cannot change names in one step it may be
    away, and the same command comes to the same end."""
    late: bytes = story() + task("T-9", "late").encode() + b"\n"
    steps: tuple[tuple[object, str], ...] = (
        (jsonl.lock, "move_to_disk"),
        (project.place, "swap"),
        (project.place, "replace_file"),
    )
    for can in (True, False) if sys.platform != "win32" else (False,):
        for where, name in steps:
            for after in (False, True):
                case: tuple[object, ...] = (can, name, after)
                with folder() as root, settled(), one_step(can):
                    repo: Path = moved(root / "repo")
                    (repo / LEDGER).write_bytes(late)
                    with contextlib.suppress(PowerCut), power_cut(where, name, after):
                        migrations.migrate(repo)
                    assert (repo / LEDGER).is_file() or not can, case
                    migrations.migrate(repo)
                    command(repo, "list")
                    got: dict[str, Line] = test_weeks.entries(repo)
                    assert got == test_weeks.fold_old(late), case
                    assert not list((repo / "pm").glob("ledger-*")), case


@contextlib.contextmanager
def one_step(can: bool) -> Iterator[None]:
    """Two files can change names in one step, as on macOS and Linux, or they cannot."""
    if can:
        yield
        return
    with mock.patch.object(project.place, "swap", return_value=False):
        yield


def test_a_file_that_comes_while_the_marker_is_put_there() -> None:
    """DB-409: git puts a file there while pm/ledger.jsonl is away, or where the marker
    was missing. Neither that file nor the one before it is written over."""
    first: bytes = story() + task("T-8", "first").encode() + b"\n"
    second: bytes = story() + task("T-9", "second").encode() + b"\n"
    for where, name, was in (
        (project.place, "replace_file", first),
        (persistence.begin, "_beside", b""),
    ):
        with folder() as root, settled(), one_step(False):
            repo: Path = moved(root / "repo")
            (repo / LEDGER).write_bytes(was)
            with then(where, name, lambda: put(repo / LEDGER, second)):
                rc, out = command(repo, "migrate")
            assert rc == 0 and "T-9" in out, (name, out)
            rc, out = command(repo, "list")
            there: set[str] = {"second", "first"} & titles(repo).keys()
            assert there == ({"second", "first"} if was else {"second"}), out


def test_git_has_not_written_into_its_new_file_yet() -> None:
    """crit123 4: git makes pm/ledger.jsonl anew and writes into it a moment later. The
    marker takes its place in between: the file, empty until then, is not thrown away,
    also when git is not done in the time that rk waits."""
    late: bytes = story() + task("T-9", "late").encode() + b"\n"
    for can, done in ((True, True), (False, True), (True, False)):
        with folder() as root, settled(), one_step(can):
            repo: Path = old_project(root / "repo")
            git(repo, "init", "-q", "-b", "main")
            git_dir: Path = repo / ".git"
            os.utime(git_dir, (0, 0))  # git's last work is long ago

            def begins() -> None:
                """git holds its lock and has made the file."""
                (git_dir / "index.lock").touch()
                (repo / LEDGER).unlink()
                (repo / LEDGER).touch()

            def writes(*_: object) -> bool:
                """git goes on while rk waits; whether it was done in time."""
                if (git_dir / "index.lock").exists():
                    (new,) = (repo / "pm").glob("ledger-*.jsonl")
                    if done:
                        new.write_bytes(late)
                    (git_dir / "index.lock").unlink()
                    os.utime(git_dir, (0, 0))
                return done

            waits = (
                mock.patch.object(jsonl.lock.time, "sleep", writes) if done
                else mock.patch.object(jsonl.lock, "let_git_finish", writes)
            )
            with waits, then(persistence.begin, "_beside", begins):
                rc, out = command(repo, "migrate")
            assert rc == 0 and ("T-9" in out) == done, (can, done, out)
            if not done:
                (new,) = (repo / "pm").glob("ledger-*.jsonl")
                put(new, late)
                assert "T-9" in command(repo, "list")[1], (can, done)
            got: dict[str, Line] = test_weeks.entries(repo)
            assert got == test_weeks.fold_old(late), (can, done)
            assert not list((repo / "pm").glob("ledger-*")), (can, done)


def test_only_the_marker_and_a_backup() -> None:
    """crit84 10: the message names the backup and its day; --from brings that back and
    says which numbers will be given again."""
    gone: str = core.change.entry_key(json.loads(task("T-9", "cut out by hand")))
    link: str = test_story.ev("2026-03-17T09:00", "set", "T-1", links=["T-9"])
    raw: bytes = story() + json.dumps(
        {**json.loads(link), "on": {"T-9": gone}}
    ).encode() + b"\n"
    with folder() as root:
        repo: Path = moved(root / "repo", raw)
        (repo / ledger.constants.DIR_REL).rename(root / "away")
        (kept,) = (repo / jsonl.weekly.BACKUP_REL).glob("before-weeks-*.jsonl")
        said: str = refused(lambda: persistence.reading.load(repo))
        assert kept.name in said and jsonl.weekly.day_of(kept) in said, said
        text: str = "\n".join(v0_3_9_to_v0_3_10.late.from_file(repo, kept))
        assert "T-5" in text and jsonl.weekly.day_of(kept) in text, text
        assert test_weeks.entries(repo) == test_weeks.fold_old(raw)
        was: Files = weeks(repo)
        (root / "other.jsonl").write_bytes(task("T-1", "not ours").encode() + b"\n")
        rc, out = command(repo, "migrate", "--from", str(root / "other.jsonl"))
        assert rc == 1 and weeks(repo) == was, out
    with folder() as root:  # another backup of the same size is not this one
        repo = old_project(root / "repo")
        backups: Path = repo / jsonl.weekly.BACKUP_REL
        other: bytes = story().replace(b"too slow", b"too fast")
        put(backups / "before-weeks-2020-01-01.jsonl", other)
        migrations.migrate(repo)
        assert {story(), other} <= {x.read_bytes() for x in backups.iterdir()}


WHY: tuple[str, ...] = ("--desc", "d.", "--then", "nothing:d", "--because", "d")
OPENED: tuple[str, ...] = ("--open", "--why", "w", "--why-by", "user", "--from", "D-1")
STAGE: tuple[str, ...] = ("add", "stage", "paper-x", "--desc", "d.")
CLOSED: tuple[tuple[str, ...], ...] = (
    (*STAGE, *OPENED),
    ("add", "decision", "fine", "--owner", "user", "--link", "S-1", *WHY),
    ("stage-close", "S-1", "--sign-off", "D-2", "--unchecked", "u"),
)
# what runs before, then the command that breaks off
BREAKS: tuple[tuple[tuple[tuple[str, ...], ...], tuple[str, ...]], ...] = (
    ((), ("migrate",)),
    (CLOSED[:2], CLOSED[2]),
    (CLOSED, ("stage-rename", "S-1", "paper-y", "--note", "n")),
    ((
        (*STAGE, *OPENED),
        ("add", "task", "one", "--desc", "d.", "--note",
         "DELIVERABLE: a NOT IN SCOPE: b CHECK: c"),
    ), ("task-brief", "T-1", "--to", "jr1")),
    ((), STAGE),
    ((), (*STAGE, *OPENED)),
    ((), ("inbox", "take", "I-1", "--desc", "d.", "--who", "lead")),
    ((), ("pin", "D-1")),
)


def left_by(repo: Path) -> tuple[object, ...]:
    """What a command leaves: the entries, the folders and records of the stages, and
    the items that wait in the inbox."""
    stages: Path = repo / "pm/stages"
    return (
        [
            (e.id, e.title, e.status, e.links)
            for e in persistence.reading.load(repo).values()
        ],
        jsonl.weekly.weekly(repo) is not None,
        sorted(str(p.relative_to(stages)) for p in stages.rglob("*") if p.is_dir()),
        [
            p.read_text(encoding="utf-8").split("\n")[:2]
            for p in stages.rglob(ledger.constants.STAGE_RECORD)
        ],
        "I-1" in command(repo, "inbox")[1],
    )


def test_a_command_that_broke_off_says_whether_to_run_it_again() -> None:
    """It fails right after its first write. Where rk says to run it again, that does
    the rest; where it says not to, nothing is missing."""
    real: Callable[..., object] = persistence.writing.append

    def breaks(*args: object, **more: object) -> object:
        """Writes, then ends the command."""
        state: object = real(*args, **more)
        if persistence.repair.WROTE.get():
            raise sqlite3.DatabaseError("malformed")
        return state

    def ready(repo: Path, before: tuple[tuple[str, ...], ...], old: bool) -> Path:
        """A project in which the commands `before` were run; in one file if `old`."""
        if old:
            old_project(repo)
            git(repo, "init", "-q", "-b", "main")
            git(repo, "add", "-f", "pm/ledger.jsonl")
            git(repo, "commit", "-qm", "one thing\n\nTask: T-1")
            return repo
        ledger_lines.init(repo)
        (repo / "pm/inbox.jsonl").write_text(json.dumps({
            "ts": "2026-12-20T10:00:00+00:00", "who": "user", "ev": "add", "id": "I-1",
            "f": {"type": "debt", "title": "t", "text": "do it", "links": []},
        }) + "\n")
        first: tuple[str, ...] = ("add", "decision", "go", "--owner", "user", *WHY)
        for argv in (first, *before):
            rc, out = command(repo, *argv)
            assert rc == 0, (argv, out)
        return repo

    again: set[str] = set()
    for before, argv in BREAKS:
        with folder() as root:
            old: bool = argv == ("migrate",)
            sound: Path = ready(root / "sound", before, old)
            rc, out = command(sound, *argv)
            assert rc == 0, (argv, out)
            repo: Path = ready(root / "repo", before, old)
            with mock.patch.object(persistence.writing, "append", breaks):
                rc, out = command(repo, *argv)
            assert "change is in the ledger" in out, (argv, out)
            assert ("Run the command again" in out) == (rc == 1), (argv, rc, out)
            if rc:
                again.add(argv[0])
                rc, out = command(repo, *argv)
                assert rc == 0, (argv, out)
                if argv[0] == "task-brief":  # its last line is the brief
                    lines: list[str] = out.splitlines()
                    assert any(Path(x).is_file() for x in lines[-2:]), out
            assert left_by(repo) == left_by(sound), argv
    assert again == set(persistence.writing.UNFINISHED)


# ---- second copies ------------------------------------------------------------------


COPIES: tuple[str, ...] = (  # as the services name the second copy of "{0}.jsonl"
    "{0} (Ana's conflicted copy 2026-12-25).jsonl",
    "{0} (conflicted copy 2026-12-25 153000).jsonl",
    "{0}.sync-conflict-20261225-153000-ABCDEFG.jsonl", "{0} 2.jsonl",
    "{0}-LAPTOP.jsonl", "{0} (1).jsonl",
)


def test_a_copy_of_a_week_is_joined() -> None:
    """R11: under each name; the lines go to their week and the copy goes aside. The
    service may bring the copy back, or put an older file in its place."""
    for style in COPIES:
        with folder() as root, settled():
            repo: Path = moved(root / "repo")
            week: str = max(weeks(repo))
            path: Path = repo / ledger.constants.DIR_REL / week
            copy: Path = path.with_name(style.format(path.stem))
            older: bytes = path.read_bytes()
            mine: bytes = new_task(repo, "T-8", "mine").encode() + b"\n"
            theirs: bytes = new_task(repo, "T-9", "theirs").encode() + b"\n"
            path.write_bytes(older + mine)
            put(copy, older + theirs)
            hook: Files = all_files(repo)
            assert not importing.copies.join_copies(repo, by_hook=True), style
            assert all_files(repo) == hook, style
            held: list[bool] = []
            render: Callable[..., str] = persistence.status_file.render_status

            def rendered(*what: object) -> str:
                """Notes whether another rk could write pm/STATUS.md meanwhile."""
                with (repo / LEDGER).open("rb") as other:
                    held.append(not jsonl.lock._system_lock(other))
                return render(*what)

            with mock.patch.object(persistence.status_file, "render_status", rendered):
                (said,) = importing.copies.join_copies(repo)
            assert held and all(held), (style, held)
            assert "T-9" in said and not copy.exists(), (style, said)
            assert jsonl.weekly.COPIES_REL in said, said
            assert "theirs" in (repo / "pm/STATUS.md").read_text("utf-8"), style
            assert {"mine", "theirs"} <= set(titles(repo)), style
            (aside,) = (repo / jsonl.weekly.COPIES_REL).iterdir()
            assert aside.read_bytes() == older + theirs, style
            after: Files = weeks(repo)
            put(copy, older + theirs)  # it comes back
            assert not importing.copies.join_copies(repo) and weeks(repo) == after, (
                style
            )
            path.unlink()  # both at once: an older file, and the copy
            put(path, older + mine)
            put(copy, older + theirs)
            importing.copies.join_copies(repo)
            assert {"mine", "theirs"} <= set(titles(repo)), style
    real: Callable[[BinaryIO, bytes], None] = jsonl.lock.write_whole
    calls: list[int] = []

    def full(fh: BinaryIO, data: bytes) -> None:
        """The disk is full at the second week."""
        calls.append(1)
        if len(calls) == 2:
            raise OSError(28, "No space left on device")
        real(fh, data)

    def replaced(fh: BinaryIO, data: bytes) -> None:
        """A sync service puts the older file in the place of the one just written."""
        fh.seek(0)
        was: bytes = fh.read()
        real(fh, data)
        side: Path = Path(fh.name).with_name("side")
        side.write_bytes(was)
        os.replace(side, fh.name)

    two: bytes = "".join(
        task(eid, title, ts) + "\n" for eid, title, ts in (
            ("T-8", "one week", "2026-03-06T09:00"),
            ("T-9", "another", "2026-04-07T09:00"),
        )
    ).encode()
    for breaks in (full, replaced)[:1 if os.name == "nt" else 2]:
        with folder() as root, settled():
            repo = moved(root / "repo")
            before: Files = {k: v for k, v in weeks(repo).items() if v}
            copy = repo / "pm" / "ledger 2.jsonl"
            put(copy, story() + two)
            with mock.patch.object(jsonl.lock, "write_whole", breaks):
                assert importing.copies.join_copies(repo) == [], breaks
            assert copy.exists(), breaks
            assert {k: v for k, v in weeks(repo).items() if v} == before, breaks
            (said,) = importing.copies.join_copies(repo)
            assert "2 lines joined" in said and not copy.exists(), said
            assert {"one week", "another"} <= set(titles(repo)), breaks
    look: Callable[[Path, list[str]], Iterator[bytes]] = jsonl.weekly.lines_here

    def second_replaced(fh: BinaryIO, data: bytes) -> None:
        """Only the second week's file is replaced after the write."""
        calls.append(1)
        (replaced if len(calls) == 2 else real)(fh, data)

    def written(fh: BinaryIO, data: bytes) -> None:
        """Counts the weeks that are written."""
        calls.append(1)
        real(fh, data)

    def unread(repo: Path, names: list[str]) -> Iterator[bytes]:
        """The weeks cannot be read again once both are written."""
        if len(calls) == 2:
            raise OSError(5, "Input/output error")
        return look(repo, names)

    # what came in is named at once, and what did not come: no line without a word
    for write, reads, came, left in (
        (second_replaced, look, "1 line joined (T-8)", "1 not (T-9)"),
        (written, unread, "2 lines written (T-8, T-9)", "Input/output error"),
    )[os.name == "nt":]:
        with folder() as root, settled():
            repo = moved(root / "repo")
            copy = repo / "pm" / "ledger 2.jsonl"
            put(copy, story() + two)
            put(root / "old.jsonl", story() + two)
            was: Files = weeks(repo)
            with mock.patch.object(jsonl.lock, "write_whole", write), \
                    mock.patch.object(jsonl.weekly, "lines_here", reads):
                calls.clear()
                (said,) = importing.copies.join_copies(repo)
                assert came in said and left in said and copy.exists(), said
                for name in weeks(repo):  # the same by hand, from the start
                    path = repo / ledger.constants.DIR_REL / name
                    path.write_bytes(was.get(name, b""))
                calls.clear()
                said = refused(lambda: v0_3_9_to_v0_3_10.late.from_file(
                    repo, root / "old.jsonl"))
                assert came in said and left in said, said
            rest: list[str] = importing.copies.join_copies(repo)
            assert [x for x in rest if "T-9" in x] == rest and not copy.exists(), rest
            assert {"one week", "another"} <= set(titles(repo)), came
    take: Callable[..., importing.lines.Taken] = importing.lines.take_in
    last_one: bytes = task("T-7", "it came last").encode() + b"\n"

    def grows(*given: object) -> importing.lines.Taken:
        """The service writes on in the copy while rk joins it."""
        taken: importing.lines.Taken = take(*given)
        copy.write_bytes(story() + two + last_one)
        return taken

    def vanishes(*given: object) -> importing.lines.Taken:
        """The service takes the copy away while rk joins it."""
        taken: importing.lines.Taken = take(*given)
        copy.unlink()
        return taken

    for does in (grows, vanishes):
        for data, came in ((story() + two, 1), (story(), 0)):  # 0: nothing new in it
            with folder() as root, settled():
                repo = moved(root / "repo")
                copy = repo / "pm" / "ledger 2.jsonl"
                put(copy, data)
                with mock.patch.object(importing.lines, "take_in", does):
                    rest = importing.copies.join_copies(repo)
                assert len(rest) == came, (does, rest)
                assert all("2 lines joined (T-8, T-9)" in x for x in rest), rest
                assert copy.exists() == (does is grows), does
                if copy.exists():
                    (said,) = importing.copies.join_copies(repo)
                    assert "T-7" in said and not copy.exists(), said
    with folder() as root:  # another command was faster and has moved the copy away
        repo = moved(root / "repo")
        gone: Path = repo / "pm" / "ledger-20260306T090000Z.jsonl"
        assert importing.copies.join_weekly(repo, gone) == ("", "")
    with folder() as root:  # a week's copy, too young to be joined, has the line too
        repo = moved(root / "repo")
        late_one: Line = json.loads(two.splitlines()[0])
        name = jsonl.weekly.week_name(str(late_one["ts"]))
        path = repo / ledger.constants.DIR_REL / name
        ids: dict[str, str] = {"T-8": core.change.old_id(late_one)}
        (path.with_name(f"{path.stem} 2.jsonl")).write_bytes(
            weeks(repo)[name] + json.dumps({**late_one, "ids": ids}).encode() + b"\n"
        )
        (root / "old.jsonl").write_bytes(story() + two)
        with mock.patch.object(importing.copies, "SETTLE_S", 3600.0):
            rc, out = command(repo, "migrate", "--from", str(root / "old.jsonl"))
        assert rc == 0 and "2 lines joined" in out, out
    with folder() as root, settled():  # a change here whose entry is lost is no hurdle
        lost: str = task("T-9", "lost")
        note: str = test_story.ev("2026-03-24T09:00", "set", "T-9", note="n")
        repo = moved(root / "repo", story() + f"{lost}\n{note}\n".encode())
        for name, raw in weeks(repo).items():
            (repo / ledger.constants.DIR_REL / name).write_bytes(b"".join(
                x for x in raw.splitlines(True) if b'"lost"' not in x
            ))
        put(repo / "pm" / "ledger 2.jsonl", story() + two.splitlines(True)[0])
        assert importing.copies.join_copies(repo) and "one week" in titles(repo)
    read: Callable[[Path], bytes] = Path.read_bytes

    def still_coming(self: Path) -> bytes:
        """The service writes the last line of the copy while rk reads it."""
        data: bytes = read(self)
        if self == copy and b"the last line" not in data:
            last: str = new_task(repo, "T-9", "the last line")
            copy.write_bytes(data + last.encode() + b"\n")
        return data

    with folder() as root, settled():
        repo = moved(root / "repo")
        week = jsonl.weekly.week_name("2026-03-20")
        copy = repo / ledger.constants.DIR_REL / week.replace(".jsonl", " 2.jsonl")
        head: bytes = jsonl.weekly.head(str(jsonl.weekly.weekly(repo)), week)
        put(copy, jsonl.weekly.head("0" * 16, week)
            + new_task(repo, "T-8", "another project's").encode() + b"\n")
        put(copy.with_name("empty 2.jsonl"), b"")
        importing.copies.join_copies(repo)
        assert copy.exists() and "another project's" not in titles(repo)
        with mock.patch.object(
            importing.copies, "join_weekly", return_value=("", "")
        ) as looks:
            importing.copies.join_copies(repo)  # nothing has changed
        assert not looks.called, looks.call_args_list
        both: bytes = b""  # of two computers, or of one session, in one second
        for eid, ours, theirs_f, sid in (
            ("T-5", {"note": "one"}, {"note": "two"}, test_story.SID2),
            ("T-3", {"owner": "one"}, {"note": "two"}, test_story.SID),
        ):
            ledger_lines.append(repo, since(repo, eid, ours))
            both += since(repo, eid, theirs_f, sid=sid).encode() + b"\n"
        put(copy, head + both)
        importing.copies.join_copies(repo)
        assert not copy.exists()
        kept: bytes = b"".join(weeks(repo).values())
        assert set(both.splitlines()) <= set(kept.splitlines())
        put(copy, head + new_task(repo, "T-8", "the first line").encode() + b"\n")
        with mock.patch.object(Path, "read_bytes", still_coming):
            importing.copies.join_copies(repo)
        importing.copies.join_copies(repo)
        assert {"the first line", "the last line"} <= set(titles(repo))
        assert head + both in {  # beside the one of that name that came later
            x.read_bytes() for x in (repo / jsonl.weekly.COPIES_REL).iterdir()
        }

    def no_right(self: Path) -> bytes:
        """The copy may not be read, or its bytes are not on this disk."""
        if self == copy:
            raise PermissionError(13, "Permission denied")
        return read(self)

    with folder() as root:  # rk doctor names it, and the copies behind it
        repo = moved(root / "repo")
        copy = repo / "pm" / "ledger 2.jsonl"
        for n in (2, 3):
            put(copy.with_name(f"ledger {n}.jsonl"), story())
        with mock.patch.object(Path, "read_bytes", no_right):
            named: list[str] = test_weeks.found(repo, reports.doctor.G_COPY)
        assert len(named) == 2 and "Permission denied" in named[0], named
    with folder() as root, settled():  # a hook joins: told later
        repo = moved(root / "repo")
        late: bytes = story() + task("T-9", "theirs").encode() + b"\n"
        put(repo / "pm" / "ledger 2.jsonl", late)
        with mock.patch.dict(os.environ, {"RK_HOOK_CALL": "1"}):
            command(repo, "list")
        assert "ledger 2.jsonl" in command(repo, "list")[1]


def test_one_line_that_does_not_fit() -> None:
    """crit89-r4 5: it is named by its place in its own file, the others do not wait for
    it, and the file stays until it fits; told once."""
    bad: list[str] = [
        test_story.ev("2026-03-24T09:00", "set", "T-99", note="nobody's"),
        test_story.ev("2026-03-24T10:00", "set", "T-1", status="odd"),
    ]
    good: str = task("T-7", "good, in the same file")
    data: bytes = "\n".join([test_story.ledger_lines()[0], *bad, good, ""]).encode()
    added: bytes = task("T-99", "it comes later").encode() + b"\n"
    with folder() as root, settled():
        repo: Path = moved(root / "repo")
        (root / "part.jsonl").write_bytes(data)
        said: str = "\n".join(
            v0_3_9_to_v0_3_10.late.from_file(repo, root / "part.jsonl")
        )
        assert "part.jsonl" in said and "line 2:" in said and "line 3:" in said, said
        assert "good, in the same file" in titles(repo)
    with folder() as root, settled():
        repo = moved(root / "repo")
        copy: Path = repo / "pm" / "ledger 2.jsonl"
        copy.write_bytes(data)  # still being written
        with mock.patch.object(importing.copies, "SETTLE_S", 3600.0):
            assert importing.copies.join_copies(repo) == []
        assert "good, in the same file" not in titles(repo)
        put(copy, data)
        assert len(importing.copies.join_copies(repo)) == 1 and copy.exists()
        kept: list[str] = test_weeks.found(repo, reports.doctor.G_COPY)
        assert any("ledger 2.jsonl" in x and "wait" in x for x in kept), kept
        assert "good, in the same file" in titles(repo)
        waits: list[str] = [
            x for x in importing.notices.untold(repo) if "ledger 2.jsonl" in x
        ]
        assert any("line 2:" in x and "line 3:" in x for x in waits), waits
        importing.notices.told(repo, importing.notices.untold(repo).values())
        assert importing.copies.join_copies(
            repo
        ) == [] and not importing.notices.untold(repo)
        put(repo / "pm" / "ledger 3.jsonl", story() + added)
        importing.copies.join_copies(repo)
        importing.copies.join_copies(repo)
        assert test_weeks.entries(repo)["T-99"]["note"] == "nobody's"
    with folder() as root, settled():  # edited lines are not taken in again
        repo = moved(root / "repo")
        links: Line = {"links": ["T-2"]}
        ours: str = since(repo, "T-1", {"note": "n"}, more=links)
        ledger_lines.append(repo, ours)
        was: Files = weeks(repo)
        put(repo / "pm" / "ledger 2.jsonl", story().replace(b"too slow", b"too fast"))
        week: str = jsonl.weekly.week_name("2026-03-20")
        path = repo / ledger.constants.DIR_REL / week
        head: bytes = jsonl.weekly.head(str(jsonl.weekly.weekly(repo)), week)
        edited: Line = {**json.loads(ours), "f": {}}  # its sum does not fit any more
        link: bytes = json.dumps(edited).encode() + b"\n"
        put(path.with_name(f"{path.stem} 2.jsonl"), head + link)
        importing.copies.join_copies(repo)
        assert weeks(repo) == was
    with folder() as root:  # a change that knows only the text from before an edit
        repo = moved(root / "repo")
        ledger_lines.append(repo, new_task(repo, "T-9", "ours"))
        add: str = task("T-9", "theirs", "2026-03-07T09:00")
        key: dict[str, str] = {"T-9": core.change.entry_key(json.loads(add))}
        change: str = test_story.ev("2026-03-17T09:00", "set", "T-9", note="late")
        (root / "old.jsonl").write_bytes(
            story() + add.replace('"theirs"', '"by hand"').encode() + b"\n"
            + json.dumps({**json.loads(change), "on": key}).encode() + b"\n"
        )
        rc, out = command(repo, "migrate", "--from", str(root / "old.jsonl"))
        assert rc == 0, out
        assert test_weeks.entries(repo)[titles(repo)["by hand"]]["note"] == "late"


def test_a_change_of_an_entry_that_is_not_there() -> None:
    """crit89-r6 2: the add of their T-9 is damaged in their file, and we have a T-9 of
    our own: what names theirs (`on`) waits for it, and what names that waits too."""
    add: str = task("T-9", "theirs")
    on: Line = {"T-9": core.change.entry_key(json.loads(add))}
    more: list[str] = [json.dumps({**json.loads(x), "on": on}) for x in (
        test_story.ev("2026-03-07T09:00", "set", "T-9", note="about theirs"),
        test_story.ev("2026-03-07T10:00", "set", "T-1", links=["T-9"]),
        task("T-10", "rests on theirs"),
    )]
    more.append(json.dumps({
        **json.loads(test_story.ev("2026-03-08T09:00", "set", "T-10", note="ten")),
        "on": {"T-10": core.change.entry_key(json.loads(more[-1]))},
    }))
    first: str = test_story.ledger_lines()[0]
    with folder() as root, settled():
        repo: Path = moved(root / "repo")
        ledger_lines.append(repo, new_task(repo, "T-9", "mine"))
        was: dict[str, Line] = test_weeks.entries(repo)
        for part in ([add[:60], *more], more):
            put(repo / "pm" / "ledger 2.jsonl", "\n".join([first, *part, ""]).encode())
            importing.copies.join_copies(repo)
            assert test_weeks.entries(repo) == was, part[0]
        put(repo / "pm" / "ledger 3.jsonl", "\n".join([first, add, *more, ""]).encode())
        importing.copies.join_copies(repo)
        command(repo, "list")
        got: dict[str, Line] = test_weeks.entries(repo)
        found: dict[str, str] = titles(repo)
        assert got[found["theirs"]]["note"] == "about theirs", got
        assert got[found["mine"]]["note"] == was["T-9"]["note"], got
        assert got["T-1"]["links"] == [found["theirs"]], got
        assert got[found["rests on theirs"]]["note"] == "ten", got
    ours: str = task("T-9", "ours", "2026-03-10T09:00")
    with folder() as root, settled():  # their add is gone, and ours has its number
        repo = moved(root / "repo", story() + f"{ours}\n".encode())
        put(repo / "pm" / "ledger 2.jsonl", story() + f"{ours}\n{more[0]}\n".encode())
        importing.copies.join_copies(repo)
        assert test_weeks.entries(repo)["T-9"]["note"] != "about theirs"
        assert (repo / "pm" / "ledger 2.jsonl").exists()


def test_a_lock_that_this_thread_has() -> None:
    """A second attempt ends without a wait, and the lock is free afterwards; a repair
    goes on under it and leaves it locked."""
    waits: AssertionError = AssertionError("rk waits for itself")
    with folder() as root:
        repo: Path = moved(root / "repo")
        with jsonl.lock.open_ledger(repo) as fh:
            with mock.patch.object(time, "sleep", side_effect=waits):
                refused(lambda: jsonl.lock.open_ledger(repo))
                assert persistence.repair.repair_double(repo, "rk") == []
                refused(lambda: jsonl.lock.open_ledger(repo))
            jsonl.lock.unlock(fh)
        persistence.writing.append(repo, lambda state: [])


# ---- git ----------------------------------------------------------------------------


def test_a_pull_that_joins_both_forms() -> None:
    """State d: a computer with an old rk logged on and then pulled the move. The next
    command takes its lines over, and a hook before it changes nothing."""
    with folder() as root, settled():
        a: Path = old_project(root / "a")
        (a / ".gitattributes").write_text(
            "pm/ledger.jsonl merge=union\n"
            "pm/ledger/**/*.jsonl merge=union text eol=lf\n"
        )
        git(a, "init", "-q", "-b", "main")
        git(a, "add", ".gitattributes", "pm/ledger.jsonl")
        git(a, "commit", "-qm", "old form")
        git(root, "clone", "-q", str(a), str(root / "b"))
        b: Path = root / "b"
        migrations.migrate(a)
        git(a, "add", "pm/ledger", "pm/ledger.jsonl")
        git(a, "commit", "-qm", "moved")
        late: str = task("T-9", "late")
        ledger_lines.append(b, late)
        git(b, "commit", "-qam", "late")
        git(b, "pull", "-q", "--no-rebase", "--no-edit", "origin", "main")
        assert late.encode() in (b / LEDGER).read_bytes()
        before: Files = all_files(b)
        with mock.patch.dict(os.environ, {"RK_HOOK_CALL": "1"}):
            command(b, "list")
        assert all_files(b) == before
        rc, out = command(b, "list")
        assert rc == 0 and "late" in out, out
        assert (b / LEDGER).read_bytes() == (a / LEDGER).read_bytes()
        raw: bytes = story() + late.encode() + b"\n"
        assert test_weeks.entries(b) == test_weeks.fold_old(raw)
        ledger_lines.append(b, *two_numbers(b, 1))
        more: bytes = task("T-8", "later").encode() + b"\n"
        (b / LEDGER).write_bytes((b / LEDGER).read_bytes() + more)
        rc, out = command(b, "list")
        assert rc == 0 and "later" in titles(b), out


def test_the_command_in_a_project_in_git() -> None:
    """crit84 3 and 11: git joins weekly files and leaves the backup out, the last lines
    name what to do next, and old commits are listed; a local pm/ changes no file."""
    for local in (False, True):
        with folder() as root:
            repo: Path = old_project(root / "repo")
            config: Line = {"pm": "local"} if local else {}
            (repo / "pm/config.json").write_text(json.dumps(config))
            git(repo, "init", "-q", "-b", "main")
            git(repo, "add", "-f", "pm/ledger.jsonl")
            git(repo, "commit", "-qm", "one thing\n\nTask: T-1")
            with (
                contextlib.suppress(PowerCut),
                power_cut(v0_3_9_to_v0_3_10.move, "_compare", True),
            ):
                migrations.migrate(repo)
            left: Path = repo / "pm/.index/index.sqlite"
            put(left, b"old index")
            ledger.git.commit_hook.install_hook(repo)
            hook_copy: Path = repo / ".git" / ledger.git.commit_hook.COPY
            hook_copy.write_text(f"#!/bin/sh\n{ledger.git.commit_hook.MARK}\nexit 0\n")
            rc, out = command(repo, "migrate")
            assert rc == 0, out
            assert "now: follow rk guide sync" in out and str(left) in out and left.exists(), out
            lines: list[str] = out.splitlines()
            # DB-397: before anything moves
            assert "Every computer" in lines[0] and "same state" in lines[0], out
            assert "Every computer" not in command(repo, "migrate")[1]
            add: list[str] = [x for x in lines if x.startswith("then commit: ")]
            changed: list[str] = [x for x in lines if x.startswith("changed: ")]
            if local:
                assert not add and not changed, out
            else:  # exp78 r6, 5
                guide: Path = Path(rk.__file__).parents[1] / "guides/migrate-weeks.md"
                named: str = add[0].removeprefix("then commit: ")
                assert f"   {named}\n" in guide.read_text(encoding="utf-8"), named
                assert ".gitattributes and .gitignore" in changed[0], out
                git(repo, "check-ignore", "-q", f"{jsonl.weekly.SIDE_REL}/{LEDGER}")
                # DB-407: what a later step leaves beside the marker when it is cut off
                put(project.place.free(repo / "pm", "ledger-", ".jsonl"), b"x")
                git(repo, *shlex.split(named.removeprefix("git ")))
                in_git: str = git(repo, "diff", "--cached", "--name-only")
                assert "pm/ledger/" in in_git and "pm/ledger-" not in in_git, in_git
            assert (repo / ".gitattributes").exists() != local
            if not local:
                assert "not in git" in hook_copy.read_text("utf-8")  # it says so now
                week: str = f"{ledger.constants.DIR_REL}/{min(weeks(repo))}"
                assert "union" in git(repo, "check-attr", "merge", "--", week)
                (kept,) = (repo / jsonl.weekly.BACKUP_REL).glob("before-weeks-*")
                git(repo, "check-ignore", "-q", str(kept))
            # one entry for the old commits, though the move was begun twice
            assert (
                len(persistence.reading.load(repo))
                == len(test_weeks.fold_old(story())) + 1
            ), out
    for cut in (False, True):  # the list, also after a move that broke off before it
        with folder() as root:
            repo = old_project(root / "repo")
            git(repo, "init", "-q", "-b", "main")
            git(repo, "add", "-f", LEDGER)
            git(repo, "commit", "-qm", "one\n\nTask: T-1")
            if cut:
                with power_cut(v0_3_9_to_v0_3_10.move, "list_old_commits", False):
                    assert command(repo, "migrate")[0] == 1
                assert jsonl.weekly.weekly(repo)
            out = command(repo, "migrate")[1]
            assert "old commits: 1 " in out and "0 of them doubtful" in out, out
            was: Files = weeks(repo)
            rc, out = command(repo, "migrate")
            assert rc == 0 and "old commits" not in out and weeks(repo) == was, out


def test_the_printed_git_add_where_pm_is_ignored() -> None:
    """crit120, 4: with pm/ in .gitignore the line leaves the ledger out, so git takes
    the rest."""
    with folder() as root:
        repo: Path = old_project(root / "repo")
        git(repo, "init", "-q", "-b", "main")
        (repo / ".gitignore").write_text("pm/\n")
        out: str = command(repo, "migrate")[1]
        (line,) = (x for x in out.splitlines() if x.startswith("then commit: git "))
        git(repo, *shlex.split(line.removeprefix("then commit: git ")))
        assert ".gitattributes" in git(repo, "diff", "--cached", "--name-only"), out


def test_an_old_commit_never_gets_a_younger_entry() -> None:
    """DB-406: a commit names T-3 before there is one. A task made after the move takes
    that number, and the next rk migrate does not list the commit with it; one that
    names an entry of its time is listed."""
    raw: str = "".join(task(f"T-{n}", f"task {n}") + "\n" for n in (1, 2))
    for cut in (False, True):  # broken off before the list: an old entry is listed late
        with folder() as root:
            repo: Path = old_project(root / "repo", raw.encode())
            git(repo, "init", "-q", "-b", "main")
            git(repo, "add", "-f", LEDGER)
            at: str = "2026-03-10T09:00:00+01:00"
            both: dict[str, str] = {"GIT_AUTHOR_DATE": at, "GIT_COMMITTER_DATE": at}
            for subject in ("T-3 of the paper plan", *(["T-2: done"] if cut else [])):
                with mock.patch.dict(os.environ, both):
                    git(repo, "commit", "-q", "--allow-empty", "-m", subject)
            if cut:
                with power_cut(v0_3_9_to_v0_3_10.move, "list_old_commits", False):
                    assert command(repo, "migrate")[0] == 1
            else:
                assert "old commits: 0 listed" in command(repo, "migrate")[1]
            rc, out = command(repo, "add", "task", "after", "--desc", "d", "--note", "n")
            assert rc == 0 and titles(repo)["after"] == "T-3", out
            out = command(repo, "migrate")[1]
            assert f"old commits: {int(cut)} listed" in out, out
            assert "; 1 name no entry" in out, out
            out = command(repo, "trail", "--older")[1]  # DB-407: nor does the trail
            assert f"{int(cut)} with a task" in out, out
            items: list[str] = [
                x for e in persistence.reading.load(repo).values()
                for x in str(e.extra.get("old_commits", "")).split(", ") if x
            ]
            assert len(items) == cut and all(":T-2:" in x for x in items), items


# ---- rk doctor: HEAD has the other form, or the move before this one -----------------


def lost(repo: Path) -> list[str]:
    """What rk doctor calls lost against HEAD."""
    return test_weeks.found(repo, reports.doctor.G_HEAD)


def in_git(repo: Path) -> Path:
    """`repo` with everything in a first commit."""
    git(repo, "init", "-q", "-b", "main")
    (repo / ".gitignore").write_text("pm/.index/\npm/backups/\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "all")
    return repo


# ---- runner -------------------------------------------------------------------------


def main() -> int:
    """Runs every test, or those named on the command line."""
    tests: dict[str, Callable[[], None]] = {
        k: v for k, v in globals().items() if k.startswith("test_") and callable(v)
    }
    failed: list[str] = []
    for name in sys.argv[1:] or list(tests):
        try:
            tests[name]()
            print(f"PASS {name}")
        except Exception:
            failed.append(name)
            print(f"FAIL {name}\n{traceback.format_exc()}")
    print(f"{len(failed)} failed" if failed else "all passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

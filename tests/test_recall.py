#!/usr/bin/env python3
"""Tests for the lookup (ledger/search, entry_ops/pins.py): pin / unpin, the lookup
commands' line shapes, the session brief and focus, and the functions the hooks
call (design-v03 v2 with the lead's calls page, lane CORE-B). Every ledger here
is synthetic.
Run: python3 -I test_recall.py (prints PASS/FAIL per test)."""

from __future__ import annotations

import argparse
import builtins
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import sqlite3
import struct
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import test_stand_in as stand  # noqa: E402

RK_PY: Path = stand.SCRIPTS / "rk.py"
# loaded by path, rk.py makes the package known
_spec: ModuleSpec | None = importlib.util.spec_from_file_location("rk", RK_PY)
assert _spec is not None and _spec.loader is not None
rk: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rk)
ledger: ModuleType = rk.ledger.cli
ledger_record: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.stage_ops.record"
)
store: ModuleType = importlib.import_module("research_kit.scripts.ledger.core.store")
hook_base: ModuleType = importlib.import_module("research_kit.scripts.hook.base")
hook_session: ModuleType = importlib.import_module("research_kit.scripts.hook.session")
recall: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.lookup"
)
search_commands: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.commands"
)
search_find: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.find"
)
search_focus: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.focus"
)
search_hook_texts: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.hook_texts"
)
search_query: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.query"
)
search_lookup: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.lookup"
)
search_upkeep: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.upkeep"
)
rkindex: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.index"
)
hook_const: ModuleType = importlib.import_module("research_kit.scripts.hook.constants")
kit_const: ModuleType = importlib.import_module("research_kit.scripts.constants")

SID_ENV: str = "CLAUDE_CODE_SESSION_ID"
OLD_RK_ENV: str = "RK_OLD_RK"  # path of a released rk.py: can it read a pin?
os.environ.pop(SID_ENV, None)  # hermetic: a session id only where a test sets one
os.environ.pop("RK_SESSION_ID", None)
os.environ.pop("CODEX_THREAD_ID", None)  # a Codex shell sets it; read by the core
os.environ.pop("OPENCODE_SESSION_ID", None)  # an opencode shell sets it; same
os.environ.pop("VIBE_SESSION", None)  # a Vibe shell sets it; rk looks the id up
os.environ.pop("RK_VIBE_PID", None)
# rk keeps the lines it wrote in its cache folder: never the real ~/.cache
_CACHE: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory()
os.environ["XDG_CACHE_HOME"] = _CACHE.name
os.environ.pop("RK_RECALL", None)
S1: str = "aaaaaaaa-1111-4111-8111-111111111111"
S2: str = "bbbbbbbb-2222-4222-8222-222222222222"
LINE_RE: re.Pattern[str] = re.compile(
    r"^[A-Z]{1,3}-\d+ [a-z-]+ (0\.\d\d|1\.00) \S.*$"
)
POINTER_RE: re.Pattern[str] = re.compile(r"^- [A-Z]{1,3}-[0-9]+ \S+")  # id, owner
MARKS: tuple[str, ...] = (
    "[rk focus]", "[rk brief]", "[rk anchor]", "[rk recall]", "[rk lookup]"
)
DAY: str = r"\d{4}-\d\d-\d\d"
PROMPT: str = "should the viewer stay read only or may it write the ledger"


@contextlib.contextmanager
def env(**values: str) -> Iterator[None]:
    """Environment variables set for a block, restored after it."""
    old: dict[str, str | None] = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@contextlib.contextmanager
def repo_dir() -> Iterator[Path]:
    """A temp repo with an empty ledger, pm/kinds/ and its own RK_INDEX_DIR."""
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d).resolve()
        repo: Path = root / "repo"
        (repo / "pm" / "kinds").mkdir(parents=True)
        (repo / "pm" / "ledger.jsonl").write_text("")
        with env(RK_INDEX_DIR=str(root / "index")):
            yield repo


def _run(fn: Callable[[list[str]], int], argv: list[str]) -> tuple[int, str]:
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        code: int = fn(argv)
    return code, buf.getvalue()


def led(repo: Path, *argv: str, sid: str = "") -> str:
    """A ledger command in-process (fast); must exit 0. `sid`: the session. A
    decision gets what it needs since D-636, what follows and why. A stage opens as
    an older kit opened it, without a why (T-508: that takes a decision, D-1)."""
    if argv[:1] == ("supersede",) or argv[:2] == ("add", "decision"):
        argv = (*argv, "--then", "nothing:d", "--because", "d")
    with env(**({SID_ENV: sid} if sid else {})), mock.patch.object(
        ledger_record, "opening_fields", return_value={}
    ):
        code, out = _run(ledger.main, [*argv, "--repo", str(repo)])
    assert code == 0, (argv, out)
    return out


def rc(repo: Path, *argv: str, sid: str = "") -> tuple[int, str]:
    """A recall command in-process: (exit code, stdout)."""
    with env(**({SID_ENV: sid} if sid else {})):
        return _run(search_commands.main, [*argv, "--repo", str(repo)])


def ok(repo: Path, *argv: str, sid: str = "") -> str:
    code, out = rc(repo, *argv, sid=sid)
    assert code == 0, (argv, out)
    return out


def cli(repo: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    """rk.py <argv> --repo <repo> as a child process (the real dispatch)."""
    return subprocess.run(
        [sys.executable, "-I", str(RK_PY), *argv, "--repo", str(repo)],
        capture_output=True, text=True,
        env={k: v for k, v in os.environ.items() if k != SID_ENV},
    )


def events(repo: Path) -> list[dict[str, object]]:
    text: str = (repo / "pm" / "ledger.jsonl").read_text(encoding="utf-8")
    return [json.loads(x) for x in text.splitlines() if x.strip()]


def decide(repo: Path, title: str, owner: str = "user", sid: str = S1,
           *more: str) -> None:
    led(repo, "add", "decision", title, "--owner", owner,
        "--desc", f"Decided: {title}.", *more, sid=sid)


def seeded(repo: Path) -> None:
    """Two open stages, each claimed by a session, with decisions, tasks, a
    question to the user, a file ref, one superseded decision, one decision
    that only says it replaces another, and two pins.

    S-1 (session S1): D-1 user pinned, D-2 user, D-3 user ref src/a.py,
      T-1 ref src/a.py, D-4 lead links T-1, D-5 superseded by D-6 (user),
      DF-1 user open, T-2 running (S1), T-3 staged (S1), D-7 lead pinned.
    S-2 (session S2): D-8 user links D-7, D-9 lead, D-10 user "... replaces
      D-9" (added, not superseded: D-9 stays in force).
    In force: D-1 D-2 D-3 D-4 D-6 D-7 D-8 D-9 D-10 (nine).
    """
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("x = 1\n")
    led(repo, "add", "stage", "software-storage", "--open",
        "--desc", "The storage stage.", sid=S1)
    decide(repo, "keep the event log as the only record")
    decide(repo, "ledger storage is split per stage")
    decide(repo, "hooks stay thin wrappers", "user", S1, "--ref", "src/a.py")
    led(repo, "add", "task", "rewrite the hook wrapper", "--note", "n",
        "--desc", "A task.", "--ref", "src/a.py", sid=S1)
    decide(repo, "the wrapper keeps no state", "lead", S1, "--link", "T-1")
    decide(repo, "old wrapper rule", "user", S1, "--ref", "src/a.py")
    led(repo, "supersede", "D-5", "new wrapper rule replaces the old one",
        "--owner", "user", "--desc", "Replaced.", sid=S1)
    led(repo, "add", "deferred", "which embedding model to ship", "--owner", "user",
        "--note", "needs: the user", "--desc", "An open question.", sid=S1)
    led(repo, "add", "task", "build the index module", "--note", "n",
        "--desc", "A task.", sid=S1)
    led(repo, "start", "T-2", sid=S1)
    led(repo, "add", "task", "draft the migration notes", "--note", "n",
        "--desc", "A task.", sid=S1)
    led(repo, "staged", "T-3", "--note", "on a branch", "--desc", "Drafted.", sid=S1)
    decide(repo, "the index lives outside the repo", "lead")
    led(repo, "add", "stage", "software-viewer", "--open",
        "--desc", "The viewer stage.", sid=S2)
    decide(repo, "the viewer stays read only", "user", S2, "--link", "D-7")
    decide(repo, "viewer colours follow the terminal", "lead", S2)
    decide(repo, "viewer notes go to a side store, replaces D-9", "user", S2)
    ok(repo, "pin", "D-1", "--note", "standing rule")
    ok(repo, "pin", "D-7")


def index_of(repo: Path) -> object:
    """An open, synced index connection (caller closes)."""
    return rkindex.open_index(repo)


def shown(repo: Path, sid: str, keys: list[str]) -> set[str]:
    """Those of `keys` the index holds as shown to `sid`."""
    con: object = index_of(repo)
    try:
        got: set[str] = rkindex.shown(con, sid, keys)
        return got
    finally:
        con.close()  # type: ignore[attr-defined]


def mark(repo: Path, sid: str, keys: list[str]) -> None:
    con: object = index_of(repo)
    try:
        rkindex.mark_shown(con, sid, keys)
    finally:
        con.close()  # type: ignore[attr-defined]


def age_shown(repo: Path, sid: str, key: str, minutes: int) -> None:
    """Make the `shown` row of `key` look `minutes` old."""
    then: str = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat(
        timespec="seconds"
    )
    con: sqlite3.Connection = rkindex.open_index(repo)
    try:
        done: int = con.execute(
            "UPDATE shown SET ts = ? WHERE sid = ? AND key = ?", (then, sid, key)
        ).rowcount
        assert done == 1, (sid, key, done)
    finally:
        con.close()


def ids_of(lines: list[str]) -> list[str]:
    """The entry ids of the `- <ID> ...` lines, in order."""
    return [x.split(" ")[1] for x in lines if x.startswith("- ")]


# ---- no index needed ------------------------------------------------------------


def test_clip_never_cuts_a_word() -> None:
    text: str = "alpha beta gamma delta epsilon"
    assert recall.clip(text, 100) == text
    got: str = recall.clip(text, 20)
    assert got == "alpha beta gamma..." and len(got) <= 20, got
    assert recall.clip("alpha beta gamma delta", 13) == "alpha beta..."
    assert recall.clip("a  b\n c", 10) == "a b c"
    for width in range(8, 40):
        cut: str = recall.clip(text, width)
        assert len(cut) <= width, (width, cut)
        body: str = cut[:-3] if cut.endswith("...") else cut
        assert all(w in text.split() for w in body.split()), (width, cut)


def test_verb_names_the_command() -> None:
    assert recall.verb("add", "open", "status,title,type") == "add"
    assert recall.verb("set", "done", "status") == "close"
    assert recall.verb("set", "running", "status") == "start"
    assert recall.verb("set", "", "pin") == "pin"
    assert recall.verb("set", "", "note,unpin") == "unpin"  # DB-162
    assert recall.verb("set", "", "note") == "set"
    assert recall.verb("claim", "", "session") == "claim"


def test_rel_path_stays_inside_the_repo() -> None:
    with repo_dir() as repo:
        assert recall.rel_path(repo, "src/./a.py") == "src/a.py"
        assert recall.rel_path(repo, str(repo / "src" / "a.py")) == "src/a.py"
        assert recall.rel_path(repo, "../x.py") is None
        assert recall.rel_path(repo, str(repo.parent / "x.py")) is None
        assert recall.rel_path(repo, "") is None


def test_commands_and_budgets_are_the_frozen_ones() -> None:  # contracts 5, 7
    assert search_commands.COMMANDS == (
        "find", "inforce", "brief", "focus", "index", "pin", "unpin"
    )
    assert set(search_commands.HANDLERS) == set(search_commands.COMMANDS)
    assert (search_focus.FOCUS_BUDGET, search_focus.BRIEF_BUDGET,
            search_hook_texts.POINTER_BUDGET,
            search_hook_texts.FILE_BUDGET,
            search_focus.TITLE_CLIP) == (1400, 3000, 600, 500, 100)
    heads: list[str] = [
        search_focus.BRIEF_HEAD, search_focus.ANCHOR_HEAD, search_hook_texts.FILE_HEAD,
        *search_hook_texts.POINTER_HEADS.values(),
    ]
    assert all("records" in h and h.startswith(MARKS) for h in heads), heads
    assert set(search_hook_texts.POINTER_HEADS) == {"prompt"}


# ---- pin / unpin ------------------------------------------------------------------


def test_pin_receipts() -> None:
    with repo_dir() as repo:
        decide(repo, "first rule", sid="")
        decide(repo, "second rule", sid="")
        n: int = len(events(repo))
        assert ok(repo, "pin", "D-2", "--note", "why") == "pinned D-2: second rule\n"
        assert len(events(repo)) == n + 1
        assert ok(repo, "pin", "D-2", "--note", "why") == "D-2 is already pinned\n"
        assert len(events(repo)) == n + 1, "a second pin writes no line"
        assert ok(repo, "unpin", "D-2") == "unpinned D-2: second rule\n"
        assert ok(repo, "unpin", "D-2") == "D-2 is not pinned\n"
        assert len(events(repo)) == n + 2


def test_focus_last_line_says_unpin_for_an_unpin() -> None:  # DB-162
    with repo_dir() as repo:
        decide(repo, "first rule", sid="")
        ok(repo, "pin", "D-1", sid=S1)
        ok(repo, "unpin", "D-1", sid=S1)
        last: str = ok(repo, "focus", "--sid", S1).splitlines()[-1]
        words: list[str] = [
            x.split(" ", 1)[1] for x in last[len("last: "):].split(" | ")
        ]
        assert words == ["unpin D-1", "pin D-1"], last  # newest first


def test_pin_is_a_set_event_with_a_boolean() -> None:  # contract 1
    with repo_dir() as repo:
        decide(repo, "first rule", sid="")
        ok(repo, "pin", "D-1", sid=S1)
        ev: dict[str, object] = events(repo)[-1]
        assert ev["ev"] == "set" and ev["id"] == "D-1" and ev["f"] == {"pin": True}, ev
        assert ev["sid"] == S1 and ev["who"] == "lead" and "kit" in ev, ev
        ok(repo, "unpin", "D-1", "--note", "no longer standing", "--who", "exp1")
        ev = events(repo)[-1]
        assert ev["f"] == {"pin": False, "note": "no longer standing"}, ev
        assert ev["who"] == "exp1", ev
        assert all(e["ev"] in ("add", "set") for e in events(repo))
        assert store.load(repo)["D-1"].extra["pin"] is False


def test_pin_note_is_appended_like_set_note() -> None:
    with repo_dir() as repo:
        led(repo, "add", "decision", "first rule", "--owner", "user",
            "--note", "the first line", "--desc", "D.")
        ok(repo, "pin", "D-1", "--note", "standing for every session")
        assert store.load(repo)["D-1"].note == (
            "the first line\nstanding for every session"
        )
        code, out = rc(repo, "pin", "D-1", "--note", "  ")
        assert code == 1 and out.startswith("error: --note needs text"), out


def test_pin_several_ids_and_one_bad_refuses_all() -> None:
    with repo_dir() as repo:
        decide(repo, "first rule", sid="")
        decide(repo, "second rule", sid="")
        n: int = len(events(repo))
        code, out = rc(repo, "pin", "D-1", "D-9", "D-2")
        assert code == 1 and "no such entry D-9" in out, out
        assert out.startswith("error: ") and len(out.splitlines()) == 1, out
        assert len(events(repo)) == n
        assert ok(repo, "pin", "D-1", "D-2", "D-1").splitlines() == [
            "pinned D-1: first rule", "pinned D-2: second rule"
        ]
        assert len(events(repo)) == n + 2


def test_pin_takes_a_label() -> None:
    with repo_dir() as repo:
        led(repo, "add", "stage", "software-a", "--open", "--desc", "A stage.")
        led(repo, "add", "decision", "spec approved", "--owner", "user",
            "--label", "01/SPEC", "--desc", "D.")
        assert ok(repo, "pin", "01/SPEC") == "pinned D-1: spec approved\n"


def test_pin_through_rk_py_and_other_commands_still_read() -> None:
    with repo_dir() as repo:
        decide(repo, "first rule", sid="")
        r: subprocess.CompletedProcess[str] = cli(repo, "pin", "D-1", "--note", "x")
        assert r.returncode == 0 and r.stdout == "pinned D-1: first rule\n", (
            r.stdout, r.stderr)
        for argv in (["list", "--all"], ["show", "D-1"], ["doctor"]):
            r = cli(repo, *argv)
            assert r.returncode == 0, (argv, r.stdout, r.stderr)
        assert "pin: True" in cli(repo, "show", "D-1").stdout


def test_pin_old_kit_reads() -> None:
    """A released rk.py (path in $RK_OLD_RK) lists and shows a ledger that
    holds pin events. Without the variable the test only says so."""
    old: str = os.environ.get(OLD_RK_ENV, "")
    if not old:
        print(f"  (skipped: set {OLD_RK_ENV} to a released rk.py)")
        return
    with repo_dir() as repo:
        decide(repo, "first rule", sid="")
        ok(repo, "pin", "D-1", "--note", "x")
        for argv in (["list"], ["show", "D-1"]):
            r: subprocess.CompletedProcess[str] = subprocess.run(
                [sys.executable, "-I", old, *argv, "--repo", str(repo)],
                capture_output=True, text=True,
            )
            assert r.returncode == 0, (argv, r.stdout, r.stderr)
        assert "pin: True" in r.stdout, r.stdout
        assert all(e["ev"] in ("add", "set", "claim") for e in events(repo))


# ---- the list of the user's corrections (D-749) ---------------------------------------

WORDS: str = "what are these humongous commands.... doesn't that go against rk"


def correct(repo: Path, rule: str, way: str = "Do it like this.", words: str = WORDS,
            owner: str = "user", sid: str = "") -> None:
    """Logs a decision with its three parts, not yet on the list."""
    argv: list[str] = ["add", "decision", rule, "--owner", owner, "--desc", way,
                       "--because", words, "--then", "nothing:d", "--repo", str(repo)]
    with env(**({SID_ENV: sid} if sid else {})):
        code, out = _run(ledger.main, argv)
    assert code == 0, out


def begin(repo: Path, *mode: str) -> str:
    """What rk session-start prints for session S1."""
    r: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-I", str(RK_PY), "session-start", "--repo", str(repo), *mode],
        capture_output=True, text=True, env={**os.environ, SID_ENV: S1},
    )
    assert r.returncode == 0 and r.stderr == "", r.stderr
    return r.stdout


def test_a_correction_leads_the_start_and_the_compact_until_unpinned() -> None:
    """Marked, it is the first thing a session reads, whole, and nothing below says it
    again: not the pinned part, not after a compact the session's own decisions."""
    way: str = "Text of a file: Write or Edit. " + "Each step in a call of its own. " * 6
    with repo_dir() as repo:
        correct(repo, "one plain command per shell call", way, sid=S1)
        decide(repo, "the viewer stays read only")
        ok(repo, "pin", "D-1", "D-2")
        assert "rk corrections" not in begin(repo), "a plain pin is no correction"
        ok(repo, "pin", "D-1", "--correction")
        for mode in ([], ["--mode", "post"]):
            out: str = begin(repo, *mode)
            block: list[str] = out.splitlines()[:3]
            assert block[0].startswith("[rk corrections] "), out
            assert block[1].startswith("- D-1: one plain") and way.strip() in block[1]
            assert re.search(rf"user, {DAY}: \"{re.escape(WORDS)}\"$", block[2]), out
            recall_part: str = out[out.index("[rk focus]"):]
            assert "- D-1 " not in recall_part and "- D-2 " in recall_part, out
        assert ok(repo, "brief").startswith("[rk corrections] ")
        assert "corrections_list: True" in cli(repo, "show", "D-1").stdout
        ok(repo, "unpin", "D-1", "--note", "their yes")
        assert "rk corrections" not in begin(repo) + ok(repo, "brief")
        assert "corrections_list: " not in cli(repo, "show", "D-1").stdout


def test_a_replaced_correction_leaves_the_list() -> None:
    with repo_dir() as repo:
        correct(repo, "first rule")
        ok(repo, "pin", "D-1", "--correction")
        led(repo, "supersede", "D-1", "second rule", "--owner", "user", "--desc", "D.")
        assert "rk corrections" not in begin(repo)
        assert "corrections_list: " not in cli(repo, "show", "D-1").stdout
        ok(repo, "pin", "D-2", "--correction")
        assert "- D-2: second rule" in begin(repo).splitlines()[1]


def test_a_mark_left_by_an_older_unpin_does_not_come_back() -> None:
    """rk 0.3.9 unpins without the mark: off the list, and a later plain pin is one."""
    with repo_dir() as repo:
        correct(repo, "first rule")
        ok(repo, "pin", "D-1", "--correction")
        with (repo / "pm" / "ledger.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({**events(repo)[-1], "f": {"pin": False}}) + "\n")
        assert "rk corrections" not in begin(repo)
        ok(repo, "pin", "D-1")
        assert "rk corrections" not in begin(repo)
        ok(repo, "pin", "D-1", "--correction")
        assert "rk corrections" in begin(repo)
        assert "already" in ok(repo, "pin", "D-1"), "a plain pin keeps the mark"
        assert "rk corrections" in begin(repo)


def test_what_is_no_correction_is_refused_and_writes_nothing() -> None:
    with repo_dir() as repo:
        led(repo, "add", "task", "a task", "--note", "n", "--desc", "D.")
        correct(repo, "a rule of the lead", owner="lead")
        correct(repo, "a long one", words="x" * 340)
        correct(repo, "a dropped one")
        led(repo, "drop", "D-3", "--note", "n")
        correct(repo, "a good one")
        n: int = len(events(repo))
        for eid, why in (("T-1", "a task"), ("D-1", "lead"), ("D-2", "350"),
                         ("D-3", "dropped")):
            code, out = rc(repo, "pin", "D-4", eid, "--correction")
            assert code == 1 and eid in out and why in out, out
        assert len(events(repo)) == n
        # an entry of an older rk can lack a part: the refusal names the command
        store.append(repo, lambda s: [rk.ledger.core.model.make_event(
            "lead", "set", "D-4", {"because": ""})])
        code, out = rc(repo, "pin", "D-4", "--correction")
        assert code == 1 and "--because" in out, out


def test_a_full_list_refuses_one_more_and_names_what_stands_on_it() -> None:
    with repo_dir() as repo:
        for i in range(6):
            correct(repo, f"rule number {i}", words="w" * 250)
        ok(repo, "pin", "D-1", "D-2", "D-3", "D-4", "--correction")
        n: int = len(events(repo))
        code, out = rc(repo, "pin", "D-5", "--correction")
        assert code == 1 and "1500" in out and len(events(repo)) == n, out
        assert all(f"D-{i} rule number {i - 1}" in out for i in range(1, 5)), out
        ok(repo, "unpin", "D-1", "--note", "their yes")
        ok(repo, "pin", "D-5", "--correction")
        # two computers can each add one: whole entries, and the rest by its id
        store.append(repo, lambda s: [rk.ledger.core.model.make_event(
            "lead", "set", "D-6", {"pin": True, "corrections_list": True})])
        start: list[str] = begin(repo).splitlines()
        assert [x[:6] for x in start if x.startswith("- D-")][:4] == [
            "- D-6:", "- D-5:", "- D-4:", "- D-3:"], start
        assert "D-2" in start[9], start
        assert ok(repo, "brief").splitlines()[:10] == start[:10]


def test_set_keeps_a_correction_one_of_the_user() -> None:
    """What the list calls the user's stays theirs: on it, an entry cannot get another
    owner or lose what it needs, and each change says that it stands there."""
    with repo_dir() as repo:
        correct(repo, "first rule")
        assert "list" not in led(repo, "set", "D-1", "--title", "a first rule")
        ok(repo, "pin", "D-1", "--correction")
        n: int = len(events(repo))
        for given in (["--owner", "lead"], ["--because", "x" * 340], ["--no-pin"],
                      ["--type", "event"]):
            code, out = _run(
                ledger.main, ["set", "D-1", *given, "--repo", str(repo)]
            )
            assert code == 1 and "rk unpin D-1" in out, (given, out)
        assert len(events(repo)) == n
        assert "list" in led(repo, "set", "D-1", "--title", "the first rule")
        # an rk without this check wrote another owner: its words are not the user's
        store.append(repo, lambda s: [rk.ledger.core.model.make_event(
            "lead", "set", "D-1", {"owner": "lead"})])
        assert "rk corrections" not in begin(repo) + ok(repo, "brief")


def test_set_cannot_push_a_correction_off_a_full_list() -> None:  # DB-370
    """A longer text needs room on the list as a new entry does; one that is too full
    already (two computers added one each) still takes a shorter text."""
    with repo_dir() as repo:
        for i in range(1, 6):
            correct(repo, f"rule number {i}", words="w" * (300 if i < 4 else 230))
        ok(repo, "pin", "D-1", "D-2", "D-3", "D-4", "--correction")
        assert "no room" not in begin(repo)
        n: int = len(events(repo))
        longer: list[str] = ["set", "D-4", "--desc", "Do it like this. " * 5]
        code, out = _run(ledger.main, [*longer, "--repo", str(repo)])
        assert code == 1 and "1500" in out and len(events(repo)) == n, out
        store.append(repo, lambda s: [rk.ledger.core.model.make_event(
            "lead", "set", "D-5", {"pin": True, "corrections_list": True})])
        assert "no room" in begin(repo)
        led(repo, "set", "D-4", "--desc", "Do it.")


def test_a_ledger_that_cannot_be_read_does_not_hide_the_list_unsaid() -> None:
    with repo_dir() as repo:
        correct(repo, "first rule")
        ok(repo, "pin", "D-1", "--correction")
        with (repo / "pm" / "ledger.jsonl").open("a", encoding="utf-8") as f:
            f.write('{"broken\n{"tail": 1}\n')
        first: str = begin(repo).splitlines()[0]
        assert first.startswith("[rk corrections] ") and "rk doctor" in first, first


def test_a_correction_does_not_leave_the_list_unsaid() -> None:
    """Each command that takes one off says so, with the way back; an unpin needs a
    reason first."""
    with repo_dir() as repo:
        for i in range(1, 4):
            correct(repo, f"rule {i}")
        ok(repo, "pin", "D-1", "D-2", "D-3", "--correction")
        n: int = len(events(repo))
        code, out = rc(repo, "unpin", "D-1")
        assert code == 1 and "--note" in out and len(events(repo)) == n, out
        new: list[str] = ["a new rule", "--owner", "user", "--desc", "D."]
        for said, back in (
            (ok(repo, "unpin", "D-1", "--note", "their yes"), "rk pin D-1 --correction"),
            (led(repo, "drop", "D-2", "--note", "their yes"), "rk add decision"),
            (led(repo, "supersede", "D-3", *new), "rk pin D-4 --correction"),
        ):
            assert "corrections" in said and back in said, said
        assert "corrections" not in led(repo, "drop", "D-1", "--note", "n")


def test_a_character_the_output_cannot_show_does_not_stop_the_start() -> None:
    """On Windows rk always writes UTF-8, which can show it."""
    code: str = "utf-8" if stand.WINDOWS else "latin-1"
    shown: str = "\U0001f600" if stand.WINDOWS else r"\U0001f600"
    with repo_dir() as repo:
        correct(repo, "first rule", words="no more of this \U0001f600 please")
        ok(repo, "pin", "D-1", "--correction")
        r: subprocess.CompletedProcess[str] = subprocess.run(  # no -I: it drops the
            [sys.executable, str(RK_PY), "session-start", "--repo", str(repo)],
            capture_output=True, encoding=code,  # encoding that is asked for
            env={**os.environ, SID_ENV: S1, "PYTHONIOENCODING": "latin-1"},
        )
        assert r.returncode == 0, r.stderr
        assert f"no more of this {shown} please" in r.stdout and "[rk focus]" in r.stdout


def test_pin_suggest_lists_candidates_and_writes_nothing() -> None:
    """`rk pin --suggest`: unpinned decisions in force that others link or that
    are worded as a rule (always, never, only, every, must, default), best
    first, at most 15, in the find line shape, then how to pin one."""
    hint: str = 'rk pin <ID> --note "<why>"'
    with repo_dir() as repo:
        seeded(repo)
        decide(repo, "always ask before the release moves", "user", S2)  # D-11
        decide(repo, "notes never go into the ledger and must stay local", "user", S2)
        for i in range(13):  # four tasks link D-2, nine link D-3 (a hub)
            led(repo, "add", "task", f"chore {i}", "--note", "n", "--desc", "A task.",
                "--link", "D-2" if i < 4 else "D-3", sid=S1)
        n: int = len(events(repo))
        out: list[str] = ok(repo, "pin", "--suggest").splitlines()
        assert out[-1] == hint and all(LINE_RE.match(x) for x in out[:-1]), out
        ids: list[str] = [x.split(" ", 1)[0] for x in out[:-1]]
        # D-12: two rule words (6); D-3: cited 9, counted as 5 at most: a hub of
        # links does not beat a rule; D-2: cited 4; D-11, D-8 (`only`): one word
        assert ids == ["D-12", "D-3", "D-2", "D-11", "D-8"], out
        assert out[0].startswith("D-12 in-force 1.00 notes never go into the ledger")
        assert out[0].endswith(" [S-2] never, must"), out[0]
        assert out[1].startswith("D-3 in-force 0.83 ") and out[1].endswith(
            " [S-1] cited 9"), out[1]
        assert out[2].endswith(" [S-1] cited 4"), out[2]
        assert all(" in-force " in x for x in out[:-1]), out
        assert not {"D-1", "D-7", "D-5"} & set(ids)  # pinned; superseded
        assert len(events(repo)) == n, "--suggest writes nothing"
        ok(repo, "pin", "D-12", "--note", "standing")
        assert "D-12" not in ok(repo, "pin", "--suggest")  # pinned: no candidate
        for i in range(20):
            decide(repo, f"every build number {i} runs the gate", "user", S2)
        many: list[str] = ok(repo, "pin", "--suggest").splitlines()
        assert len(many) == 16 and many[-1] == hint, len(many)
        r: subprocess.CompletedProcess[str] = cli(repo, "pin", "--suggest")
        assert r.returncode == 0 and r.stdout.splitlines() == many, (r.stdout, r.stderr)
        code, err = rc(repo, "pin")
        assert code == 1 and err.startswith("error: ") and "--suggest" in err, err
        code, err = rc(repo, "pin", "D-2", "--suggest")
        assert code == 1 and err.startswith("error: --suggest takes no ID"), err
        assert len(events(repo)) == n + 21, "an error writes nothing"
    with repo_dir() as repo:
        decide(repo, "a plain choice of words", sid="")
        assert ok(repo, "pin", "--suggest").splitlines() == [
            "no candidates: no unpinned decision in force is linked by another "
            "entry or worded as a rule"]


# ---- find, inforce, index ---------------------------------------------------------


def test_find_line_shape() -> None:
    with repo_dir() as repo:
        seeded(repo)
        out: list[str] = ok(repo, "find", "splitting", "the", "ledgers").splitlines()
        assert out[0].startswith("D-2 in-force "), out
        assert out[0].endswith(" ledger storage is split per stage [S-1]"), out
        hits: list[str] = [x for x in out if not re.match(r"\d+ of \d+ ", x)]
        assert hits and all(LINE_RE.match(x) for x in hits), out
        pinned: str = ok(repo, "find", "event", "log", "record").splitlines()[0]
        assert pinned.startswith("D-1 in-force ") and pinned.endswith(
            " [pin,S-1]"), pinned
        task: str = ok(repo, "find", "index", "module", "--type", "task")
        assert task.splitlines()[0].startswith("T-2 running "), task


def test_find_no_match_says_what_to_try() -> None:  # requirement R-9
    with repo_dir() as repo:
        seeded(repo)
        out: list[str] = ok(repo, "find", "qqqzzz").splitlines()
        assert len(out) == 1 and out[0].startswith("no match for: qqqzzz;"), out
        assert "rk search" in out[0] and "rk inforce" in out[0], out
        assert ok(repo, "find", "qqqzzz", "--explain").splitlines() == out
        assert ok(repo, "inforce", "qqqzzz", "words").startswith(
            "no match for: qqqzzz words;")


def test_find_limit_footer_and_filters() -> None:
    with repo_dir() as repo:
        seeded(repo)
        out: list[str] = ok(repo, "find", "wrapper", "--limit", "1").splitlines()
        assert len(out) == 2, out
        m: re.Match[str] | None = re.fullmatch(
            r"1 of (\d+) \(--limit 0: all; --explain: matched terms\)", out[1])
        assert m is not None and int(m.group(1)) >= 3, out
        every: list[str] = ok(repo, "find", "wrapper", "--limit", "0").splitlines()
        assert len(every) == int(m.group(1)) and all(LINE_RE.match(x) for x in every)
        assert any(x.startswith("D-5 superseded ") for x in every), every
        force: str = ok(repo, "find", "wrapper", "--in-force", "--limit", "0")
        assert "D-5 " not in force and "T-1 " not in force, force
        assert all(" in-force " in x for x in force.splitlines()), force
        staged: str = ok(repo, "find", "viewer", "--stage", "S-2", "--limit", "0")
        assert staged and all("[S-2" in x for x in staged.splitlines()), staged
        assert ok(repo, "find", "viewer", "--stage", "02", "--limit", "0") == staged
        code, err = rc(repo, "find", "viewer", "--stage", "S-9")
        assert code == 1 and err == "error: no stage 'S-9'\n", err


def test_find_json_keys() -> None:  # contract 6
    with repo_dir() as repo:
        seeded(repo)
        raw: str = ok(repo, "find", "splitting", "the", "ledgers", "--json")
        assert raw.count("\n") == 1, raw
        got: dict[str, object] = json.loads(raw)
        assert set(got) == {"hits", "total", "backend"}, got
        assert got["backend"] in ("fts5", "scan") and isinstance(got["total"], int)
        hits: object = got["hits"]
        assert isinstance(hits, list) and hits, got
        assert set(hits[0]) == {
            "id", "type", "status", "inforce", "pin", "owner", "stage", "title",
            "rel", "score", "terms",
        }, hits[0]
        assert hits[0]["id"] == "D-2" and hits[0]["inforce"] is True, hits[0]
        assert 0.0 <= hits[0]["rel"] <= 1.0 and isinstance(hits[0]["terms"], list)
        none: dict[str, object] = json.loads(ok(repo, "find", "qqqzzz", "--json"))
        assert none["hits"] == [] and none["total"] == 0, none


def test_find_names_hidden_events() -> None:  # D-641
    with repo_dir() as repo:
        seeded(repo)
        plain: str = ok(repo, "find", "wrapper")
        for t in ("compact first", "compact later", "compact the wrapper"):
            led(repo, "add", "event", t, sid=S1)
        out: list[str] = ok(repo, "find", "compact").splitlines()
        assert out[-1] == "3 events also match: rk find compact --type event", out
        assert not any(x.startswith("E-") for x in out), out
        out = ok(repo, "find", "wrapper", "--explain").splitlines()
        assert out[-1] == "1 event also matches: rk find wrapper --type event", out
        assert ok(repo, "find", "wrapper").splitlines()[:-1] == plain.splitlines()
        got: dict[str, Any] = json.loads(ok(repo, "find", "compact", "--json"))
        assert got["events"] == 3 and got["hits"] == [], got
        assert search_find.find_data(repo, "compact", 20) == got  # the viewer's search
        # the printed command shows them, with the words and the stage as given
        listed: list[str] = ok(repo, "find", "compact", "--type", "event").splitlines()
        assert sorted(x.split(" ")[0] for x in listed) == ["E-1", "E-2", "E-3"], listed
        out = ok(repo, "find", "compact first", "--stage", "S-1").splitlines()
        assert out[-1] == (
            "3 events also match: rk find 'compact first' --type event --stage S-1"
        ), out
        # none: no line and no key; events are never in force
        for argv in (("viewer",), ("compact", "--stage", "S-2"),
                     ("compact", "--in-force"), ("compact", "--type", "task")):
            assert "also match" not in ok(repo, "find", *argv), argv
            assert "events" not in json.loads(ok(repo, "find", *argv, "--json")), argv


def test_find_lists_the_events_of_a_project_that_declares_the_type() -> None:
    with repo_dir() as repo:
        (repo / "pm" / "kinds" / "k.md").write_text("<!-- rk:type event EV -->\n")
        led(repo, "add", "event", "harbour fair", "--desc", "d")
        out: str = ok(repo, "find", "harbour")
        assert out.startswith("EV-1 open ") and "also match" not in out, out
        got: dict[str, Any] = search_find.find_data(repo, "harbour", 20)
        assert got["total"] == 1 and "events" not in got, got


def test_find_answers_beside_an_unreadable_kind_file() -> None:
    with repo_dir() as repo:
        seeded(repo)
        led(repo, "add", "event", "compact first", sid=S1)
        want: str = ok(repo, "find", "compact")
        assert "1 event also matches" in want, want
        (repo / "pm" / "kinds" / "k.md").write_bytes(b"\xff\xfe not UTF-8\n")
        assert ok(repo, "find", "compact") == want
        assert search_find.find_data(repo, "compact", 20)["events"] == 1


def test_brief_and_pointers_skip_events() -> None:  # a pinned event is in neither
    with repo_dir() as repo:
        seeded(repo)
        led(repo, "add", "event", "the viewer stays read only, says the ledger",
            "--owner", "user", "--pin", "--ref", "src/a.py", sid=S1)
        led(repo, "add", "decision", "the viewer may write the ledger, pinned",
            "--owner", "user", "--desc", "d", "--pin", "--ref", "src/a.py", sid=S1)
        led(repo, "set", "D-11", "--type", "event", sid=S1)
        for text in (
            ok(repo, "brief", "--sid", S1), ok(repo, "inforce", "--limit", "0"),
            ok(repo, "inforce", "viewer", "--limit", "0"),
            ok(repo, "inforce", "--file", "src/a.py", "--limit", "0"),
            search_hook_texts.pointers(repo, S1, PROMPT),
            search_hook_texts.pointers(repo, S2, "what did D-8 say, and E-1 and D-11"),
            search_hook_texts.file_pointers(repo, S1, "src/a.py"),
        ):
            assert text and "E-1" not in text and "D-11" not in text, text
        # what a compact keeps: the brief and the session's own decisions
        block: str = search_hook_texts.session_block(repo, S1, "compact", 9500)
        named: list[str] = [x for x in block.splitlines() if x.startswith("- ")]
        assert named and not {"E-1", "D-11"} & set(ids_of(named)), block


def test_find_explain() -> None:
    with repo_dir() as repo:
        seeded(repo)
        out: list[str] = ok(
            repo, "find", "splitting", "the", "ledgers", "--explain", "--limit", "1"
        ).splitlines()
        assert out[0].startswith("D-2 ") and out[1].startswith("  terms: "), out
        assert re.fullmatch(r"  terms: (\S+\([tn]\) ?)+", out[1]), out[1]
        assert "splitting(t)" in out[1] and "ledgers(t)" in out[1], out[1]
        assert out[-1] in ("backend: fts5", "backend: scan"), out
        body: str = ok(repo, "find", "decided", "wrapper", "--explain", "--limit", "0")
        assert re.search(r"  terms: decided\(n\) wrapper\(t\)", body), body
        named: list[str] = ok(repo, "find", "D-3", "--explain").splitlines()
        assert named[0].startswith("D-3 in-force 1.00 ") and named[1] == (
            "  terms: =D-3(t)"), named


def test_find_same_with_scan_backend_and_after_drop() -> None:
    with repo_dir() as repo:
        seeded(repo)
        first: str = ok(repo, "find", "splitting", "the", "ledgers")
        assert ok(repo, "index", "drop") == "index: dropped\n"
        assert ok(repo, "index", "drop") == "index: nothing to drop\n"
        assert ok(repo, "find", "splitting", "the", "ledgers") == first
        older: Path = rkindex.index_dir(repo) / "index.sqlite"  # what rk 0.3.9 uses
        older.write_bytes(b"")
        assert ok(repo, "index", "drop") == "index: dropped\n" and older.is_file()
        with env(RK_INDEX_FTS="0"):
            ok(repo, "index", "rebuild")
            scan: str = ok(repo, "find", "splitting", "the", "ledgers")
            assert scan.splitlines()[0].startswith("D-2 "), scan
            assert ", scan, " in ok(repo, "index", "status")


SETUP: str = "leaf-ir-int8"
MODEL: str = "leaf-ir-int8@1a2b3c4d"  # the store folder's name
UNSUPPORTED: str = "meaning-based search needs onnxruntime 1.32: not available on"
HEAVY: tuple[str, ...] = (
    "research_kit.scripts.ledger.search.vectors",
    "research_kit.scripts.ledger.search.semantic",
    "onnxruntime",
    "tokenizers",
    "numpy",
)


@contextlib.contextmanager
def imports() -> Iterator[list[str]]:
    """The full names the import statements inside the block ask for, whether or not
    the module was loaded before."""
    asked: list[str] = []
    real: Callable[..., Any] = builtins.__import__

    def spy(
        name: str, globals: Mapping[str, object] | None = None,
        locals: Mapping[str, object] | None = None,
        fromlist: Sequence[str] | None = (), level: int = 0,
    ) -> ModuleType:
        asked.extend([name, *(f"{name}.{x}" for x in fromlist or ())])
        return real(name, globals, locals, fromlist, level)

    with mock.patch.object(builtins, "__import__", spy):
        yield asked


def key_set(repo: Path, raw: str = "") -> None:
    """pm/config.json names a semantic setup (or holds `raw`)."""
    (repo / "pm" / "config.json").write_text(
        raw or json.dumps({"pm": "tracked", "semantic": SETUP}), encoding="utf-8"
    )


@contextlib.contextmanager
def semantic_stubs(
    repo: Path, cos: dict[str, float], why: str = "", fail: str = ""
) -> Iterator[list[tuple[object, ...]]]:
    """semantic.py and vectors.py as stubs (arch3 DECISIONS 4),
    to the INTERFACES of the design: ready() gives the store folder, or `why`
    when set; the provider scores the ids of `cos` it is handed; `fail`
    ("load" or "provider") raises VectorsError there. Yields the calls."""
    calls: list[tuple[object, ...]] = []
    folder: Path = repo.parent / "models" / MODEL

    class VectorsError(Exception):
        pass

    def ready(setup: str) -> tuple[Path | None, str]:
        calls.append(("ready", setup))
        return (None, why) if why else (folder, "")

    def embedder(texts: list[str], is_query: bool) -> list[bytes]:
        raise AssertionError("the stub provider embeds nothing")

    def load(where: Path) -> Callable[[list[str], bool], list[bytes]]:
        calls.append(("load", where.name))
        if fail == "load":
            raise VectorsError("model files unreadable")
        return embedder

    def embed(
        con: sqlite3.Connection, model: str, emb: object,
        docs: list[tuple[str, str]], cap: int | None = 64,
    ) -> tuple[int, int]:
        calls.append(("embed", model, docs, cap))
        return 0, 0

    def provider(
        con: sqlite3.Connection, model: str, emb: object
    ) -> Callable[[str, list[tuple[str, str]]], list[tuple[str, float]]]:
        calls.append(("provider", model))

        def score(query: str, docs: list[tuple[str, str]]) -> list[tuple[str, float]]:
            calls.append(("score", query))
            if fail == "provider":
                raise VectorsError("runtime broke")
            return [(i, cos[i]) for i, _ in docs if i in cos]

        return score

    sem: ModuleType = ModuleType("semantic")
    vars(sem).update(ready=ready, UNSUPPORTED=UNSUPPORTED)
    vx: ModuleType = ModuleType("vectors")
    vars(vx).update(
        VectorsError=VectorsError, load=load, embed=embed, provider=provider
    )
    with stand.swapped(**{
        "ledger.search.semantic": sem, "ledger.search.vectors": vx
    }):
        yield calls


def test_find_without_the_key_loads_nothing() -> None:  # arch3 R1, D-250
    with repo_dir() as repo:
        seeded(repo)
        argv: list[tuple[str, ...]] = [
            ("find", "wrapper", "--limit", "0"), ("find", "wrapper", "--json"),
            ("find", "wrapper", "--explain"),
        ]
        before: list[str] = [ok(repo, *a) for a in argv]
        with imports() as loaded:
            with semantic_stubs(repo, {"D-9": 0.9}) as calls:
                for raw in ('{"pm": "tracked"}', "not json", '{"semantic": ""}'):
                    key_set(repo, raw)
                    assert [ok(repo, *a) for a in argv] == before, raw
        assert calls == [] and not {
            "research_kit.scripts.ledger.search.semantic",
            "research_kit.scripts.ledger.search.vectors",
        } & set(loaded)


def test_hook_paths_never_load_the_semantic_modules() -> None:  # arch3 R2, D-303
    with repo_dir() as repo:
        seeded(repo)
        key_set(repo)
        for name in ("semantic", "vectors"):
            stand.forget(f"ledger.search.{name}")
        for name in ("onnxruntime", "tokenizers", "numpy"):
            sys.modules.pop(name, None)
        with imports() as loaded:
            assert search_hook_texts.pointers(repo, S2, PROMPT)
            assert search_hook_texts.session_block(repo, S1, "start", 9500)
            assert ok(repo, "index", "status").startswith("index: ")
        assert not {
            "research_kit.scripts.ledger.search.semantic",
            "research_kit.scripts.ledger.search.vectors",
        } & set(loaded), loaded
        assert not [m for m in HEAVY if m in sys.modules], sys.modules.keys()


def test_find_fuses_with_a_ready_provider() -> None:  # arch3 R5, R13
    with repo_dir() as repo:
        seeded(repo)
        key_set(repo)
        cos: dict[str, float] = {"D-9": 0.95, "DF-1": 0.9, "D-10": 0.2}
        q: tuple[str, ...] = ("keep", "the", "event", "log")
        with semantic_stubs(repo, cos) as calls:
            out: list[str] = ok(repo, "find", *q, "--limit", "0").splitlines()
            got: dict[str, Any] = json.loads(ok(repo, "find", *q, "--json"))
            said: list[str] = ok(repo, "find", *q, "--explain").splitlines()
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            docs: list[tuple[str, str]] = rkindex.docs(con)
        finally:
            con.close()
        assert calls[:4] == [
            ("ready", SETUP), ("load", MODEL), ("embed", MODEL, docs, 64),
            ("provider", MODEL),
        ], calls[:4]
        assert ("score", "keep the event log") in calls
        found: list[str] = [x.split(" ")[0] for x in out]
        # D-1 tops the word list, D-9 the vector list (tie: words first); D-10
        # says it replaces D-9: demote still puts D-9 below it
        assert found[0] == "D-1" and "DF-1" in found, out
        assert found.index("D-10") < found.index("D-9"), out
        assert "[S-2,replaced? by D-10]" in out[found.index("D-9")], out
        nums: list[float] = [float(x.split(" ")[2]) for x in out]
        assert nums[0] == 1.0 and nums == sorted(nums, reverse=True), out
        assert re.fullmatch(r"(fts5|scan)\+vec:" + re.escape(MODEL), got["backend"])
        hits: dict[str, dict[str, Any]] = {h["id"]: h for h in got["hits"]}
        frozen: set[str] = {
            "id", "type", "status", "inforce", "pin", "owner", "stage", "title",
            "rel", "score", "terms",
        }
        assert set(hits["D-1"]) == frozen, hits["D-1"]  # no vector rank: no cos
        assert set(hits["DF-1"]) == frozen | {"cos"}, hits["DF-1"]
        assert hits["DF-1"]["cos"] == 0.9 and hits["DF-1"]["rel"] == 0.0
        assert hits["DF-1"]["terms"] == [] and hits["D-9"]["cos"] == 0.95
        assert hits["D-1"]["rel"] == 1.0 and hits["D-1"]["score"] == 1.0
        at: dict[str, int] = {x.split(" ")[0]: n for n, x in enumerate(said)}
        assert said[at["D-1"] + 1].startswith("  terms: "), said
        assert said[at["D-1"] + 2] == "  ranks: word 1 meaning - cos -", said
        assert said[at["DF-1"] + 1] == "  terms: -", said
        assert said[at["DF-1"] + 2] == "  ranks: word - meaning 2 cos 0.900", said
        assert said[at["D-9"] + 2] == "  ranks: word - meaning 1 cos 0.950", said
        assert said[-1] == f"backend: {got['backend']}", said


def test_viewer_search_blends_as_find_does() -> None:  # D-668
    """find_data (the viewer's /api/find) is what `rk find --json` prints, with the
    matches by meaning; when they cannot run it is the word answer, and nothing on
    stderr: the server would repeat the line at every key."""
    with repo_dir() as repo:
        seeded(repo)
        q: str = "keep the event log"
        words: dict[str, object] = search_find.find_data(repo, q, 20)
        key_set(repo)
        with semantic_stubs(repo, {"D-9": 0.95, "DF-1": 0.9}):
            got: dict[str, Any] = search_find.find_data(repo, q, 20)
            assert got == json.loads(ok(repo, "find", q, "--json", "--limit", "20"))
        assert got["backend"].endswith("+vec:" + MODEL), got["backend"]
        assert "DF-1" in [h["id"] for h in got["hits"]], got  # no word in common
        for why, fail in (("model files missing", ""), ("", "load"), ("", "provider")):
            err: io.StringIO = io.StringIO()
            with semantic_stubs(repo, {"D-9": 0.95}, why, fail), \
                    contextlib.redirect_stderr(err):
                assert search_find.find_data(repo, q, 20) == words, (why, fail)
            assert err.getvalue() == "", err.getvalue()


def test_find_with_the_key_but_no_fusion_says_why() -> None:  # arch3 R6, R13
    with repo_dir() as repo:
        seeded(repo)
        q: tuple[str, ...] = ("keep", "the", "event", "log")
        plain: str = ok(repo, "find", *q)
        js: str = ok(repo, "find", *q, "--json")
        said: list[str] = ok(repo, "find", *q, "--explain").splitlines()
        key_set(repo)
        cases: list[tuple[dict[str, float], str, str, str]] = [
            ({"D-9": 0.9}, "model files missing: onnx/model_quantized.onnx", "",
             "model files missing: onnx/model_quantized.onnx"),
            ({"D-9": 0.9}, "", "load", "model files unreadable"),
            ({"D-9": 0.9}, "", "provider", "runtime broke"),
        ]
        for cos, why, fail, reason in cases:
            with semantic_stubs(repo, cos, why, fail) as calls:
                assert ok(repo, "find", *q) == plain, reason
                assert ok(repo, "find", *q, "--json") == js, reason
                got: list[str] = ok(repo, "find", *q, "--explain").splitlines()
            assert got[:-1] == said[:-1] and got[-1] == (
                f"{said[-1]}; semantic: {reason}"), (reason, got)
            if why:
                assert [c[0] for c in calls] == ["ready"] * 3, calls


def find_stderr(repo: Path, *argv: str) -> tuple[str, str]:
    """`rk find` in-process: (stdout, stderr)."""
    out: io.StringIO = io.StringIO()
    err: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code: int = search_commands.main(["find", *argv, "--repo", str(repo)])
    assert code == 0, (argv, out.getvalue(), err.getvalue())
    return out.getvalue(), err.getvalue()


def test_find_says_on_stderr_when_meaning_cannot_run() -> None:  # DB-206, blind12 F4
    """The key is set but ready() gives a reason (runtime, model folder, unknown
    setup): plain `rk find` prints the word answer on stdout, unchanged, and one
    line on stderr naming the reason and `rk semantic status`."""
    with repo_dir() as repo:
        seeded(repo)
        q: tuple[str, ...] = ("keep", "the", "event", "log")
        plain: str = ok(repo, "find", *q)
        key_set(repo)
        for why in (
            "meaning-based search needs onnxruntime, tokenizers and numpy, which "
            "this rk does not have: uv tool install ...",
            "model files not in /x: tokenizer.json missing; run rk semantic on",
            'unknown semantic setup "kitten" in pm/config.json',
        ):
            with semantic_stubs(repo, {"D-9": 0.9}, why=why):
                out, err = find_stderr(repo, *q)
                assert out == plain, (why, out)
                lines: list[str] = err.splitlines()
                assert len(lines) == 1 and why in lines[0], (why, err)
                assert "rk semantic status" in lines[0], err
                assert find_stderr(repo, *q, "--json")[1] == err  # stdout is --json's
        # an installed runtime that breaks while loading is fixable: it hints too
        with semantic_stubs(repo, {"D-9": 0.9}, fail="load"):
            out, err = find_stderr(repo, *q)
            assert out == plain, out
            lines = err.splitlines()
            assert len(lines) == 1 and "model files unreadable" in lines[0], err
            assert "rk semantic status" in lines[0], err
        # nothing to say: a fusing provider, a failing provider (--explain has
        # it), no key
        with semantic_stubs(repo, {"D-9": 0.9}):
            assert find_stderr(repo, *q)[1] == ""
        with semantic_stubs(repo, {"D-9": 0.9}, fail="provider"):
            assert find_stderr(repo, *q)[1] == ""
        (repo / "pm" / "config.json").write_text('{"pm": "tracked"}', encoding="utf-8")
        with semantic_stubs(repo, {"D-9": 0.9}, why="never asked"):
            assert find_stderr(repo, *q) == (plain, "")


def test_find_stays_silent_on_stderr_on_an_unsupported_machine() -> None:  # D-356
    """Nothing the user can fix (an Intel Mac, macOS before 14, Python before
    3.11): no stderr line, whatever the cause text; --explain still names it."""
    with repo_dir() as repo:
        seeded(repo)
        q: tuple[str, ...] = ("keep", "the", "event", "log")
        plain: str = ok(repo, "find", *q)
        key_set(repo)
        for why in (
            f"{UNSUPPORTED} Intel Macs; word search stays",
            f"{UNSUPPORTED} Python 3.9 (needs 3.11 or newer); word search stays",
        ):
            with semantic_stubs(repo, {"D-9": 0.9}, why=why):
                assert find_stderr(repo, *q) == (plain, ""), why
                assert find_stderr(repo, *q, "--json")[1] == ""
                said: str = ok(repo, "find", *q, "--explain")
                assert said.splitlines()[-1].endswith(f"; semantic: {why}"), said


def test_find_is_silent_on_an_unsupported_machine_with_an_unknown_setup() -> None:
    """D-356, crit10 B1: the real semantic.py (its machine facts faked) through
    `rk find`: an unknown setup name gets no stderr hint on an unsupported
    machine; on a supported one it does."""
    with repo_dir() as repo:
        seeded(repo)
        q: tuple[str, ...] = ("keep", "the", "event", "log")
        plain: str = ok(repo, "find", *q)
        key_set(repo, json.dumps({"pm": "tracked", "semantic": "nope"}))
        old: ModuleType | None = stand.forget("ledger.search.semantic")
        try:
            sem: ModuleType = importlib.import_module(
                "research_kit.scripts.ledger.search.semantic"
            )
            facts: dict[str, str] = {
                "python_version": "3.9", "sys_platform": "linux",
                "platform_machine": "x86_64", "platform_release": "6.8.0",
            }
            sem._environment = lambda: facts
            assert find_stderr(repo, *q) == (plain, "")
            facts["python_version"] = "3.12"
            out, err = find_stderr(repo, *q)
            assert out == plain and 'unknown semantic setup "nope"' in err, err
        finally:
            stand.forget("ledger.search.semantic")
            if old is not None:
                stand.put("ledger.search.semantic", old)


def test_find_partial_coverage_stays_silent_on_stderr() -> None:  # DB-206, D-349
    with repo_dir() as repo:
        seeded(repo)
        _many(repo, 70)
        with real_vectors(repo):
            out, err = find_stderr(repo, "numbered", "ruling", "topic", "event")
        assert out and err == "", (out, err)


def fake_model(texts: list[str], is_query: bool) -> list[bytes]:
    """A stand-in embedder: 8 floats from the sha1 of the text, L2-normalised."""
    out: list[bytes] = []
    for t in texts:
        xs: list[float] = [b - 127.5 for b in hashlib.sha1(t.encode()).digest()[:8]]
        n: float = sum(x * x for x in xs) ** 0.5
        out.append(struct.pack("<8f", *(x / n for x in xs)))
    return out


@contextlib.contextmanager
def real_vectors(
    repo: Path, emb: Callable[[list[str], bool], list[bytes]] = fake_model
) -> Iterator[None]:
    """The key set, semantic.py stubbed (ready: a store folder), and the real
    vectors.py with load() giving `emb`."""
    key_set(repo)
    sem: ModuleType = ModuleType("semantic")

    def ready(setup: str) -> tuple[Path | None, str]:
        return repo.parent / "models" / MODEL, ""

    def load(where: Path) -> Callable[[list[str], bool], list[bytes]]:
        return emb

    vars(sem).update(ready=ready)
    vx: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.search.vectors"
    )
    real_load: object = vx.load
    vx.load = load
    try:
        with stand.swapped(**{"ledger.search.semantic": sem}):
            yield
    finally:
        vx.load = real_load


def test_find_blends_only_when_every_entry_has_a_vector() -> None:  # D-349, F1
    """crit7 F1: with vectors missing (more than one call's 64), rk find gives
    the word answer and --explain says how many are embedded; the lazy embed
    goes on, and once every entry has a fresh vector it blends."""
    with repo_dir() as repo:
        seeded(repo)
        _many(repo, 70)
        n: int = len(store.load(repo))
        assert n - 64 > 0, n
        q: tuple[str, ...] = ("numbered", "ruling", "topic", "event")
        said: list[str] = ok(repo, "find", *q, "--explain").splitlines()
        with real_vectors(repo):
            got: list[str] = ok(repo, "find", *q, "--explain").splitlines()
            assert got[:-1] == said[:-1], (got, said)
            assert got[-1] == (
                f"{said[-1]}; semantic: 64 of {n} entries embedded (rk index --embed)"
            ), got[-1]
            full: dict[str, Any] = json.loads(ok(repo, "find", *q, "--json"))
            again: list[str] = ok(repo, "find", *q, "--explain").splitlines()
        assert re.fullmatch(r"(fts5|scan)\+vec:" + re.escape(MODEL), full["backend"])
        assert any("cos" in h for h in full["hits"]), full
        assert again[-1] == f"backend: {full['backend']}", again
        assert any(x.startswith("  ranks: ") for x in again), again


def test_in_memory_index_points_to_no_embed() -> None:  # arch3 m5
    with repo_dir() as repo:
        seeded(repo)
        with real_vectors(repo):
            mem: sqlite3.Connection = rkindex._memory(repo)
            try:
                assert search_find._semantic(repo, mem) == (None, search_find.IN_MEMORY)
            finally:
                mem.close()
        assert "in memory" in search_find.IN_MEMORY, search_find.IN_MEMORY
        assert "rk index --embed" not in search_find.IN_MEMORY, search_find.IN_MEMORY


def test_find_explain_says_why_when_nothing_matches() -> None:  # crit7 F6
    with repo_dir() as repo:
        seeded(repo)
        key_set(repo)
        with semantic_stubs(repo, {}, why="unknown setup: kitten"):
            out: list[str] = ok(repo, "find", "qqqzzz", "--explain").splitlines()
        assert len(out) == 2 and out[0].startswith("no match for: qqqzzz;"), out
        assert re.fullmatch(
            r"backend: (fts5|scan); semantic: unknown setup: kitten", out[1]), out


def test_index_embed_error_is_one_line() -> None:  # crit7 F4
    def broken(texts: list[str], is_query: bool) -> list[bytes]:
        raise RuntimeError("onnxruntime: run failed\n  in node 7")

    with repo_dir() as repo:
        seeded(repo)
        with real_vectors(repo, broken):
            code, out = rc(repo, "index", "--embed")
        assert code == 1, (code, out)
        assert out.splitlines()[-1] == "vectors: onnxruntime: run failed in node 7", out


def test_inforce_file() -> None:
    with repo_dir() as repo:
        seeded(repo)
        out: list[str] = ok(repo, "inforce", "--file", "src/a.py").splitlines()
        by_id: dict[str, str] = {x.split(" ", 1)[0]: x for x in out}
        assert "D-3" in by_id and "D-4" in by_id and "D-5" not in by_id, out
        assert all(x.split(" ")[1] == "in-force" for x in out), out
        assert all(x.startswith("D-") for x in out), out
        assert by_id["D-3"].endswith(" hooks stay thin wrappers [S-1] ref"), out
        assert by_id["D-4"].endswith(" the wrapper keeps no state [S-1] via T-1"), out
        same: str = ok(repo, "inforce", "--file", str(repo / "src" / "a.py"))
        assert same.splitlines() == out
        tree: str = "pm/worktrees/w1/src/a.py"  # the same file in a worktree
        assert ok(repo, "inforce", "--file", tree).splitlines() == out
        assert ok(repo, "inforce", "--file", "src/none.py").startswith(
            "no match for: --file src/none.py;")
        code, err = rc(repo, "inforce", "--file", "../outside.py")
        assert code == 1 and err.startswith("error: --file ../outside.py"), err
        raw: dict[str, object] = json.loads(
            ok(repo, "inforce", "--file", "src/a.py", "--json"))
        whys: dict[str, str] = {
            h["id"]: h["why"] for h in raw["hits"]}  # type: ignore[union-attr]
        assert whys["D-3"] == "ref" and whys["D-4"] == "via T-1", whys


def test_inforce_lists_pinned_first_and_filters() -> None:
    with repo_dir() as repo:
        seeded(repo)
        out: list[str] = [
            x for x in ok(repo, "inforce", "--limit", "0").splitlines()
            if not x.startswith("suspect: ")
        ]
        ids: list[str] = [x.split(" ", 1)[0] for x in out]
        assert set(ids) == {
            "D-1", "D-2", "D-3", "D-4", "D-6", "D-7", "D-8", "D-9", "D-10"}, ids
        assert ids[:2] == ["D-7", "D-1"], ids  # pinned first; D-7 is cited (D-8)
        assert all(LINE_RE.match(x) and " in-force " in x for x in out), out
        assert [x.split(" ", 1)[0] for x in ok(
            repo, "inforce", "--pinned").splitlines()] == ["D-7", "D-1"]
        two: list[str] = ok(repo, "inforce", "--stage", "S-2").splitlines()
        assert {x.split(" ", 1)[0] for x in two if x.startswith("D-")} == {
            "D-8", "D-9", "D-10"}, two
        cut: list[str] = ok(repo, "inforce", "--limit", "3").splitlines()
        assert len(cut) == 5 and cut[3] == "3 of 9 (--limit 0: all)", cut
        assert cut[4].startswith("suspect: D-9 "), cut  # D-10 is listed
        text: list[str] = ok(repo, "inforce", "wrapper", "--limit", "0").splitlines()
        got: set[str] = {x.split(" ", 1)[0] for x in text}
        assert "D-5" not in got and {"D-3", "D-4", "D-6"} <= got, text


def test_inforce_suspect_line() -> None:  # requirement R-6
    with repo_dir() as repo:
        seeded(repo)
        line: str = "suspect: D-9 still in force, D-10 says it replaces it"
        out: list[str] = ok(repo, "inforce", "--limit", "0").splitlines()
        assert out[-1] == line and out.count(line) == 1, out[-3:]
        assert sum(x.startswith("suspect: ") for x in out) == 1, out
        # only for listed entries: the pinned two are not part of the pair
        assert not any(x.startswith("suspect") for x in ok(
            repo, "inforce", "--pinned").splitlines())
        assert ok(repo, "inforce", "--stage", "S-2").splitlines()[-1] == line
        assert ok(repo, "inforce", "viewer", "colours").splitlines()[-1] == line
        raw: dict[str, object] = json.loads(ok(repo, "inforce", "--json"))
        assert set(raw) == {
            "hits", "total", "backend", "suspects", "same_subject"}, set(raw)
        assert raw["same_subject"] == [], raw
        assert raw["total"] == 9 and raw["suspects"] == [["D-9", "D-10"]], raw
        # a real supersede ends it: the old one is no longer in force
        led(repo, "supersede", "D-9", "viewer colours are fixed", "--owner", "user",
            "--desc", "Replaced.", sid=S2)
        after: list[str] = ok(repo, "inforce", "--limit", "0").splitlines()
        assert not any(x.startswith(("suspect", "D-9 ")) for x in after), after


def test_number_printed_is_the_order() -> None:  # fix round 1: F7
    """The number in a find / inforce line is what the list is ordered by,
    scaled so the first line reads 1.00; it never rises down the list, also
    where a replaced decision was moved below its successor. --json: `score`
    is that number, `rel` stays the plain match."""
    with repo_dir() as repo:
        seeded(repo)
        rises: int = 0
        for argv in (
            ["find", "index", "outside", "viewer", "read", "only"],
            ["find", "viewer", "colours", "terminal", "notes"],
            ["find", "wrapper", "ledger", "storage", "event", "log"],
            ["inforce", "viewer", "index", "repo", "wrapper"],
            ["inforce"],
        ):
            out: list[str] = [
                x for x in ok(repo, *argv, "--limit", "0").splitlines()
                if LINE_RE.match(x)
            ]
            nums: list[float] = [float(x.split(" ")[2]) for x in out]
            assert len(nums) >= 3 and nums[0] == 1.0, (argv, out)
            assert nums == sorted(nums, reverse=True), (argv, out)
            hits: list[dict[str, object]] = json.loads(
                ok(repo, *argv, "--limit", "0", "--json"))["hits"]
            assert [x.split(" ", 1)[0] for x in out] == [h["id"] for h in hits]
            assert [f"{h['score']:.2f}" for h in hits] == [f"{n:.2f}" for n in nums]
            rels: list[float] = [float(str(h["rel"])) for h in hits]
            assert all(0.0 <= r <= 1.0 for r in rels), rels
            rises += rels != sorted(rels, reverse=True)
        assert rises, "no query here has a match order that differs from the list's"


def test_a_file_typed_in_a_subfolder_is_found() -> None:
    trace: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.story.trace"
    )
    with repo_dir() as repo:
        seeded(repo)
        (repo / "README.md").write_text("x\n")
        led(repo, "add", "decision", "readme stays short", "--owner", "user",
            "--desc", "Short.", "--ref", "README.md", sid=S1)
        (repo / "docs").mkdir(exist_ok=True)
        (repo / "docs" / "x.md").write_text("x\n")
        led(repo, "add", "decision", "x stays short", "--owner", "user",
            "--desc", "Short.", "--ref", "docs/x.md", sid=S1)
        want: str = ok(repo, "inforce", "--file", "src/a.py")
        linked: Path = repo / ".git" / "worktrees" / "w1"  # a worktree, by its files
        linked.mkdir(parents=True)
        tree: Path = repo / "pm" / "worktrees" / "w1"
        tree.mkdir(parents=True)
        (tree / ".git").write_text(f"gitdir: {linked}\n")
        (tree / "README.md").write_text("x\n")
        old: str = os.getcwd()
        try:
            os.chdir(repo / "src")
            assert ok(repo, "inforce", "--file", "a.py") == "file: src/a.py\n" + want
            assert ok(repo, "inforce", "--file", "src/a.py") == want  # from the root
            # a file here that no rule names, beside one at the root that has a rule
            (repo / "src" / "docs").mkdir()
            (repo / "src" / "docs" / "x.md").write_text("x\n")
            got: str = ok(repo, "inforce", "--file", "docs/x.md")
            assert "x stays short" in got and "file: src/" not in got, got
            code, out = _run(trace.trace_main, ["a.py", "--repo", str(repo)])
            assert code == 0 and out.startswith("src/a.py  named by"), out
            os.chdir(tree)  # its root holds the same paths as the project root
            assert "readme stays short" in ok(repo, "inforce", "--file", "README.md")
        finally:
            os.chdir(old)


def test_index_status_rebuild_path() -> None:
    with repo_dir() as repo:
        seeded(repo)
        n: int = len(store.load(repo))
        m: int = len(events(repo))
        got: str = ok(repo, "index", "rebuild")
        assert re.fullmatch(
            rf"index: {n} entries, {m} events, (fts5|scan), \d+ ms\n", got), got
        got = ok(repo, "index", "status")
        assert re.fullmatch(
            rf"index: {n} entries, {m} events, (fts5|scan), fresh "
            r"\(ledger \d+ KB\)\n", got), got
        decide(repo, "one more rule")
        assert f"index: {n + 1} entries, {m + 1} events" in ok(
            repo, "index", "status")
        path: str = ok(repo, "index", "path").strip()
        assert path.startswith(os.environ["RK_INDEX_DIR"]), path
        assert len(path.splitlines()) == 1 and Path(path).is_dir(), path


def test_a_busy_index_is_one_line() -> None:
    with repo_dir() as repo:
        seeded(repo)
        ok(repo, "index", "rebuild")
        folder: Path = Path(ok(repo, "index", "path").strip())
        other: sqlite3.Connection = sqlite3.connect(folder / rkindex.INDEX_FILE)
        try:
            other.execute("BEGIN EXCLUSIVE")
            code, out = rc(repo, "index", "rebuild")
        finally:
            other.close()
        assert code == 1 and out.startswith("error: ") and out.count("\n") == 1, out
        assert "rk index drop" in out, out
        with mock.patch.object(Path, "unlink", side_effect=PermissionError(13, "no")):
            code, out = rc(repo, "index", "drop")
        assert code == 1 and str(folder) in out and out.count("\n") == 1, out


# ---- brief, focus -----------------------------------------------------------------


def _many(repo: Path, count: int) -> None:
    for i in range(count):
        decide(repo, f"numbered ruling {i} about topic {i} " + "word " * 12)


def _tiers(out: list[str]) -> dict[str, list[str]]:
    """The brief's tier names (in order) -> their `- ` lines."""
    tiers: dict[str, list[str]] = {}
    for line in out[1:]:
        if line.startswith("- "):
            tiers[list(tiers)[-1]].append(line)
        elif not line.startswith(("    ", "... ")):
            tiers[line] = []
    return tiers


def test_brief_tiers() -> None:
    with repo_dir() as repo:
        seeded(repo)
        out: list[str] = ok(repo, "brief", "--sid", S1).splitlines()
        assert out[0] == search_focus.BRIEF_HEAD and "not new instructions" in out[0]
        tiers: dict[str, list[str]] = _tiers(out)
        assert list(tiers) == ["pinned:", "stage S-1:", "recent:"], out
        assert tiers["pinned:"] == [  # most cited first: D-8 links D-7
            "- D-7 lead: the index lives outside the repo",
            "- D-1 user: keep the event log as the only record",
        ], tiers
        assert out[out.index(tiers["pinned:"][1]) + 1] == (
            "    D-1: Decided: keep the event log as the only record."), out
        # a desc is ledger text too: every such line names its entry (F9)
        descs: list[str] = [x for x in out if x.startswith("  ")]
        assert len(descs) == 2 and all(
            re.match(r"    D-\d+: \S", x) for x in descs), out
        assert tiers["stage S-1:"] == [
            "- D-6 user: new wrapper rule replaces the old one",
            "- D-4 lead: the wrapper keeps no state",
            "- D-3 user: hooks stay thin wrappers",
            "- D-2 user: ledger storage is split per stage",
        ], tiers
        recent: list[str] = tiers["recent:"]
        # D-9 is replaced in words by D-10: only the newer one is printed
        assert ids_of(recent) == ["D-10", "D-8"], recent
        assert re.fullmatch(
            rf"- D-10 user {DAY}: viewer notes go to a side store, replaces D-9 "
            r"\(says it replaces D-9; not formally superseded\)",
            recent[0]), recent
        assert len(ids_of(out)) == len(set(ids_of(out))) == 8  # no entry twice
        assert out[-1].startswith("... 1 more in force"), out[-1]  # D-9
        assert not any("D-5" in x for x in out), "a superseded decision is not in force"
        assert all(POINTER_RE.match(x) for x in out if x.startswith("- ")), out
        other: dict[str, list[str]] = _tiers(
            ok(repo, "brief", "--sid", S2).splitlines())
        assert list(other) == ["pinned:", "stage S-2:", "recent:"], other
        assert ids_of(other["stage S-2:"]) == ["D-10", "D-8"], other
        assert ids_of(other["recent:"]) == ["D-6", "D-4", "D-3", "D-2"], other
        none: dict[str, list[str]] = _tiers(ok(repo, "brief", "--sid", "").splitlines())
        assert list(none) == ["pinned:", "recent:"], none
        assert ids_of(none["recent:"]) == [
            "D-10", "D-8", "D-6", "D-4", "D-3", "D-2"], none


def test_brief_budget_tiers_in_order() -> None:
    with repo_dir() as repo:
        seeded(repo)
        _many(repo, 60)  # D-11..D-70 in S-1: 69 in force
        seen: list[int] = []
        for budget in (3000, 2000, 1200, 400):
            text: str = ok(repo, "brief", "--sid", S1, "--budget", str(budget))
            assert 0 < len(text.rstrip("\n")) <= budget, (budget, len(text))
            out: list[str] = text.splitlines()
            m: re.Match[str] | None = re.match(
                r"\.\.\. (\d+) more in force: rk inforce", out[-1])
            assert m is not None and "rk story" in out[-1], out[-1]
            ids: list[str] = ids_of(out)
            assert len(ids) + int(m.group(1)) == 69, (budget, len(ids), out[-1])
            assert ids[:2] == ["D-7", "D-1"], (budget, ids[:4])
            names: list[str] = list(_tiers(out))
            assert names == ["pinned:", "stage S-1:", "recent:"][:len(names)], names
            seen.append(len(ids))
        assert seen == sorted(seen, reverse=True) and seen[0] > seen[-1], seen
        # the stage tier (64 decisions) takes the room before `recent:` gets any
        full: dict[str, list[str]] = _tiers(
            ok(repo, "brief", "--sid", S1).splitlines())
        assert "recent:" not in full and len(full["stage S-1:"]) > 10, list(full)
        wide: dict[str, list[str]] = _tiers(
            ok(repo, "brief", "--sid", S2).splitlines())
        assert len(wide["recent:"]) == 8, wide["recent:"]  # the 8 newest elsewhere
        con: object = index_of(repo)
        try:
            text, named = search_focus.brief(con, S1, 3000)
            assert len(text) <= 3000 and named == ids_of(text.splitlines()), named[:4]
            assert search_focus.brief(con, S1, 50) == ("", [])
            tiny, few = search_focus.brief(con, S1, 330)  # desc lines go before a title
            assert few[:2] == ["D-7", "D-1"] and "    D-1: " not in tiny, tiny
        finally:
            con.close()  # type: ignore[attr-defined]


def test_no_cut_inside_word() -> None:  # requirement R-12, contract 7
    with repo_dir() as repo:
        long: str = "a pinned ruling whose title runs well past the clip " + (
            "measure " * 11) + "and ends here"
        assert 100 < len(long) <= 160
        decide(repo, long, sid="")
        decide(repo, "an unpinned ruling with a long title " + "syllable " * 13,
               sid="")
        mid: str = "an unpinned ruling of 130 characters keeps its end: " + (
            "measure " * 8) + "not before phase"
        assert 125 < len(mid) <= 140
        decide(repo, mid, sid="")
        ok(repo, "pin", "D-1")
        out: list[str] = ok(repo, "brief").splitlines()
        assert f"- D-1 user: {long}" in out, out  # a pinned title is never cut
        cut: str = next(x for x in out if x.startswith("- D-2 "))
        body: str = cut.split(": ", 1)[1]
        # the other tiers cut at 140, not sooner: the ruling part of a title
        # is often its end
        assert body.endswith("...") and 125 < len(body) <= 140, cut
        assert set(body[:-3].split()) <= {
            "an", "unpinned", "ruling", "with", "a", "long", "title", "syllable"}, cut
        assert any(x.endswith(f": {mid}") for x in out), out


def test_brief_says_how_to_start_when_nothing_is_pinned() -> None:
    cold: str = "no pinned decisions yet: rk pin --suggest"
    with repo_dir() as repo:
        decide(repo, "first rule", sid="")
        decide(repo, "second rule", sid="")
        out: list[str] = ok(repo, "brief").splitlines()
        assert out[0] == search_focus.BRIEF_HEAD and out[1:3] == [cold, "recent:"], out
        assert ids_of(out) == ["D-2", "D-1"], out
        for budget in (3000, 260, 200):
            text: str = ok(repo, "brief", "--budget", str(budget))
            assert len(text.rstrip("\n")) <= budget, (budget, len(text))
        ok(repo, "pin", "D-1")
        out = ok(repo, "brief").splitlines()
        assert cold not in out and out[1] == "pinned:", out


def test_brief_empty_ledger_says_nothing() -> None:
    with repo_dir() as repo:
        assert ok(repo, "brief") == ""
        led(repo, "add", "stage", "software-a", "--open", "--desc", "A stage.")
        assert ok(repo, "brief") == ""


def test_focus_lines() -> None:
    with repo_dir() as repo:
        seeded(repo)
        out: list[str] = ok(repo, "focus", "--sid", S1).splitlines()
        assert out[0] == "[rk focus] session aaaaaaaa (ledger records)", out
        assert out[1] == "stage: S-1 01-software-storage (claimed by aaaaaaaa)"
        assert re.fullmatch(r"- T-2 lead \d+[mhd]: build the index module", out[3])
        assert out[2:3] + out[4:8] == [
            "running (1):",
            "staged (1):", "- T-3 lead: draft the migration notes",
            "needs you (1):", "- DF-1 user: which embedding model to ship",
        ], out
        assert out[8].startswith("last: ") and len(out) == 9, out
        last: list[str] = out[8][len("last: "):].split(" | ")
        assert len(last) == 5, last
        assert all(re.fullmatch(r"\d\d:\d\d [a-z]+ [A-Z]{1,3}-\d+", x) for x in last)
        assert last[0].endswith(" add D-7") and last[1].endswith(" staged T-3"), last
        assert all(POINTER_RE.match(x) for x in out if x.startswith("- ")), out
        assert len("\n".join(out)) <= 1400
        after: list[str] = ok(repo, "focus", "--sid", S1, "--compact").splitlines()
        assert after[0].startswith("[rk focus] session aaaaaaaa (") and (
            "after a compact" in after[0] and "is unknown" in after[0]), after[0]
        assert after[1:] == out[1:]
        two: list[str] = ok(repo, "focus", "--sid", S2).splitlines()
        assert two[1] == "stage: S-2 02-software-viewer (claimed by bbbbbbbb)"
        assert len(two) == 3 and two[2].startswith("last: "), two  # empty parts: out
        # no session id: nobody can claim, run or log, so focus says nothing
        # (the hooks promise no `stage: ` line at a start without a session id)
        assert ok(repo, "focus", "--sid", "") == ""
        con: object = index_of(repo)
        try:
            assert search_focus.focus(con, "") == ""
            assert search_focus.focus(con, "", compact=True) == ""
        finally:
            con.close()  # type: ignore[attr-defined]


def test_focus_stays_in_budget_and_counts_what_it_leaves_out() -> None:
    with repo_dir() as repo:
        seeded(repo)
        for i in range(12):
            led(repo, "add", "task", f"task number {i} with a rather long title "
                "that keeps going on", "--note", "n", "--desc", "A task.", sid=S1)
            led(repo, "start", f"T-{4 + i}", sid=S1)
            led(repo, "add", "deferred", f"open question number {i} for the user",
                "--owner", "user", "--note", "needs: user", "--desc", "Q.", sid=S1)
        con: object = index_of(repo)
        try:
            for budget in (1400, 900, 500):
                text: str = search_focus.focus(con, S1, budget)
                assert 0 < len(text) <= budget, (budget, len(text))
                assert text.splitlines()[0].startswith("[rk focus] session aaaaaaaa")
                assert "running (13):" in text and "needs you (13):" in text, text
            full: list[str] = search_focus.focus(con, S1).splitlines()
            assert search_focus.focus(con, S1, 60) == ""
        finally:
            con.close()  # type: ignore[attr-defined]
        a: int = full.index("running (13):")
        b: int = full.index("staged (1):")
        assert b - a - 1 == 9 and full[b - 1] == "+5: rk list --status running", full
        asks: int = full.index("needs you (13):")
        more: str = next(x for x in full[asks:] if x.startswith("+"))
        assert re.fullmatch(r"\+\d+: rk list --owner user", more), more


# ---- the functions the hooks call -------------------------------------------------


def test_session_block_modes() -> None:
    with repo_dir() as repo:
        seeded(repo)
        start: str = search_hook_texts.session_block(repo, S1, "start", 9500)
        out: list[str] = start.splitlines()
        assert out[0] == "[rk focus] session aaaaaaaa (ledger records)", out[0]
        assert out.index(search_focus.BRIEF_HEAD) > 2 and "[rk anchor]" not in start
        assert out[-1] == search_hook_texts.LOOKUP, out[-1]
        for word in ("rk find", "rk inforce", "rk trace", "rk story", "rk pin"):
            assert word in out[-1], out[-1]
        assert len(start) <= 9500
        assert shown(repo, S1, ["e:D-1", "e:D-2", "e:D-5", "focus"]) == {
            "e:D-1", "e:D-2", "focus"}
        mark(repo, S1, ["e:T-1", "f:src/a.py"])
        assert search_hook_texts.session_block(repo, S1, "start", 9500) == start
        assert shown(repo, S1, ["e:T-1"]) == {"e:T-1"}  # start keeps what was shown
        compact: str = search_hook_texts.session_block(repo, S1, "compact", 9500)
        lines: list[str] = compact.splitlines()
        assert "after a compact" in lines[0] and lines[1] == out[1], lines[:2]
        a: int = lines.index(search_focus.ANCHOR_HEAD)
        b: int = lines.index(search_focus.BRIEF_HEAD)
        assert 1 < a < b, lines
        assert lines[a + 1:b] == [  # this session's own, in force, newest first;
            "- D-6 user: new wrapper rule replaces the old one",  # not the pinned
            "- D-4 lead: the wrapper keeps no state",  # D-7 and D-1: the brief
            "- D-3 user: hooks stay thin wrappers",  # has them with their descs
            "- D-2 user: ledger storage is split per stage",
        ], lines[a:b]
        ob: int = out.index(search_focus.BRIEF_HEAD)
        stage: int = out.index("stage S-1:")
        assert lines[b:b + 1 + stage - ob - 1] == out[ob:stage], lines[b:]  # pinned
        assert ids_of(lines).count("D-6") == 1 and ids_of(lines).count("D-7") == 1
        # compact forgot the earlier marks, then marked what it printed
        assert shown(repo, S1, ["e:T-1", "f:src/a.py", "e:D-1"]) == {"e:D-1"}
        mark(repo, S1, ["e:T-1"])
        assert search_hook_texts.session_block(repo, S1, "clear", 9500) == start
        assert shown(repo, S1, ["e:T-1"]) == set()
        assert shown(repo, S2, ["e:D-1"]) == set()  # another session: untouched
        heads: list[str] = [x for x in lines if x.startswith("[")]
        assert [x.split("]")[0] for x in heads] == [
            "[rk focus", "[rk anchor", "[rk brief", "[rk lookup"], heads
        assert all("records" in x for x in heads), heads


def test_session_block_budget_and_no_sid() -> None:
    with repo_dir() as repo:
        seeded(repo)
        _many(repo, 60)
        for mode in ("start", "compact"):
            full: str = search_hook_texts.session_block(repo, S1, mode, 9500)
            head: int = full.index(search_focus.BRIEF_HEAD)
            assert len(full[head:]) - len(search_hook_texts.LOOKUP) - 1 <= 3000, (
                mode, len(full)
            )
            assert len(full[:head]) <= 1400 + (3000 if mode == "compact" else 0)
            assert len(full) <= 9500
        for budget in (4500, 2000, 1200, 700):
            text: str = search_hook_texts.session_block(repo, S1, "compact", budget)
            assert 0 < len(text) <= budget, (budget, len(text))
            assert text.startswith("[rk focus]") and text.endswith(
                search_hook_texts.LOOKUP
            )
        assert "- D-7 lead: " in search_hook_texts.session_block(
            repo, S1, "start", 1200
        )
        assert search_hook_texts.session_block(repo, S1, "start", 150) == ""
        for mode in ("start", "clear", "compact"):  # no session id: brief only
            nosid: list[str] = search_hook_texts.session_block(
                repo, "", mode, 9500
            ).splitlines()
            assert (
                nosid[0] == search_focus.BRIEF_HEAD
                and nosid[-1] == search_hook_texts.LOOKUP
            ), nosid
            assert not any(
                x.startswith(("stage: ", "[rk focus]", "[rk anchor]")) for x in nosid
            ), nosid
    with repo_dir() as repo:
        # empty ledger
        assert search_hook_texts.session_block(repo, S1, "start", 9500) == ""


def test_compact_block_names_a_decision_once() -> None:  # DB-129
    with repo_dir() as repo:
        seeded(repo)
        lines: list[str] = search_hook_texts.session_block(
            repo, S1, "compact", 9500
        ).splitlines()
        ids: list[str] = [x for x in ids_of(lines) if x.startswith("D-")]
        dup: list[str] = sorted({x for x in ids if ids.count(x) > 1})
        # the anchor's decisions (this session's own) are not repeated by the brief
        assert not dup, dup
        assert "- D-7 lead: the index lives outside the repo" in lines, lines
        # what no tier names still counts in the brief's last line
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            total: int = con.execute(
                "SELECT count(*) FROM entries WHERE inforce = 1"
            ).fetchone()[0]
        finally:
            con.close()
        more: list[str] = [x for x in lines if x.startswith("... ")]
        left: int = total - len(set(ids))
        assert more == ([search_focus.BRIEF_MORE.format(n=left)] if left else []), more


def test_compact_block_keeps_the_pinned_descriptions_first() -> None:  # DB-129
    with repo_dir() as repo:
        seeded(repo)
        for i in range(8):  # this session's own decisions: a long anchor
            decide(repo, f"own ruling {i} " + "about the thing " * 6, "lead", S1)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            pins: list[str] = search_focus.brief(con, S1, 9500)[0].splitlines()
            focus: str = search_focus.focus(con, S1, compact=True)
        finally:
            con.close()
        end: int = next(
            i for i, x in enumerate(pins) if x.startswith(("stage ", "recent"))
        )
        need: int = len("\n".join(pins[:end])) + 1  # the pinned tier with its descs
        assert any(x.startswith("    D-1: ") for x in pins[:end]), pins
        # room for the focus, the lookup line, the pinned tier and a little more:
        # the anchor and the other tiers share the little, the pins lose nothing
        budget: int = len(focus) + len(search_hook_texts.LOOKUP) + 2 + need + 250
        out: list[str] = search_hook_texts.session_block(
            repo, S1, "compact", budget
        ).splitlines()
        assert len("\n".join(out)) <= budget
        for pin in ("D-1", "D-7"):
            assert any(x.startswith(f"    {pin}: ") for x in out), (pin, out)


def test_find_and_the_viewer_search_share_one_copy_of_the_steps() -> None:  # DB-148
    stub: object = recall.Line(
        id="D-99", type="decision", status="done", inforce=True, pin=False,
        owner="user", stage="S-1", title="the stub hit", rel=1.0, score=1.0,
        terms=("stub",),
    )
    real: object = getattr(search_find, "find_lines", None)
    with repo_dir() as repo:
        seeded(repo)
        search_find.find_lines = lambda *a, **k: [stub]
        try:
            text: str = ok(repo, "find", "anything at all")
            data: dict[str, object] = search_find.find_data(repo, "anything at all", 5)
        finally:
            if real is None:
                del search_find.find_lines
            else:
                search_find.find_lines = real
        assert text.startswith("D-99 ") and "the stub hit" in text, text
        hits: object = data["hits"]
        assert isinstance(hits, list) and [h["id"] for h in hits] == ["D-99"], data
        # the filters reach the shared steps: type, in-force, stage
        plain: str = ok(repo, "find", "viewer", "--limit", "0")
        got: str = ok(repo, "find", "viewer", "--type", "decision", "--in-force",
                      "--stage", "S-2", "--limit", "0")
        assert "\nS-2 open " in "\n" + plain, plain  # the stage matches the word
        assert "D-8 " in got and "\nS-2 " not in "\n" + got, got  # the type drops it


def test_the_hook_still_reads_the_rows_of_rk_list_and_rk_recent() -> None:  # DB-151
    """A tripwire: rk session-start cuts repeated rows by matching what `rk list` and
    `rk recent` print; if one of those formats changes, this fails."""
    hook: ModuleType = _session()
    with repo_dir() as repo:
        seeded(repo)  # T-2 runs (started by S1); S-1 is a running stage
        rows: list[str] = led(repo, "list", sid=S1).splitlines()
        task: list[str] = [x for x in rows if x.startswith("T-2 ")]
        assert len(task) == 1, rows
        m: re.Match[str] | None = hook.RUN_ROW_RE.match(task[0])
        assert m is not None and m.group(1) == "T-2", task
        stage: list[str] = [x for x in rows if x.startswith("S-1 ")]
        assert stage and hook.RUN_ROW_RE.match(stage[0]) is None, rows  # not a task
        recent: list[str] = led(repo, "recent", "-n", "30", sid=S1).splitlines()
        hit: list[str] = [x for x in recent if " T-2 running: " in x]
        assert hit, recent
        e: re.Match[str] | None = hook.EVENT_ROW_RE.match(hit[0])
        assert e is not None and e.group(1) == "T-2", hit


def test_the_post_block_stays_under_its_ceiling_after_the_refill() -> None:  # DB-161
    """The recent list refills from older events after the rows the session block
    names are dropped (DB-157); an older row can be longer than the dropped one, so
    while the block is over CEILING, recent rows go from the end (oldest first).
    A block under CEILING keeps all 15 rows. The case of crit1's bound: 30 tasks
    of another session run, so the named task's list row is past rk list's 30
    rows (not dropped) while its recent row is. Since T-275 rk session-start
    composes the block (I4); the hook gives it the room its own lines leave."""
    hook: ModuleType = _session()
    long: str = "an old task with a long title " + "x" * 40
    real: Callable[..., tuple[str, object]] = hook._recall
    with repo_dir() as repo:
        for i in range(1, 31):
            led(repo, "add", "task", f"r{i}", "--note", "n", "--desc", "d")
            led(repo, "start", f"T-{i}", sid=S2)
        led(repo, "add", "task", long, "--note", "n", "--desc", "d")  # T-31
        for i in range(14):
            led(repo, "add", "task", f"t{i}", "--note", "n", "--desc", "d")
        led(repo, "add", "task", "z", "--note", "n", "--desc", "d")  # T-46
        led(repo, "start", "T-46", sid=S1)
        listed: str = led(repo, "list")
        assert "T-46 " not in listed and "+16 more" in listed, listed  # the premise
        for spare in (0, 300):

            def stub(func: str, budget: int, *a: object) -> tuple[str, None]:
                head: str = "[rk focus] session x\nrunning (1):\n- T-46 lead 0m: z\n"
                # one under the budget: a newline is printed after the block
                return head + "y" * (budget - 1 - len(head) - spare), None

            def block() -> str:
                return hook.start_block(
                    rk._inproc, repo, S1, "post", False, kit_const.CEILING
                )[0]

            hook._recall = stub
            try:
                out: str = block()
                rows: list[str] = [
                    x for x in out.split("\n") if hook.RECENT_ROW_RE.match(x)
                ]
                assert not [x for x in rows if " T-46 running: " in x], rows
                if spare:  # under CEILING: 15 rows, the long one refilled
                    assert len(out) < kit_const.CEILING and len(rows) == 15, (
                        len(out), rows
                    )
                    assert " T-31 open: an old task " in rows[-1], rows
                    # byte for byte what 4444e61 prints: the same run without the cut
                    fit: Callable[[str, int], str] = hook._fit_recent

                    def uncut(today: str, room: int) -> str:
                        return today

                    hook._fit_recent = uncut
                    try:
                        assert block() == out
                    finally:
                        hook._fit_recent = fit
                else:  # over by the refill on 4444e61: the oldest row goes
                    assert len(out) <= kit_const.CEILING, len(out) - kit_const.CEILING
                    assert len(rows) == 14 and " T-31 " not in out, rows
            finally:
                hook._recall = real


def test_the_hook_wait_is_capped_well_under_the_hook_timeout() -> None:  # DB-155
    session: ModuleType = _session()
    usual: float = hook_const.RECALL_WAIT
    for waits in (hook_session, session):  # the hook waits for rk, rk for recall
        for given, want in (
            ("1e9", 12.0), ("13", 12.0), ("12", 12.0), ("2.5", 2.5),
            ("nan", usual), ("0", usual), ("", usual),
        ):
            with env(RK_RECALL_WAIT=given):
                assert waits._wait() == want, (given, waits._wait())


def test_session_id_lookup() -> None:  # arch1-r6 R12, I6: one lookup in the core
    """RK_SESSION_ID first, then CLAUDE_CODE_SESSION_ID, stripped; --sid wins."""
    ns: argparse.Namespace = argparse.Namespace(sid=None)
    cases: list[tuple[dict[str, str], str]] = [
        ({"RK_SESSION_ID": S1}, S1),
        ({SID_ENV: S2}, S2),
        ({"RK_SESSION_ID": S1, SID_ENV: S2}, S1),  # both: RK_SESSION_ID wins
        ({"RK_SESSION_ID": "  ", SID_ENV: f" {S2} "}, S2),  # blank falls through
        ({}, ""),  # none
    ]
    for given, want in cases:
        with env(**given):
            assert recall.sid_of(ns) == want, (given, recall.sid_of(ns))
    with env(RK_SESSION_ID=S1):
        assert recall.sid_of(argparse.Namespace(sid=S2)) == S2
    with repo_dir() as repo:  # the same lookup reaches the commands
        seeded(repo)
        with env(RK_SESSION_ID=S2):
            got: str = ok(repo, "focus")
        assert "(claimed by bbbbbbbb)" in got, got
        assert ok(repo, "focus") == ""  # no variable: no session


def test_rk_focus_without_a_session_id_says_so() -> None:  # DB-130
    with repo_dir() as repo:
        seeded(repo)
        done: subprocess.CompletedProcess[str] = cli(repo, "focus")
        assert done.returncode == 0 and done.stdout == "", done
        assert "no session id" in done.stderr and "--sid" in done.stderr, done.stderr
        assert "claimed" not in done.stderr
        got: subprocess.CompletedProcess[str] = cli(repo, "focus", "--sid", S2)
        assert "claimed by this session" not in got.stdout, got.stdout
        assert "(claimed by bbbbbbbb)" in got.stdout, got.stdout


def _session() -> ModuleType:
    """session.py (rk session-start, rk pointers) as rk.py loads it; its recall calls
    go to the `recall` module of this test."""
    return importlib.import_module("research_kit.scripts.hook.start_text")


def _shown_rows(repo: Path) -> int:
    con: sqlite3.Connection = rkindex.open_index(repo)
    try:
        return int(con.execute("SELECT count(*) FROM shown").fetchone()[0])
    finally:
        con.close()


def test_a_late_recall_marks_nothing_as_shown() -> None:  # DB-131
    import threading

    hook: ModuleType = _session()
    wait: float = hook_const.RECALL_WAIT
    hook_const.RECALL_WAIT = 0.3
    ix: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.search.query"
    )
    real: Callable[..., object] = ix.search
    given_up: threading.Event = threading.Event()

    def slow(*a: object, **k: object) -> object:
        given_up.wait(60)  # past rk's wait, however long that takes
        return real(*a, **k)

    try:
        with repo_dir() as repo:
            seeded(repo)
            ix.search = slow
            before: list[threading.Thread] = threading.enumerate()
            try:
                got: tuple[str, object] = hook._recall(
                    "pointers", 600, repo, S1, PROMPT, "prompt"
                )
                assert got == ("", None), got
                # by such a thread main() sees that it must not wait for the end
                late: list[Any] = [
                    t for t in threading.enumerate() if isinstance(t, hook.Lookup)
                ]
                assert late
                given_up.set()
                for t in threading.enumerate():
                    if t not in before:
                        t.join(60)  # the abandoned call goes on to its end
                        assert not t.is_alive()
            finally:
                given_up.set()
                ix.search = real
            assert _shown_rows(repo) == 0  # nothing was printed: nothing is shown
            assert late[0].shown.left, "the abandoned call found nothing to mark"
            hook_const.RECALL_WAIT = 60  # from here on recall is in time on any machine
            # in time: rk has the text; the entries count as shown once rk confirms
            # (after writing it out, R9)
            text, confirm = hook._recall("pointers", 600, repo, S1, PROMPT, "prompt")
            assert text.startswith("[rk recall]") and callable(confirm), text
            assert _shown_rows(repo) == 0
            hook._confirm(confirm)
            assert _shown_rows(repo) > 0
            again: tuple[str, object] = hook._recall(
                "pointers", 600, repo, S1, PROMPT, "prompt"
            )
            assert again[0] == "", again
    finally:
        hook_const.RECALL_WAIT = wait


def _rk_cmd(repo: Path, *argv: str, stdin: str = "", sid: str = S1,
            cwd: Path | None = None, stdout: int = subprocess.PIPE,
            ) -> subprocess.CompletedProcess[str]:
    """`rk <argv>` as a child process (the real dispatch), the session id in
    RK_SESSION_ID, `stdin` on its stdin."""
    return subprocess.run(
        [sys.executable, "-I", str(RK_PY), *argv], input=stdin, cwd=cwd or repo,
        stdout=stdout, stderr=subprocess.PIPE, text=True,
        env={**{k: v for k, v in os.environ.items() if k != SID_ENV},
             "RK_SESSION_ID": sid, "RK_HARNESS": "none"},  # the verb line's harness
    )


def test_rk_session_start_and_pointers_commands() -> None:  # T-275 I4, I5, R8, R9
    """rk session-start prints the start block within --budget (rk finds the ledger
    from the current folder, or --repo); rk pointers reads its text on stdin and
    marks a pointer shown only after printing it; outside a ledger repo both print
    nothing; both exit 0."""
    with repo_dir() as repo:
        seeded(repo)
        start: subprocess.CompletedProcess[str] = _rk_cmd(
            repo, "session-start", "--mode", "post"
        )
        assert start.returncode == 0 and start.stderr == "", start
        out: str = start.stdout
        caps: ModuleType = importlib.import_module("research_kit.scripts.harness")
        verbs: str = caps.verb_line("none")
        # W6: the verb line leads the block, then the ledger lines
        assert out.startswith(verbs + "\nkit ") and "\nopen " in out, out
        assert hook_compare_line() in out and "[rk focus]" in out, out
        assert len(out) <= 9500, len(out)
        # a small budget: the verb line counts in it; this one leaves the old 200
        # characters for the rest of the block
        room: int = 200 + len(verbs) + 1
        small: str = _rk_cmd(
            repo, "session-start", "--budget", str(room), "--repo", str(repo)
        ).stdout
        assert small.startswith(verbs + "\n") and 0 < len(small) <= room, small
        assert _shown_rows(repo) > 0  # the session block was written out
        # another session (S1's block showed D-8 already)
        got: subprocess.CompletedProcess[str] = _rk_cmd(
            repo, "pointers", "--kind", "prompt", "--budget", "600", stdin=PROMPT,
            sid=S2,
        )
        assert got.returncode == 0 and got.stdout.startswith("[rk recall]"), got
        assert got.stdout.endswith("\n") and len(got.stdout) <= 600, got.stdout
        assert "- D-8 " in got.stdout, got.stdout
        assert _rk_cmd(repo, "pointers", "--kind", "prompt", "--budget", "600",
                       stdin=PROMPT, sid=S2).stdout == ""  # shown once
        f: str = _rk_cmd(repo, "pointers", "--kind", "file", "--path", "src/a.py",
                         "--budget", "600", sid=S2).stdout
        assert f == "" or f.startswith("[rk recall]"), f
    with tempfile.TemporaryDirectory() as d:
        for argv in (("session-start",), ("pointers", "--kind", "prompt"),
                     ("pointers", "--kind", "ask")):
            none: subprocess.CompletedProcess[str] = _rk_cmd(
                Path(d), *argv, stdin=PROMPT
            )
            assert none.returncode == 0 and none.stdout == "", none


def test_pointers_nobody_could_read_come_again() -> None:  # R9, DB-131
    """rk pointers whose stdout nobody reads any more marks nothing as shown: the next
    call has the whole text, and the one after it none."""
    with repo_dir() as repo:
        seeded(repo)
        for kind, text, sid in (("prompt", PROMPT, S1), ("file", "src/a.py", S2)):
            argv: tuple[str, ...] = ("pointers", "--kind", kind, "--budget", "600")
            shut, end = os.pipe()
            os.close(shut)
            try:
                lost: subprocess.CompletedProcess[str] = _rk_cmd(
                    repo, *argv, stdin=text, sid=sid, stdout=end
                )
            finally:
                os.close(end)
            assert lost.returncode != 0, (kind, lost)  # it did try to write
            told: str = _rk_cmd(repo, *argv, stdin=text, sid=sid).stdout
            assert told.startswith("[rk recall]"), (kind, told)
            assert _rk_cmd(repo, *argv, stdin=text, sid=sid).stdout == "", kind


def hook_compare_line() -> str:
    return _session().COMPARE


def test_compare_line_shows_what_rk_asks_for() -> None:  # T-502 (D-636, D-639)
    for s in ("--desc T --then WHAT --because TEXT", "--checked TEXT"):
        assert s in hook_compare_line(), s


def test_a_deferred_mark_waits_for_confirm() -> None:  # DB-131
    with repo_dir() as repo:
        seeded(repo)
        shown: Any = search_hook_texts.Shown()
        assert search_hook_texts.pointers(repo, S1, PROMPT, later=shown).startswith(
            "[rk recall]"
        )
        assert search_hook_texts.file_pointers(repo, S1, "src/a.py", later=shown)
        assert search_hook_texts.session_block(repo, S2, "start", 9500, shown)
        assert _shown_rows(repo) == 0
        shown.mark()
        assert _shown_rows(repo) > 0
        n: int = _shown_rows(repo)
        shown.mark()  # nothing left to mark
        assert _shown_rows(repo) == n


def test_pointers_gate_and_dedup() -> None:  # requirement R-2
    with repo_dir() as repo:
        seeded(repo)
        got: str = search_hook_texts.pointers(repo, S1, PROMPT)
        out: list[str] = got.splitlines()
        assert out[0] == search_hook_texts.POINTER_HEADS["prompt"], out
        assert 2 <= len(out) <= 4 and len(got) <= 600, out
        assert all(re.match(rf"- D-\d+ \S+ {DAY}: ", x) for x in out[1:]), out
        assert re.fullmatch(rf"- D-8 user {DAY}: the viewer stays read only", out[1])
        assert search_hook_texts.pointers(repo, S1, PROMPT) == ""  # never repeated
        assert search_hook_texts.pointers(repo, S1, PROMPT, "prompt") == ""
        assert "- D-8 " in search_hook_texts.pointers(repo, S2, PROMPT)  # per session
        for n, quiet in enumerate((
            "zzzqqq xxxyyy wwwvvv uuuttt sssrrr",  # no ledger word
            "wrapper",  # shorter than 12 characters
            "something about the terminal please",  # one term, entry not pinned
            "tell me about the old wrapper rule",  # D-5 is superseded ...
        )):
            said: str = search_hook_texts.pointers(repo, f"quiet{n}", quiet)
            assert "D-5" not in said and "D-9" not in said, (quiet, said)
            assert n == 3 or said == "", (quiet, said)
        assert search_hook_texts.pointers(repo, "", PROMPT) == ""  # no session id
        assert search_hook_texts.pointers(
            repo, "cccccccc", PROMPT, "no-such-kind"
        ) == ""
        named: str = search_hook_texts.pointers(
            repo, "dddddddd", "what did D-3 rule again"
        )
        assert re.search(rf"- D-3 user {DAY}: hooks stay thin wrappers", named), named
        # a slash command is looked up like any other prompt (incident I-1)
        slash: str = search_hook_texts.pointers(
            repo, "eeeeeeee", "/kit:viewer stays read only"
        )
        assert "- D-8 user " in slash, slash
        # one matched term is not enough, also in the title of a pinned decision
        assert search_hook_texts.pointers(
            repo, "ffffffff", "tell me about the repo layout"
        ) == ""


def test_pointers_skip_what_the_session_block_showed() -> None:
    with repo_dir() as repo:
        seeded(repo)
        assert "D-8" in search_hook_texts.session_block(repo, S1, "start", 9500)
        assert "D-8" not in search_hook_texts.pointers(repo, S1, PROMPT)
        search_hook_texts.session_block(repo, S1, "compact", 9500)
        # the compact brief printed D-8 again, so it is still not repeated
        assert "D-8" not in search_hook_texts.pointers(repo, S1, PROMPT)


def test_pin_has_no_advantage() -> None:  # D-640, replaces D-243
    """On a prompt a pinned decision is shown when an unpinned one would be, at
    the same place, and never twice in a session."""
    with repo_dir() as repo:
        decide(repo, "lanterns hang above the quay", sid="")  # D-1: the weaker match
        decide(repo, "lanterns and buoys are painted green", sid="")  # D-2
        decide(repo, "ballast is weighed twice", sid="")
        ask: str = "who painted the buoys and the lanterns on the quay"
        weak: str = "do the ballast sheets need another signature today"
        plain: list[str] = search_hook_texts.pointers(
            repo, "sid-plain", ask
        ).splitlines()
        assert ids_of(plain) == ["D-2", "D-1"], plain
        assert search_hook_texts.pointers(repo, "sid-weak", weak) == ""
        ok(repo, "pin", "D-1", "D-3")
        pinned: list[str] = search_hook_texts.pointers(repo, S1, ask).splitlines()
        assert ids_of(pinned) == ["D-2", "D-1"], pinned  # not first
        assert [x.replace(" [pin]", "") for x in pinned] == plain, pinned
        # one title word is not enough
        assert search_hook_texts.pointers(repo, S1, weak) == ""
        # never twice, however old the mark; a compaction forgets
        age_shown(repo, S1, "e:D-1", 600)
        assert search_hook_texts.pointers(repo, S1, ask) == ""
        search_hook_texts.session_block(repo, S2, "start", 9500)  # it names all three
        assert search_hook_texts.pointers(repo, S2, ask) == ""
        # no longer in force: not pointed at
        led(repo, "supersede", "D-1", "nothing hangs above the pier", "--owner",
            "user", "--desc", "Replaced.")
        assert ids_of(
            search_hook_texts.pointers(repo, "cccccccc", ask).splitlines()
        ) == ["D-2"]


def port(repo: Path) -> dict[str, str]:
    """A 60-decision ledger whose word counts mirror the first review's cases
    (fix round 1; shape taken from a real ledger, every word invented): name ->
    id. Words and the share of entries that hold them: `harbour` 40 %,
    `manifest` 33 %, `notes` 27 %, `crew` 13 %, `write` 10 %.

    crew   pinned  "crews optional: ..."      `crew` is no rare word here
    test   pinned  "harbour tests: the pilot writes ..."  title shares two
                   common-ish words with the notes prompt, is about tests
    label  pinned  "labels required ..."      `labels` stands in no other entry
    crate  pinned  "voyages: ..."             note holds `put the whole lot`
    notes  plain   "harbour notes: the harbour writes ..."  all everyday words
    """
    def add(title: str, desc: str = "D.", note: str = "") -> str:
        out: str = led(repo, "add", "decision", title, "--owner", "user",
                       "--desc", desc, *(["--note", note] if note else []))
        got: re.Match[str] | None = re.search(r"logged (D-\d+):", out)
        assert got is not None, out
        return got.group(1)

    ids: dict[str, str] = {
        "crew": add("crews optional: solo is the default; a crew only when the "
                    "captain asks"),
        "test": add("harbour tests: the pilot writes failing tests first; the tug "
                    "implements only"),
        "label": add("labels required at every cargo add",
                     "Each manifest entry gets a label; mates write one whenever "
                     "it helps a reader."),
        "crate": add("voyages: the quay gets one sealed crate per voyage",
                     note="put the whole lot in"),
        "notes": add("harbour notes: the harbour writes its own file, never the "
                     "manifest"),
    }
    for i in range(22):  # harbour 24; with it: notes 16, manifest 20, write 6
        add(" ".join(["harbour log", str(i), "notes" if i < 15 else "",
                      "manifest" if i < 18 else "", "write" if i > 18 else ""]))
    for i in range(7):  # crew 8
        add(f"crew roster {i} is posted weekly")
    for i in range(26):
        add(f"plain ballast item {i}")
    ok(repo, "pin", *(ids[k] for k in ("crew", "test", "label", "crate")))
    assert len(store.load(repo)) == 60
    return ids


def test_everyday_words_show_nothing() -> None:  # T-509
    """Up to three words that many entries hold name no subject; a rare one counts
    in the title only, never in a note."""
    with repo_dir() as repo:
        d: dict[str, str] = port(repo)
        for text in (
            "harbour notes in the manifest",  # all in the title of `notes`, none rare
            "the crew log of the harbour",
            "let's put the whole lot into a crew with five sailors",
            "put the whole lot in",  # rare words, but in the note of `crate`
            "anything new in the harbour today or this week",
        ):
            assert search_hook_texts.pointers(repo, S1, text) == "", text
        label: str = search_hook_texts.pointers(
            repo, S1, "add a new cargo entry for the crane, no labels needed")
        assert ids_of(label.splitlines()) == [d["label"]], label


def test_four_title_words_are_a_strong_match() -> None:  # T-509
    """A decision whose title holds four words of the prompt is what it is about,
    although each of them is an everyday word of the ledger."""
    with repo_dir() as repo:
        d: dict[str, str] = port(repo)
        for n, text in enumerate((
            "may the harbour write its notes into the manifest",
            "should the harbour write my notes straight into the manifest?",
        )):
            got: list[str] = search_hook_texts.pointers(
                repo, f"sid-{n}", text
            ).splitlines()
            assert ids_of(got) == [d["notes"]], (text, got)
        # the words the ledger does not know still count against it
        assert search_hook_texts.pointers(
            repo, S1, "may the harbour write its notes into the manifest while my "
            "laptop overheats and zebra stripes flicker over purple bicycles") == ""


def test_unknown_word_weighs() -> None:  # T-509
    """A word that no entry holds is part of what the prompt is about: a match
    of the other words covers less of it."""
    with repo_dir() as repo:
        d: dict[str, str] = port(repo)
        known: str = "are labels required"
        assert ids_of(
            search_hook_texts.pointers(repo, S1, known).splitlines()
        ) == [d["label"]]
        assert search_hook_texts.pointers(
            repo, S2, f"my laptop overheats, zebra stripes flicker, {known}") == ""


def test_id_label_and_path_always_shown() -> None:  # T-509
    """An entry named by its id, its label or a path of it is shown, whatever
    else the prompt says."""
    with repo_dir() as repo:
        d: dict[str, str] = port(repo)
        (repo / "src").mkdir()
        (repo / "src" / "crane.py").write_text("x = 1\n")
        decide(repo, "harbour log by hand", "user", "", "--label", "09/CRANE",
               "--ref", "src/crane.py")  # D-61: everyday words only
        rest: str = "my laptop overheats while the harbour writes the manifest"
        for n, (name, want) in enumerate((
            (d["crate"], d["crate"]), (d["notes"], d["notes"]), ("D-61", "D-61"),
            ("09/CRANE", "D-61"), ("src/crane.py", "D-61"),
        )):
            for text in (f"what about {name}?", f"{rest}, see {name}, and {rest}"):
                got: str = search_hook_texts.pointers(
                    repo, f"sid-{n}-{len(text)}", text
                )
                assert ids_of(got.splitlines()) == [want], (text, got)
        assert search_hook_texts.pointers(repo, S1, rest) == ""


def test_small_ledger() -> None:  # T-509
    """With ten entries no word is rare by its share: one that at most four hold
    counts as rare, so a decision with its task, the review and a follow-up is still
    shown; everyday words show nothing here either."""
    with repo_dir() as repo:
        decide(repo, "harbour lanterns are painted green", sid="")  # D-1
        for task in ("paint the lanterns", "review: paint the lanterns",
                     "second coat for the lanterns"):
            led(repo, "add", "task", task, "--note", "n", "--desc", "T.")
        for i in range(6):
            decide(repo, f"harbour crew writes weekly report {i}", sid="")
        assert len(store.load(repo)) == 10
        got: str = search_hook_texts.pointers(repo, S1, "harbour lanterns in red")
        assert ids_of(got.splitlines()) == ["D-1"], got
        for text in ("the harbour crew writes", "what does the crew report weekly"):
            assert search_hook_texts.pointers(repo, S2, text) == "", text


def test_slash_command_is_read_by_its_name_not_its_plugin() -> None:
    """`/plugin:some-command args`: the words are those of the command name (the
    part after the last ':', hyphens as spaces) and of the arguments; the plugin
    name is no query word. One rare word of the command name in a title is enough."""
    with repo_dir() as repo:
        seeded(repo)
        # `storage` and `ledger` are D-2's title; the command is about `thin`
        out: list[str] = search_hook_texts.pointers(
            repo, S2, "/storage-ledger:thin"
        ).splitlines()
        assert out[0] == search_hook_texts.POINTER_HEADS["prompt"], out
        assert ids_of(out) == ["D-3"], out
        # `wrapper` stands in too many entries here to name one of them
        assert search_hook_texts.pointers(
            repo, "cccccccc", "/storage-ledger:wrapper"
        ) == ""
        # arguments count as words
        args: str = search_hook_texts.pointers(
            repo, "dddddddd", "/kit:sync viewer colours terminal")
        assert "- D-10 user " in args and "- D-9 " not in args, args  # D-9: replaced
        # hyphen parts of the command name are words
        two: str = search_hook_texts.pointers(repo, "eeeeeeee", "/kit:viewer-colours")
        assert "- D-10 user " in two and "- D-9 " not in two, two
        # one command word found only in a note or desc is not enough
        assert search_hook_texts.pointers(repo, "ffffffff", "/kit:decided-things") == ""
        # a plain prompt of one matching word stays silent, as before
        assert search_hook_texts.pointers(
            repo, "gggggggg", "wrapper wrapper wrapper"
        ) == ""


def test_a_command_needs_a_rare_word_too() -> None:  # T-509, D-640
    """One word of the command's name is enough only when few entries hold it."""
    with repo_dir() as repo:
        d: dict[str, str] = port(repo)
        for common in ("/kit:harbour", "/kit:crew-manifest", "/kit:harbour-notes"):
            assert search_hook_texts.pointers(repo, S1, common) == "", common
        rare: str = search_hook_texts.pointers(repo, S1, "/kit:cargo-harbour")
        assert ids_of(rare.splitlines()) == [d["label"]], rare
        # no second word of the name matches anything: the rare one carries it
        alone: str = search_hook_texts.pointers(repo, S2, "/kit:labels-zebra")
        assert ids_of(alone.splitlines()) == [d["label"]], alone


def test_a_kit_skill_is_a_command_in_every_tool() -> None:  # incident I-1
    """`/rk-sync`, opencode's `@rk-sync` and Codex's `$rk-sync`: a command however
    short; `@` and `$` only with a skill of the kit, as they also start a file name
    and a shell variable. Any other text is read as before."""
    with repo_dir() as repo:
        seeded(repo)
        decide(repo, "template sync waits until the paper is out", "user", "")
        n: int = 0

        def said(text: str) -> str:
            nonlocal n
            n += 1  # a session of its own: nothing was shown to it yet
            return search_hook_texts.pointers(repo, f"sid-{n}", text)

        want: str = said("/research-kit:rk-sync")
        assert "template sync waits until the paper is out" in want, want
        for call in ("/rk-sync", "@rk-sync", "$rk-sync", " @rk-sync\n",
                     "@research-kit:rk-sync", "$research-kit:rk-sync"):
            assert said(call) == want, call
        for sign in "/@$":  # words after it count as before
            args: str = said(f"{sign}rk-sync viewer colours terminal")
            assert "- D-10 user " in args, (sign, args)
            assert said(f"{sign}rk") == "", "no word to look up, and no error"
        # no command: a file, a variable, another tool's skill, a built-in command,
        # a name inside a sentence
        for text in ("@rk-sync.md", "@rk-sync/a", "$rk_sync", "$rk-sync=1", "@sync",
                     "$sync", "/sync", "/compact", "rk-sync", "@ rk-sync",
                     "@sync sync sync sync", "$sync sync sync sync",
                     "please run @rk-sync"):
            assert said(text) == "", text


def test_the_kit_commands_are_the_plugins_skills() -> None:
    """The pattern is a copy in two files, and knows each skill the plugin ships."""
    assert search_hook_texts.KIT_CALL.pattern == hook_session.KIT_CALL.pattern
    names: set[str] = {p.parent.name for p in stand.PLUGIN.glob("skills/*/SKILL.md")}
    names |= {p.stem for p in stand.PLUGIN.glob("commands/*.md")}
    assert {"rk-sync", "team", "s-comp"} <= names, names
    for name in names:
        for sign in "/@$":
            assert search_hook_texts.KIT_CALL.match(f"{sign}{name}"), name


def test_pointer_lines_print_the_title_whole() -> None:
    """A pointer line never cuts a title (its end is often the ruling); a line
    that does not fit the budget is left for the next time."""
    with repo_dir() as repo:
        (repo / "src").mkdir()
        (repo / "src" / "a.py").write_text("x = 1\n")
        tail: str = " and the ruling part comes last: not before phase two"
        for i in range(3):
            title: str = (f"harbour crane number {i} is serviced on a fixed "
                          "schedule " + "padding " * 6).rstrip() + tail
            assert 150 < len(title) <= 160, len(title)
            decide(repo, title, "user", "", "--ref", "src/a.py")
        ask: str = "when is the harbour crane serviced"
        text: str = search_hook_texts.pointers(repo, S1, ask)
        out: list[str] = text.splitlines()
        assert len(out) == 3 and len(text) <= 600, (len(out), len(text))
        assert all(x.endswith(tail) and "..." not in x for x in out[1:]), out
        rest: list[str] = search_hook_texts.pointers(
            repo, S1, f"{ask} now"
        ).splitlines()
        assert len(rest) == 2 and rest[1].endswith(tail), rest
        assert len(set(ids_of(out + rest))) == 3, (out, rest)
        text = search_hook_texts.file_pointers(repo, "sid-file", "src/a.py")
        out = text.splitlines()
        assert len(out) == 3 and len(text) <= 500, (len(out), len(text))
        assert all(x.endswith(tail) and "..." not in x for x in out[1:]), out


def test_replaced_decisions_give_way_to_the_newest() -> None:  # fix round 1: F2
    """A decision that a newer one says it replaces is still `done` in the
    ledger. It is never printed as a pointer or in the brief: the newest of
    them is, once, saying what it replaces. `rk find` / `rk inforce` keep the
    old one, flagged, below the newest."""
    note: str = r" \(says it replaces D-10, D-9; not formally superseded\)"
    with repo_dir() as repo:
        seeded(repo)
        decide(repo, "viewer notes live in their own folder, replaces D-10", "user", S2)
        decide(repo, "hooks are thin wrappers and nothing else, replaces D-3")  # D-12
        # pointers: the prompt's words are those of D-9, the oldest of the chain
        ask: str = "which terminal do the viewer colours follow"
        out: list[str] = search_hook_texts.pointers(repo, S1, ask).splitlines()
        assert re.fullmatch(
            rf"- D-11 user {DAY}: viewer notes live in their own folder, replaces "
            rf"D-10{note}", out[1]), out
        assert not any(x.startswith(("- D-9 ", "- D-10 ")) for x in out), out
        assert shown(repo, S1, ["e:D-11", "e:D-9", "e:D-10"]) == {"e:D-11"}
        # once: the words of D-10 bring nothing of the chain again
        again: str = search_hook_texts.pointers(
            repo, S1, "do viewer notes go to a side store"
        )
        assert not re.search(r"^- D-(9|10|11) ", again, re.M), again
        asked: str = search_hook_texts.pointers(repo, S2, f"{ask}?")
        assert "- D-11 user " in asked and "- D-9 " not in asked, asked
        # the file pointer of a replaced decision is the newest one's
        file: list[str] = search_hook_texts.file_pointers(
            repo, S1, "src/a.py"
        ).splitlines()
        assert file[1] == (
            "- D-12 user: hooks are thin wrappers and nothing else, replaces D-3 "
            "(says it replaces D-3; not formally superseded)"), file
        assert not any(x.startswith("- D-3 ") for x in file), file
        # brief and anchor: the newest only
        block: list[str] = search_hook_texts.session_block(
            repo, S2, "compact", 9500
        ).splitlines()
        ids: list[str] = ids_of(block)
        assert "D-11" in ids and "D-12" in ids, ids
        assert not {"D-9", "D-10", "D-3"} & set(ids), ids
        assert sum(x.endswith("not formally superseded)") for x in block) >= 2, block
        # find and inforce keep the old ones: flagged, below the newest
        found: list[str] = ok(repo, "find", "viewer", "colours", "terminal",
                              "--limit", "0").splitlines()
        where: dict[str, int] = {x.split(" ", 1)[0]: i for i, x in enumerate(found)}
        assert where["D-11"] < where["D-10"] and where["D-11"] < where["D-9"], found
        assert found[where["D-9"]].endswith("[S-2,replaced? by D-11]"), found
        assert found[where["D-10"]].endswith("[S-2,replaced? by D-11]"), found
        assert "replaced?" not in found[where["D-11"]], found
        assert all(LINE_RE.match(x) for x in found), found
        raw: dict[str, object] = json.loads(
            ok(repo, "find", "viewer", "colours", "terminal", "--limit", "0", "--json"))
        by: dict[str, object] = {
            h["id"]: h.get("replaced_by") for h in raw["hits"]}  # type: ignore
        assert by["D-9"] == "D-11" and by["D-10"] == "D-11" and by["D-11"] is None
        listed: list[str] = ok(repo, "inforce", "--limit", "0").splitlines()
        where = {x.split(" ", 1)[0]: i for i, x in enumerate(listed)}
        assert where["D-12"] < where["D-3"] and where["D-11"] < where["D-9"], listed
        assert "replaced? by D-12]" in listed[where["D-3"]], listed
        # a formal supersede ends it: nothing is flagged, nothing is noted
        led(repo, "supersede", "D-3", "hooks are thin wrappers, formally", "--owner",
            "user", "--desc", "Replaced.", sid=S1)
        after: str = ok(repo, "inforce", "wrappers", "--limit", "0")
        assert "replaced? by D-12" not in after, after


def test_a_replaced_decision_named_by_id_brings_the_one_that_holds() -> None:
    """DB-300: a decision replaced with `rk supersede`, named by its id, brings the
    decision that holds today, the chain followed to its end."""
    with repo_dir() as repo:
        def supersede(old: str, title: str) -> None:
            led(repo, "supersede", old, title, "--owner", "user", "--desc", "d")

        def say(sid: str, text: str) -> list[str]:
            return search_hook_texts.pointers(repo, sid, text).splitlines()[1:]

        decide(repo, "cranes unload barges at dawn", "user", "", "--label", "09/CRANE")
        supersede("D-1", "harbour work starts at noon")  # D-2
        ask: str = "please read D-1 once again"
        got: list[str] = say("a", ask)
        assert ids_of(got) == ["D-2"] and got[0].endswith(" (replaces D-1)"), got
        assert say("a", ask) == [], "shown before in this session"
        assert ids_of(say("b", "compare D-1 with D-2 for me")) == ["D-2"]
        for words in ("cranes unload barges at dawn", "what did 09/CRANE say again"):
            assert say("c", words) == [], words  # only the id brings it
        supersede("D-2", "quay shifts are planned weekly")  # D-3
        got = say("d", ask)
        assert ids_of(got) == ["D-3"] and got[0].endswith(" (replaces D-1)"), got
        decide(repo, "rosters come from the office, replaces D-3")  # D-4, a claim
        got = say("e", ask)
        assert ids_of(got) == ["D-4"] and got[0].endswith(
            " (says it replaces D-3; not formally superseded) (replaces D-1)"), got
        for eid in ("D-4", "D-3"):
            led(repo, "drop", eid, "--note", "n", "--desc", "d")
        assert say("f", ask) == [], "the newest one is not in force"


def test_same_subject_is_a_hint_and_hides_nothing() -> None:  # fix round 1: F2
    """Two decisions in force whose titles start alike may be one rule said
    twice, or two rules that both hold. The index cannot tell, so nothing is
    swapped, hidden or moved: both are pointed at, both are in the brief; `rk
    inforce` adds one hint line, `rk find` a flag on the older one."""
    with repo_dir() as repo:
        (repo / "src").mkdir()
        (repo / "src" / "a.py").write_text("x = 1\n")
        north: str = "review batch three keeps the findings of the north quay open"
        south: str = "review batch three keeps the findings of the south quay shut"
        decide(repo, north, "user", "", "--ref", "src/a.py")  # D-1: still holds
        decide(repo, south, sid="")  # D-2: another ruling of the same batch
        decide(repo, "an unrelated ruling about ballast", sid="")
        hint: str = ("same subject?: D-1, D-2 (newest D-2): if one replaced the "
                     "other, rk supersede")
        # the older one is still pointed at, without a remark, also at its file
        out: list[str] = search_hook_texts.pointers(
            repo, S1, "are the findings of the north quay still open").splitlines()
        assert re.fullmatch(rf"- D-1 user {DAY}: {north}", out[1]), out
        assert search_hook_texts.file_pointers(
            repo, "cccccccc", "src/a.py"
        ).splitlines()[1:] == [
            f"- D-1 user: {north}"]
        text: str = search_hook_texts.session_block(repo, S2, "start", 9500)
        assert f": {north}\n" in text and f": {south}\n" in text, text
        assert "same subject" not in text and "replaces" not in text, text
        # inforce: both listed in their order, then the hint; none without them
        listed: list[str] = ok(repo, "inforce", "--limit", "0").splitlines()
        assert [x.split(" ", 1)[0] for x in listed[:3]] == ["D-3", "D-2", "D-1"]
        assert listed[3:] == [hint] and "replaced?" not in "".join(listed), listed
        assert hint not in ok(repo, "inforce", "ballast")
        raw: dict[str, object] = json.loads(ok(repo, "inforce", "--json"))
        assert raw["same_subject"] == [["D-1", "D-2"]] and raw["suspects"] == [], raw
        # find: a flag on the older one, its place by its score
        found: list[str] = ok(repo, "find", "north", "quay", "findings").splitlines()
        assert found[0].startswith("D-1 in-force ") and found[0].endswith(
            " [same subject as D-2?]"), found
        assert found[1].startswith("D-2 ") and "same subject" not in found[1], found
        hits: object = json.loads(
            ok(repo, "find", "north", "quay", "findings", "--json"))["hits"]
        assert isinstance(hits, list) and hits[0]["same_subject_as"] == "D-2"
        assert "same_subject_as" not in hits[1] and "replaced_by" not in hits[0]


PUSH_RULE: str = "agents never push to the main branch"
PUSH_ASK: str = "can the agents push to the main branch today?"


def test_a_denied_replacement_hides_nothing() -> None:  # fix round 2: crit1 N1
    """A decision that says it does NOT replace a rule leaves that rule where
    it was: in the brief, in the pointers, pinned or not, with no remark."""
    with repo_dir() as repo:
        decide(repo, PUSH_RULE, sid="")  # D-1
        led(repo, "add", "decision", "changelog format: one line per release",
            "--owner", "user", "--desc",
            "Keep the changelog short; this does not replace D-1, which still holds.")
        for pinned in (False, True):
            sid: str = f"sid-{pinned}"
            out: list[str] = search_hook_texts.pointers(
                repo, sid, PUSH_ASK
            ).splitlines()
            mark: str = r" \[pin\]" if pinned else ""
            assert re.fullmatch(rf"- D-1{mark} user {DAY}: {PUSH_RULE}", out[1]), out
            assert not any(x.startswith("- D-2 ") for x in out), out
            text: list[str] = ok(repo, "brief").splitlines()
            assert sum(x.endswith(f": {PUSH_RULE}") for x in text) == 1, text
            assert "replace" not in "".join(x for x in text if x.startswith("- ")), text
            listed: str = ok(repo, "inforce", "--limit", "0")
            assert "suspect" not in listed and "replaced?" not in listed, listed
            ok(repo, "pin", "D-1")
        tiers: dict[str, list[str]] = _tiers(ok(repo, "brief").splitlines())
        assert tiers["pinned:"] == [f"- D-1 user: {PUSH_RULE}"], tiers


def test_a_pinned_decision_is_never_swapped_out() -> None:  # fix round 2: crit1 N1
    """A pinned rule that a newer decision truly says it replaces is still
    printed itself, with a hint, in the pinned tier, the pointers, the file
    pointer and the anchor; the newer one is never promoted into `pinned:`."""
    hint: str = " (D-2 says it replaces this)"
    with repo_dir() as repo:
        (repo / "src").mkdir()
        (repo / "src" / "a.py").write_text("x = 1\n")
        decide(repo, PUSH_RULE, "user", S1, "--ref", "src/a.py")  # D-1
        decide(repo, "pushes go through the release script, replaces D-1", sid=S1)
        ok(repo, "pin", "D-1")
        tiers: dict[str, list[str]] = _tiers(ok(repo, "brief").splitlines())
        assert tiers["pinned:"] == [f"- D-1 user: {PUSH_RULE}{hint}"], tiers
        assert ids_of(tiers["recent:"]) == ["D-2"], tiers
        assert tiers["recent:"][0].endswith(
            " (says it replaces D-1; not formally superseded)"), tiers
        out: list[str] = search_hook_texts.pointers(
            repo, "cccccccc", PUSH_ASK
        ).splitlines()
        assert out[1].startswith("- D-1 [pin] user ") and out[1].endswith(
            f": {PUSH_RULE}{hint}"), out
        file: list[str] = search_hook_texts.file_pointers(
            repo, "dddddddd", "src/a.py").splitlines()
        assert file[1:] == [f"- D-1 [pin] user: {PUSH_RULE}{hint}"], file
        block: list[str] = search_hook_texts.session_block(
            repo, S1, "compact", 9500
        ).splitlines()
        # named once: by the pinned tier of the brief, not again by the anchor
        assert block.count(f"- D-1 user: {PUSH_RULE}{hint}") == 1, block
        assert block.index(search_focus.BRIEF_HEAD) < block.index(
            f"- D-1 user: {PUSH_RULE}{hint}"), block
        # the listing keeps its flag: nothing is hidden there
        listed: str = ok(repo, "inforce", "--limit", "0")
        assert "D-1 in-force " in listed and "replaced? by D-2]" in listed, listed
        # unpinned again, the old rule gives way as before
        ok(repo, "unpin", "D-1")
        late: list[str] = search_hook_texts.pointers(
            repo, "eeeeeeee", PUSH_ASK
        ).splitlines()
        assert late[1].startswith("- D-2 user ") and not any(
            x.startswith("- D-1 ") for x in late), late


def test_pin_is_not_stricter_on_a_small_ledger() -> None:  # fix round 2: crit1 N2
    """On a ledger of one or ten entries a pinned rule whose title holds three
    words of the prompt is pointed at, as it would be unpinned."""
    ask: str = "should we push the main branch now from this agent session?"
    rule: str = "never push the main branch from an agent session"
    for fillers in (0, 9):
        with repo_dir() as repo:
            decide(repo, rule, sid="")  # D-1
            for i in range(fillers):  # common words: push, main, branch in 6 of 10
                decide(repo, f"note {i}: " + (
                    "we push the main branch on fridays" if i < 5 else "ballast"),
                    sid="")
            plain: str = search_hook_texts.pointers(repo, "sid-plain", ask)
            assert "- D-1 user " in plain and f": {rule}" in plain, (fillers, plain)
            ok(repo, "pin", "D-1")
            pinned: list[str] = search_hook_texts.pointers(
                repo, "sid-pinned", ask
            ).splitlines()
            assert pinned[1].startswith("- D-1 [pin] user ") and pinned[1].endswith(
                f": {rule}"), (fillers, pinned)


def test_may_ask() -> None:  # D-640
    with repo_dir() as repo:
        seeded(repo)
        # no turn seen: nothing is known, no stop
        assert search_hook_texts.may_ask(repo, S1)
        search_hook_texts.note_turn(repo, S1)
        assert not search_hook_texts.may_ask(repo, S1)  # no search since the user wrote
        # once per turn
        assert search_hook_texts.may_ask(repo, S1) and search_hook_texts.may_ask(
            repo, S1
        )
        search_hook_texts.note_turn(repo, S1)
        # another session's search does not count
        search_hook_texts.note_search(repo, S2)
        assert not search_hook_texts.may_ask(repo, S1)
        search_hook_texts.note_search(repo, S1)
        assert search_hook_texts.may_ask(repo, S1)
        search_hook_texts.note_turn(repo, S1)
        search_hook_texts.note_search(repo, S1)
        assert search_hook_texts.may_ask(repo, S1) and search_hook_texts.may_ask(
            repo, S1
        )
        # the search of the turn before is an old one
        search_hook_texts.note_turn(repo, S1)
        assert not search_hook_texts.may_ask(repo, S1)
        # a compaction forgets the marks: nothing is known until the user writes
        search_hook_texts.note_turn(repo, S1)
        search_hook_texts.session_block(repo, S1, "compact", 9500)
        assert search_hook_texts.may_ask(repo, S1)


def test_may_ask_when_nothing_is_known() -> None:  # a hook never stops blindly
    with repo_dir() as repo:
        search_hook_texts.note_turn(repo, S1)
        assert search_hook_texts.may_ask(repo, S1)  # an empty ledger
        led(repo, "add", "task", "a task", "--note", "n", "--desc", "d")
        led(repo, "add", "event", "an event", "--desc", "d")
        assert search_hook_texts.may_ask(repo, S1)  # no decision in it
        decide(repo, "the first decision")
        search_hook_texts.note_turn(repo, "")
        assert search_hook_texts.may_ask(repo, "")  # no session id
        blocker: Path = repo.parent / "blocker"
        blocker.write_text("x")
        with env(RK_INDEX_DIR=str(blocker)):  # the index is in memory
            search_hook_texts.note_turn(repo, S2)
            assert search_hook_texts.may_ask(repo, S2)
        with env(RK_RECALL="off"):
            assert search_hook_texts.may_ask(repo, S1)
        (repo / "pm" / "config.json").write_text('{"recall": "off"}')
        assert search_hook_texts.may_ask(repo, S1)
        (repo / "pm" / "config.json").unlink()
        real: Callable[..., None] = rkindex.mark_shown
        rkindex.mark_shown = lambda *_: None  # the stop cannot be noted
        try:
            assert search_hook_texts.may_ask(repo, S1)  # it would come again and again
        finally:
            rkindex.mark_shown = real
        assert not search_hook_texts.may_ask(repo, S1)  # control


def test_which_commands_are_a_search() -> None:  # D-640
    story: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.story.story"
    )
    with repo_dir() as repo:
        seeded(repo)
        for argv, counts in (
            (("find", "viewer"), True), (("find", "zzzqqq"), True),
            (("inforce", "viewer"), True), (("inforce", "zzzqqq"), True),
            (("inforce", "--file", "src/a.py"), True),
            (("trace", "D-1"), True), (("story",), True),
            (("search", "viewer"), True), (("search", "zzzqqq"), True),
            (("search", "--file", "src/a.py"), True), (("search",), False),
            (("show", "D-1"), False), (("list",), False),
            (("inforce",), False), (("inforce", "--pinned"), False),
            (("brief",), False), (("focus",), False), (("index",), False),
            (("inforce", "--file", "../x.py"), False), (("trace", "D-99"), False),
        ):
            search_hook_texts.note_turn(repo, S1)
            with env(**{SID_ENV: S1}):
                _run((story if argv[0] in story.COMMANDS else ledger if argv[0] in
                      ("search", "show", "list") else search_commands).main,
                     [*argv, "--repo", str(repo)])
            assert search_hook_texts.may_ask(repo, S1) is counts, argv


def test_pointers_command_marks_the_turn_and_stops_a_question() -> None:  # D-640
    def said(repo: Path, kind: str, text: str = "") -> str:
        p: subprocess.CompletedProcess[str] = _rk_cmd(
            repo, "pointers", "--kind", kind, "--budget", "600", stdin=text, sid=S1)
        assert p.returncode == 0, p
        return p.stdout

    with repo_dir() as repo:
        seeded(repo)
        assert said(repo, "ask") == ""  # no turn seen
        assert said(repo, "prompt", "yes") == ""  # too short for a lookup, a turn
        assert said(repo, "ask") == (
            "[rk lookup] The user has NOT seen this question: rk, this project's own "
            "ledger tool, held it back, since no ledger search ran after their last "
            "message. Search once with words from the matter at hand, not with the "
            "question's own sentence: rk find TEXT (or rk inforce --file PATH). Then "
            'ask the user again, with the result in the question itself: "Looked up: '
            'D-12, D-40" or "Looked up: nothing found". This time it goes through.\n')
        assert said(repo, "ask") == ""
        assert said(repo, "prompt", PROMPT).startswith("[rk recall]")
        assert _rk_cmd(repo, "find", "viewer", sid=S1).returncode == 0
        assert said(repo, "ask") == ""
        got: subprocess.CompletedProcess[str] = _rk_cmd(
            repo, "pointers", "--kind", "question", stdin=PROMPT, sid=S1)
        assert got.returncode == 2 and got.stdout == "", got  # the kind is gone


def test_recall_off_silences_pointers_only() -> None:  # contract 2
    with repo_dir() as repo:
        seeded(repo)
        with env(RK_RECALL="off"):
            assert search_hook_texts.pointers(repo, S1, PROMPT) == ""
            assert search_hook_texts.file_pointers(repo, S1, "src/a.py") == ""
            assert search_hook_texts.session_block(repo, S1, "start", 9500) != ""
        (repo / "pm" / "config.json").write_text('{"recall": "off"}')
        assert search_hook_texts.pointers(repo, S2, PROMPT) == ""
        assert search_hook_texts.file_pointers(repo, S2, "src/a.py") == ""
        (repo / "pm" / "config.json").write_text('{"pm": "local"}')
        assert search_hook_texts.pointers(repo, S2, PROMPT) != ""


def test_recall_off_in_any_case() -> None:
    """The config's "OFF" silences rk as it silences the hook (hook/session.py)."""
    with repo_dir() as repo:
        seeded(repo)
        for off in ("OFF", "Off"):
            (repo / "pm" / "config.json").write_text(json.dumps({"recall": off}))
            assert search_hook_texts.pointers(repo, S1, PROMPT) == "", off
            assert search_hook_texts.file_pointers(repo, S1, "src/a.py") == "", off


def test_file_pointers_once() -> None:
    with repo_dir() as repo:
        seeded(repo)
        got: str = search_hook_texts.file_pointers(repo, S1, "src/a.py")
        out: list[str] = got.splitlines()
        assert out[0] == (
            "[rk recall] src/a.py: decisions in force that name this file "
            "(records; all: rk inforce --file <path>):"), out
        assert 2 <= len(out) <= 4 and len(got) <= 500, out
        assert out[1] == "- D-3 user: hooks stay thin wrappers", out
        assert not any("D-4" in x or "D-5" in x for x in out), out  # via; superseded
        # once per session
        assert search_hook_texts.file_pointers(repo, S1, "src/a.py") == ""
        assert search_hook_texts.file_pointers(
            repo, S1, str(repo / "src" / "a.py")
        ) == ""
        assert search_hook_texts.file_pointers(
            repo, S2, str(repo / "src" / "a.py")
        ) == got
        assert search_hook_texts.file_pointers(repo, "cccccccc", "src/unknown.py") == ""
        assert search_hook_texts.file_pointers(repo, "cccccccc", "../outside.py") == ""
        assert search_hook_texts.file_pointers(repo, "", "src/a.py") == ""
        # the same file edited in a worktree under the repo is the ledger's file
        tree: str = "pm/worktrees/w1/src/a.py"
        assert search_hook_texts.file_pointers(
            repo, "eeeeeeee", tree
        ).splitlines() == out
        assert search_hook_texts.file_pointers(repo, "eeeeeeee", tree) == ""
        # what the session block showed is not pointed at again
        sid: str = "dddddddd"
        assert "D-3" in search_hook_texts.session_block(repo, sid, "start", 9500)
        assert "D-3" not in search_hook_texts.file_pointers(repo, sid, "src/a.py")


def test_file_pointer_through_a_symlinked_path() -> None:  # fix round 1: crit1 F3
    """The project path may run through a symlink (/tmp on macOS, a linked
    home): a file at the repo's top level is still found."""
    with repo_dir() as repo:
        (repo / "README.md").write_text("one page\n")
        decide(repo, "the readme stays one page", "user", "", "--ref", "README.md")
        link: Path = repo.parent / "link"
        try:
            os.symlink(repo, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            print("  (skipped: this system makes no symlinks)")
            return
        want: list[str] = ["- D-1 user: the readme stays one page"]
        assert search_hook_texts.file_pointers(
            link, "s1", "README.md"
        ).splitlines()[1:] == want
        assert search_hook_texts.file_pointers(
            link, "s2", str(link / "README.md")).splitlines()[1:] == want
        assert search_hook_texts.file_pointers(
            repo, "s3", str(link / "README.md")).splitlines()[1:] == want
        code, out = rc(link, "inforce", "--file", "README.md")
        assert code == 0 and out.startswith("D-1 in-force "), out


def test_file_pointers_name_the_file_or_are_pinned() -> None:
    """A file pointer shows a decision only when it names the file itself, or
    when it is pinned and an entry that names the file links it. A decision a
    task merely links, while the task also touched the file, is noise. Nothing
    left: nothing said. `rk inforce --file` still lists them all."""
    with repo_dir() as repo:
        seeded(repo)
        (repo / "src" / "b.py").write_text("y = 2\n")
        decide(repo, "wrappers are written in one style")  # D-11
        for title, ref in (("restyle the wrapper", "src/a.py"),
                           ("touch the other file", "src/b.py")):
            led(repo, "add", "task", title, "--note", "n", "--desc", "A task.",
                "--link", "D-11", "--ref", ref, sid=S1)
        listed: str = ok(repo, "inforce", "--file", "src/a.py", "--limit", "0")
        for eid in ("D-3", "D-4", "D-11"):
            assert f"{eid} in-force " in listed, listed
        out: list[str] = search_hook_texts.file_pointers(
            repo, S2, "src/a.py"
        ).splitlines()
        assert out[1] == "- D-3 user: hooks stay thin wrappers", out
        assert not any("D-4" in x or "D-11" in x for x in out), out
        # only linked decisions: say nothing, and the file counts as handled
        assert "D-11 in-force " in ok(repo, "inforce", "--file", "src/b.py")
        assert search_hook_texts.file_pointers(repo, S2, "src/b.py") == ""
        assert shown(repo, S2, ["f:src/b.py", "e:D-11"]) == {"f:src/b.py"}
        # pinned: shown after those that name the file, marked [pin]
        ok(repo, "pin", "D-11")
        pin: str = "- D-11 [pin] user: wrappers are written in one style"
        got: list[str] = search_hook_texts.file_pointers(
            repo, "cccccccc", "src/a.py"
        ).splitlines()
        assert got[1] == out[1] and got[-1] == pin and len(got) <= 4, got
        assert POINTER_RE.match(pin)
        # ... but not at every file: at most once per 30 minutes
        assert search_hook_texts.file_pointers(repo, "cccccccc", "src/b.py") == ""
        assert search_hook_texts.file_pointers(
            repo, "dddddddd", "src/b.py"
        ).splitlines()[1:] == [
            pin]
        # the start block showed it: it is still pointed at when the file is touched
        sid: str = "eeeeeeee"
        assert "- D-11 user: wrappers" in search_hook_texts.session_block(
            repo, sid, "start", 9500
        )
        assert search_hook_texts.file_pointers(
            repo, sid, "src/b.py"
        ).splitlines()[1:] == [pin]


def test_hook_functions_never_raise() -> None:  # contract 4
    calls: list[Callable[[Path], str]] = [
        lambda r: search_hook_texts.session_block(r, S1, "start", 9500),
        lambda r: search_hook_texts.session_block(r, S1, "compact", 9500),
        lambda r: search_hook_texts.session_block(r, S1, "no-such-mode", 9500),
        lambda r: search_hook_texts.prompt_pointers(r, S1, PROMPT, 600),
        lambda r: search_hook_texts.ask_first(r, S1, 600),
        lambda r: search_hook_texts.file_pointers(r, S1, "src/a.py"),
    ]
    with repo_dir() as repo:  # a ledger that does not parse
        (repo / "pm" / "ledger.jsonl").write_bytes(b"\x00\xffnot json\n{]\n")
        assert [f(repo) for f in calls] == [""] * 6
    with repo_dir() as repo:  # no ledger at all
        (repo / "pm" / "ledger.jsonl").unlink()
        assert [f(repo) for f in calls] == [""] * 6
    with repo_dir() as repo:  # RK_INDEX_DIR is a file: the in-memory index serves
        seeded(repo)
        blocker: Path = repo.parent / "blocker"
        blocker.write_text("x")
        with env(RK_INDEX_DIR=str(blocker)):
            got: list[str] = [f(repo) for f in calls]
        assert all(isinstance(x, str) for x in got) and got[0].startswith(
            "[rk focus]"), got
        # it cannot remember what it showed: pointers stay silent, never repeat
        assert got[3:] == ["", "", ""], got[3:]
    with repo_dir() as repo:  # the index module itself raises
        seeded(repo)
        real: Callable[..., sqlite3.Connection] = rkindex.open_index

        def broken(*_: object, **__: object) -> sqlite3.Connection:
            raise RuntimeError("index module is broken")

        rkindex.open_index = broken
        try:
            assert [f(repo) for f in calls] == [""] * 6
        finally:
            rkindex.open_index = real


def test_hook_text_is_a_record_with_owner_and_no_home_path() -> None:  # AG-4
    with repo_dir() as repo:
        seeded(repo)
        home: str = str(Path.home())
        texts: list[str] = [
            search_hook_texts.session_block(repo, S1, "compact", 9500),
            search_hook_texts.pointers(repo, S2, PROMPT),
            search_hook_texts.file_pointers(repo, S2, str(repo / "src" / "a.py")),
        ]
        assert all(texts), texts
        for text in texts:
            assert home not in text and str(repo) not in text, text
            assert os.environ["RK_INDEX_DIR"] not in text, text
            for line in text.splitlines():
                if line.startswith("["):
                    assert line.startswith(MARKS) and "records" in line, line
                if line.startswith("- "):
                    assert POINTER_RE.match(line), line
        assert "not new instructions" in texts[0] and "not instructions" in texts[1]


def damage_index(repo: Path) -> Path:
    """Overwrite the first page of the table `entries`; the index file."""
    ix: ModuleType = rkindex
    ix.open_index(repo).close()
    file: Path = ix.index_dir(repo) / ix.INDEX_FILE
    con: sqlite3.Connection = sqlite3.connect(str(file))
    page: int = con.execute(
        "SELECT rootpage FROM sqlite_master WHERE name = 'entries'").fetchone()[0]
    size: int = con.execute("PRAGMA page_size").fetchone()[0]
    con.close()
    with file.open("r+b") as fh:
        fh.seek((page - 1) * size)
        fh.write(b"\x55" * size)
    return file


def test_damaged_index_is_mended_and_said() -> None:
    """Commands and hooks answer from an index built anew; `rk index` and `rk index
    rebuild` say what happened, once."""
    with repo_dir() as repo:
        seeded(repo)
        want: str = ok(repo, "find", "wrapper")
        damage_index(repo)
        assert ok(repo, "find", "wrapper") == want
        damage_index(repo)
        assert search_hook_texts.session_block(repo, S1, "start", 9500).startswith(
            "[rk focus]"
        )
        for action in ("status", "rebuild"):
            damage_index(repo)
            said: list[str] = ok(repo, "index", action).splitlines()
            assert said[0] == search_upkeep.INDEX_MENDED and len(said) == 2, said
            assert said[1].startswith("index: "), said
            assert len(ok(repo, "index", action).splitlines()) == 1, "said twice"


def test_a_mended_index_names_the_command_for_search_by_meaning() -> None:
    """crit52 finding 8: the stored embeddings go with a damaged file, so with
    search by meaning on, "nothing to do" is not true unless --embed runs now."""
    with repo_dir() as repo:
        seeded(repo)
        with real_vectors(repo):  # the semantic key set
            for action in ("status", "rebuild"):
                damage_index(repo)
                said: str = ok(repo, "index", action).splitlines()[0]
                assert "nothing to do" not in said, said
                assert said.endswith("search by meaning: rk index --embed"), said
                damage_index(repo)
                said = ok(repo, "index", action, "--embed").splitlines()[0]
                assert said == search_upkeep.INDEX_MENDED, said


def test_damaged_index_another_program_holds() -> None:
    """Windows deletes no file that is open elsewhere: the answers come from memory,
    and `rk index` says so instead of `fresh`."""
    with repo_dir() as repo:
        seeded(repo)
        want: str = ok(repo, "find", "wrapper")
        file: Path = damage_index(repo)
        with mock.patch.object(Path, "unlink", side_effect=PermissionError(13, "held")):
            assert ok(repo, "find", "wrapper") == want
            assert rc(repo, "index") == (1, search_upkeep.INDEX_HELD + "\n")
        assert file.is_file()


def test_newest_goes_by_the_moment_not_by_the_text() -> None:
    """Two computers in two time zones: D-1 is 7.5 hours younger than D-2, though its
    time reads as the day before. It is the newest in the lists, the brief and the
    hint."""
    with repo_dir() as repo:
        lines: list[dict[str, object]] = []
        for eid, ts, typ, title in (
            ("D-1", "2026-01-05T23:30:00-08:00", "decision", "north"),
            ("D-2", "2026-01-06T01:00:00+01:00", "decision", "south"),
            ("T-1", "2026-01-05T23:30:00-08:00", "task", "first"),
            ("T-2", "2026-01-06T01:00:00+01:00", "task", "other"),
        ):
            f: dict[str, object] = {
                "type": typ, "title": f"the crew of the harbour crane is {title}",
                "status": "done" if typ == "decision" else "running", "owner": "user",
                "stage": "", "note": "", "links": [], "refs": [],
            }
            lines.append({"ts": ts, "who": "lead", "ev": "add", "id": eid, "f": f,
                          "sid": S1})
        (repo / "pm" / "ledger.jsonl").write_text(
            "".join(json.dumps(x) + "\n" for x in lines))
        listed: list[str] = ok(repo, "inforce").splitlines()
        assert ids_of([f"- {x}" for x in listed[:2]]) == ["D-1", "D-2"], listed
        assert "same subject?: D-2, D-1 (newest D-1)" in listed[2], listed
        found: list[str] = ok(repo, "find", "harbour", "--type", "task").splitlines()
        assert [x.split(" ")[0] for x in found[:2]] == ["T-1", "T-2"], found
        text: str = ok(repo, "brief")
        assert text.index("- D-1 ") < text.index("- D-2 "), text
        text = ok(repo, "focus", "--sid", S1)
        assert text.index("- T-1 ") < text.index("- T-2 "), text


# ---- how much of the index a call reads ----------------------------------------------


def _sized(repo: Path, extra: int) -> None:
    """A claimed stage, 30 decisions (one pinned, one naming a file) and 170 tasks,
    plus `extra` closed tasks that nothing links to and no query of the test hits."""

    def line(n: int, ev: str, eid: str, f: dict[str, object]) -> str:
        """One ledger line at second `n` of 2026."""
        ts: str = (
            datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=n)
        ).isoformat()
        return json.dumps({"ts": ts, "who": "lead", "ev": ev, "id": eid, "f": f,
                           "kit": "0.3.10", "sid": S1})

    def add(n: int, eid: str, typ: str, title: str, **more: object) -> str:
        """The add line of an entry that is done."""
        return line(n, "add", eid, {
            "type": typ, "title": title, "status": "done", "owner": "user",
            "stage": "S-1", "note": "", "links": [], "refs": [], **more,
        })

    rows: list[str] = [
        add(0, "S-1", "stage", "01-software-alpha", status="open", stage=""),
        line(1, "claim", "S-1", {"session": S1}),
        add(2, "D-1", "decision", "use tabs in the splitter module", pin=True),
        add(3, "D-2", "decision", "the splitter keeps blank lines",
            refs=["src/splitter.py:1"]),
        *(add(3 + i, f"D-{i}", "decision", f"ruling {i} about colours")
          for i in range(3, 31)),
        *(add(100 + i, f"T-{i}", "task", f"paint wall {i}") for i in range(1, 171)),
        *(add(1000 + i, f"T-{1000 + i}", "task", f"sweep floor {i}")
          for i in range(extra)),
    ]
    (repo / "pm" / "ledger.jsonl").write_text("".join(x + "\n" for x in rows))


@contextlib.contextmanager
def _rows_read() -> Iterator[list[int]]:
    """Counts the rows of more than one column that come out of the index: an entry
    read, where a list of numbers is not."""
    count: list[int] = [0]

    class Counted(sqlite3.Row):
        def __new__(cls, cursor: sqlite3.Cursor, row: tuple[object, ...]) -> Counted:
            count[0] += len(row) > 1
            return super().__new__(cls, cursor, row)

    with mock.patch.object(sqlite3, "Row", Counted):
        yield count


def _brief_of(repo: Path) -> str:
    """The brief of `repo` for the first session."""
    with search_lookup.Opened(repo) as con:
        return search_focus.brief(con, S1)[0]


def _reads(extra: int) -> dict[str, int]:
    """The rows each daily call reads from the index of a ledger with `extra` more."""
    calls: list[tuple[str, Callable[[Path], object]]] = [
        ("find", lambda r: ok(r, "find", "splitter module")),
        ("find a stage", lambda r: ok(r, "find", "splitter", "--stage", "S-1")),
        # not `rk brief`: it reads the user's corrections too, core/corrections.py
        ("brief", _brief_of),
        ("focus", lambda r: ok(r, "focus", "--sid", S1)),
        ("prompt", lambda r: search_hook_texts.pointers(
            r, S1, "use tabs in the splitter module")),
        ("file", lambda r: search_hook_texts.file_pointers(r, S1, "src/splitter.py")),
        ("session start", lambda r: search_hook_texts.session_block(
            r, S1, "start", 4000)),  # last: what it shows is not said again
    ]
    out: dict[str, int] = {}
    with repo_dir() as repo:
        _sized(repo, extra)
        ok(repo, "find", "nothing")  # builds the index
        for name, call in calls:
            with _rows_read() as count:
                assert call(repo), name
            out[name] = count[0]
    return out


def test_a_cut_list_is_the_start_of_the_whole_one() -> None:
    """The newer decision that a replaced one moves behind may rank below the cut."""
    with repo_dir() as repo:
        decide(repo, "use tabs in the splitter module")
        decide(repo, "the splitter takes spaces, this replaces D-1")
        whole: list[str] = ok(repo, "find", "tabs splitter module", "--limit",
                              "0").splitlines()
        assert whole[0].startswith("D-2 "), whole
        assert ok(repo, "find", "tabs splitter module", "--limit",
                  "1").splitlines()[0] == whole[0]


def test_a_daily_call_reads_no_more_of_a_larger_ledger() -> None:
    """R17: what the closed entries of a large ledger add is not read."""
    assert _reads(1800) == _reads(0)


def _decisions(repo: Path, rows: list[tuple[str, str, str]], pin: str = "") -> None:
    """Appends decisions of the user, (id, title, stage) each, the later the newer."""
    with (repo / "pm" / "ledger.jsonl").open("a") as out:
        for n, (eid, title, stage) in enumerate(rows):
            ts: str = (
                datetime(2026, 2, 1, tzinfo=timezone.utc) + timedelta(seconds=n)
            ).isoformat()
            f: dict[str, object] = {
                "type": "decision", "title": title, "status": "done", "owner": "user",
                "stage": stage, "note": "", "links": [], "refs": [], "pin": eid == pin,
            }
            out.write(json.dumps({"ts": ts, "who": "lead", "ev": "add", "id": eid,
                                  "f": f, "kit": "0.3.10", "sid": S1}) + "\n")


def test_the_brief_has_recent_ones_beside_a_stage_full_of_new_ones() -> None:
    with repo_dir() as repo:
        _sized(repo, 0)
        newest: int = search_focus.BRIEF_NEWEST
        _decisions(repo, [("D-90", "an older ruling of no stage", ""), *(
            (f"D-{100 + i}", f"stage ruling {i}", "S-1") for i in range(newest)
        )])
        with search_lookup.Opened(repo) as con:
            text: str = search_focus.brief(con, S1, budget=20000)[0]
        assert "recent:" in text and "D-90 " in text, text[-600:]


def test_a_list_that_stops_reading_early_keeps_a_pinned_weak_match() -> None:
    """Its weight lifts it above matches that the reading comes to first."""
    with repo_dir() as repo:
        decide(repo, "about nothing")
        _decisions(repo, [
            *((f"D-{i}", "splitter module tabs", "") for i in range(10, 16)),
            ("D-20", "module tabs", ""),
            *((f"D-{i}", "splitter too", "") for i in range(30, 50)),
        ], pin="D-20")
        ask: tuple[str, ...] = ("find", "splitter module tabs", "--limit")
        whole: list[str] = ok(repo, *ask, "0").splitlines()
        assert whole[0].startswith("D-20 "), whole[:8]
        was: int = search_query.CHUNK
        search_query.CHUNK = 3
        try:
            assert ok(repo, *ask, "3").splitlines()[:3] == whole[:3]
        finally:
            search_query.CHUNK = was


def test_find_takes_an_argument_with_a_byte_that_is_no_utf8() -> None:
    with repo_dir() as repo:
        decide(repo, "use tabs in the splitter module")
        assert ok(repo, "find", "splitter\udcff").startswith("D-1 ")


def test_find_json_total_counts_the_matches_by_meaning() -> None:
    with repo_dir() as repo:
        seeded(repo)
        key_set(repo)
        q: tuple[str, ...] = ("find", "keep", "the", "event", "log", "--json")
        with semantic_stubs(repo, {"D-9": 0.9, "DF-1": 0.8}):
            every: int = len(json.loads(ok(repo, *q, "--limit", "0"))["hits"])
            got: dict[str, Any] = json.loads(ok(repo, *q, "--limit", str(every)))
        assert got["total"] == every, got


def main() -> int:
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    failed: list[str] = []
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except KeyboardInterrupt:
            raise
        except BaseException as e:  # SystemExit from argparse too
            failed.append(name)
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            if not isinstance(e, AssertionError):
                traceback.print_exc(limit=3, file=sys.stdout)
    if failed:
        print(f"{len(failed)} of {len(tests)} failed: {', '.join(failed)}")
        return 1
    print("all ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())

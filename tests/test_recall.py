#!/usr/bin/env python3
"""Tests for the lookup (ledger/search, operations/entries/pins.py): pin / unpin, the lookup
commands' line shapes, the session brief and focus, and the functions the hooks
call (design-v03 v2 with the lead's calls page, lane CORE-B). Every ledger here
is synthetic.
Run: python3 -I test_recall.py (prints PASS/FAIL per test)."""

from __future__ import annotations

import argparse
import builtins
import contextlib
import errno
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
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
import ledger_lines  # noqa: E402
import test_stand_in as stand  # noqa: E402

RK_PY: Path = stand.SCRIPTS / "rk.py"
# loaded by path, rk.py makes the package known
_spec: ModuleSpec | None = importlib.util.spec_from_file_location("rk", RK_PY)
assert _spec is not None and _spec.loader is not None
rk: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rk)
ledger: ModuleType = rk.ledger.cli
ledger_record: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.operations.stages.record"
)
reading_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.reading"
)
writing_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.writing"
)
hook_base: ModuleType = importlib.import_module("research_kit.scripts.hook.base")
recall: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.lookup"
)
search_commands: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.cli"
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
rkindex: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.sqlite.database"
)
current_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.sqlite.current"
)
hook_texts_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.hook_texts"
)
transform_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.sqlite.transform"
)
hook_const: ModuleType = importlib.import_module("research_kit.scripts.hook.constants")
kit_const: ModuleType = importlib.import_module("research_kit.scripts.constants")

SID_ENV: str = "CLAUDE_CODE_SESSION_ID"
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
def repo_dir(weeks: bool = True) -> Iterator[Path]:
    """A temp repo with an empty ledger, in weekly files unless `weeks` is False,
    pm/kinds/ and its own RK_INDEX_DIR."""
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d).resolve()
        repo: Path = root / "repo"
        (repo / "pm" / "kinds").mkdir(parents=True)
        if weeks:
            ledger_lines.init(repo)
        else:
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
    # no Mock: it would keep the entries it is called with, and the index open with them
    with env(**({SID_ENV: sid} if sid else {})), mock.patch.object(
        ledger_record, "opening_fields", lambda *_: {}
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
    return [json.loads(x) for x in ledger_lines.read(repo) if x.strip()]


def by_hand(repo: Path, *lines: str) -> None:
    """Adds lines written by hand to the ledger in weekly files."""
    ledger_lines.append(
        repo, *ledger_lines.in_weeks(lines, ledger_lines.read(repo))
    )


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
    return reading_mod.open_index(repo)


def shown(repo: Path, sid: str, keys: list[str]) -> set[str]:
    """Those of `keys` the index holds as shown to `sid`."""
    con: object = index_of(repo)
    try:
        got: set[str] = hook_texts_mod.shown(con, sid, keys)
        return got
    finally:
        con.close()  # type: ignore[attr-defined]


def mark(repo: Path, sid: str, keys: list[str]) -> None:
    con: object = index_of(repo)
    try:
        hook_texts_mod.mark_shown(con, sid, keys)
    finally:
        con.close()  # type: ignore[attr-defined]


def ids_of(lines: list[str]) -> list[str]:
    """The entry ids of the `- <ID> ...` lines, in order."""
    return [x.split(" ")[1] for x in lines if x.startswith("- ")]


# ---- no index needed ------------------------------------------------------------


# ---- pin / unpin ------------------------------------------------------------------


def test_pin_is_a_set_event_with_a_boolean() -> None:  # contract 1
    with repo_dir() as repo:
        decide(repo, "first rule", sid="")
        ok(repo, "pin", "D-1", sid=S1)
        ev: dict[str, object] = events(repo)[-1]
        assert ev["ev"] == "set" and ev["id"] == "D-1" and ev["f"] == {"pin": True}, ev
        assert ev["sid"] == S1 and ev["who"] == "lead" and "kit" in ev, ev
        ok(repo, "unpin", "D-1", "--note", "no longer standing", "--who", "exp1")
        ev = events(repo)[-1]
        assert ev["f"] == {"pin": False}, ev
        assert ev["more"] == {"note": "no longer standing"}, ev
        assert ev["who"] == "exp1", ev
        assert all(e["ev"] in ("add", "set") for e in events(repo))
        assert reading_mod.load(repo)["D-1"].extra["pin"] is False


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
        ok(repo, "pin", "D-1", "--correction")  # replaced, it leaves the list
        led(repo, "supersede", "D-1", "another rule", "--owner", "user", "--desc", "D.")
        assert "rk corrections" not in begin(repo) + ok(repo, "brief")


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
        code, out = rc(repo, "pin", "D-4", "D-3")  # nor does it lead the brief
        assert code == 1 and "D-3" in out and "rk add decision" in out, out
        assert len(events(repo)) == n
        ok(repo, "unpin", "D-3")
        # an entry of an older rk can lack a part: the refusal names the command
        writing_mod.append(repo, lambda s: [rk.ledger.project.session.make_event(
            "lead", "set", "D-4", {"because": ""})])
        code, out = rc(repo, "pin", "D-4", "--correction")
        assert code == 1 and "--because" in out, out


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
        writing_mod.append(repo, lambda s: [rk.ledger.project.session.make_event(
            "lead", "set", "D-1", {"owner": "lead"})])
        assert "rk corrections" not in begin(repo) + ok(repo, "brief")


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


def test_find_limit_footer_and_filters() -> None:
    with repo_dir() as repo:
        seeded(repo)
        out: list[str] = ok(repo, "find", "wrapper", "--limit", "1").splitlines()
        assert len(out) == 2, out
        m: re.Match[str] | None = re.fullmatch(
            r"1 of (\d+) \(--limit 0: all; --explain: matched terms\)", out[1])
        assert m is not None and int(m.group(1)) >= 3, out
        # short options as in rk list
        assert ok(repo, "find", "wrapper", "--li", "1").splitlines() == out
        # a command that only reads does not speak of what it may have logged
        broken: mock.Mock = mock.Mock(side_effect=OSError(errno.EIO, "injected"))
        with mock.patch.dict(search_commands.HANDLERS, {"find": broken}):
            code, said = rc(repo, "find", "wrapper")
        assert code == 1 and "injected" in said and "rk recent" not in said, said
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
        code, err = rc(repo, "find", "viewer", "--stage", "T-1")
        assert code == 1 and "T-1 is of type task, not a stage" in err, err
        for bad in (("--type", "foo"), ("--limit", "-3")):
            assert rc(repo, "find", "viewer", *bad)[0] == 1, bad
        named: str = ok(repo, "find", "what did T-1 do to the wrapper")
        assert named.startswith("T-1 "), named
        decide(repo, "the ui stays plain")
        assert " the ui stays plain" in ok(repo, "find", "ui")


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


SETUP: str = "leaf-ir-int8"
MODEL: str = "leaf-ir-int8@1a2b3c4d"  # the store folder's name
UNSUPPORTED: str = "meaning-based search needs onnxruntime 1.32: not available on"
HEAVY: tuple[str, ...] = (
    "research_kit.scripts.ledger.persistence.sqlite.vectors",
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
        "ledger.search.semantic": sem, "ledger.search.model": vx,
        "ledger.persistence.sqlite.vectors": vx
    }):
        yield calls


def test_hook_paths_never_load_the_semantic_modules() -> None:  # arch3 R2, D-303
    with repo_dir() as repo:
        seeded(repo)
        key_set(repo)
        for name in ("search.semantic", "persistence.sqlite.vectors"):
            stand.forget(f"ledger.{name}")
        for name in ("onnxruntime", "tokenizers", "numpy"):
            sys.modules.pop(name, None)
        with imports() as loaded:
            assert search_hook_texts.pointers(repo, S2, PROMPT)
            assert search_hook_texts.session_block(repo, S1, "start", 9500)
            assert ok(repo, "index", "status").startswith("index: ")
        assert not {
            "research_kit.scripts.ledger.search.semantic",
            "research_kit.scripts.ledger.persistence.sqlite.vectors",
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
        con: sqlite3.Connection = reading_mod.open_index(repo)
        try:
            docs: list[tuple[str, str]] = transform_mod.docs(con)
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
        with semantic_stubs(repo, {}):  # nothing close is no reason
            assert "semantic:" not in ok(repo, "find", *q, "--explain")
        with semantic_stubs(repo, {}, why="model files missing"):
            assert "semantic: model files" in find_stderr(repo, *q, "--explain")[0]
        with semantic_stubs(repo, {"D-9": 0.9}, fail="provider"):
            assert find_stderr(repo, *q)[1] == ""
        (repo / "pm" / "config.json").write_text('{"pm": "tracked"}', encoding="utf-8")
        with semantic_stubs(repo, {"D-9": 0.9}, why="never asked"):
            assert find_stderr(repo, *q) == (plain, "")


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
        wt: Path = repo.parent / "wt"  # a worktree outside the project
        wt.mkdir()
        (wt / ".git").write_text(f"gitdir: {repo}/.git/worktrees/wt\n")
        for top in (repo, wt):  # an absolute path names the file, also in a question
            assert "D-3 " in ok(repo, "find", str(top / "src" / "a.py")), top
        assert "D-3 " not in ok(repo, "find", "/elsewhere/src/a.py")
        asked: str = f"{repo}/src/a.py please look at it"
        assert "- D-3 " in search_hook_texts.pointers(repo, S1, asked)
        here: str = os.getcwd()
        os.chdir(repo / "src")
        try:
            typed: str = led(repo, "search", "--file", "a.py")
        finally:
            os.chdir(here)
        assert typed.startswith("file: src/a.py\n") and "D-3 " in typed, typed
        assert ok(repo, "inforce", "--file", "src/none.py").startswith(
            "no match for: --file src/none.py;")
        code, err = rc(repo, "inforce", "--file", "../outside.py")
        assert code == 1 and err.startswith("error: --file ../outside.py"), err
        raw: dict[str, object] = json.loads(
            ok(repo, "inforce", "--file", "src/a.py", "--json"))
        whys: dict[str, str] = {
            h["id"]: h["why"] for h in raw["hits"]}  # type: ignore[union-attr]
        assert whys["D-3"] == "ref" and whys["D-4"] == "via T-1", whys


# ---- brief, focus -----------------------------------------------------------------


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
        db: sqlite3.Connection = reading_mod.open_index(repo)
        try:  # one line short: a list of one gives its line and counts it
            short: int = len("\n".join(out)) - 1
            assert "\n+1: rk " in search_focus.focus(db, S1, short)
            assert search_focus.focus(db, S1, 1) == ""
        finally:
            db.close()
        after: list[str] = ok(repo, "focus", "--sid", S1, "--compact").splitlines()
        assert after[0].startswith("[rk focus] session aaaaaaaa (") and (
            "after a compact" in after[0] and "is unknown" in after[0]), after[0]
        assert [*map(stand.unaged, after[1:])] == [*map(stand.unaged, out[1:])]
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


# ---- the functions the hooks call -------------------------------------------------


def test_session_block_modes() -> None:
    with repo_dir() as repo:
        seeded(repo)
        start: str = search_hook_texts.session_block(repo, S1, "start", 9500)
        same: str = stand.unaged(start)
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
        again: str = search_hook_texts.session_block(repo, S1, "start", 9500)
        assert stand.unaged(again) == same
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
        again = search_hook_texts.session_block(repo, S1, "clear", 9500)
        assert stand.unaged(again) == same
        assert shown(repo, S1, ["e:T-1"]) == set()
        assert shown(repo, S2, ["e:D-1"]) == set()  # another session: untouched
        heads: list[str] = [x for x in lines if x.startswith("[")]
        assert [x.split("]")[0] for x in heads] == [
            "[rk focus", "[rk anchor", "[rk brief", "[rk lookup"], heads
        assert all("records" in x for x in heads), heads


def _session() -> ModuleType:
    """session.py (rk session-start, rk pointers) as rk.py loads it; its recall calls
    go to the `recall` module of this test."""
    return importlib.import_module("research_kit.scripts.hook.start_text")


def _shown_rows(repo: Path) -> int:
    con: sqlite3.Connection = reading_mod.open_index(repo)
    try:
        return int(con.execute("SELECT count(*) FROM shown").fetchone()[0])
    finally:
        con.close()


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
        assert "- D-3 " in search_hook_texts.pointers(
            repo, "99999999", "please look at src/a.py again"
        )
        # one matched term is not enough, also in the title of a pinned decision
        assert search_hook_texts.pointers(
            repo, "ffffffff", "tell me about the repo layout"
        ) == ""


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
    assert len(reading_mod.load(repo)) == 60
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


PUSH_RULE: str = "agents never push to the main branch"
PUSH_ASK: str = "can the agents push to the main branch today?"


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
        real: Callable[..., None] = hook_texts_mod.mark_shown
        hook_texts_mod.mark_shown = lambda *_: None  # the stop cannot be noted
        try:
            assert search_hook_texts.may_ask(repo, S1)  # it would come again and again
        finally:
            hook_texts_mod.mark_shown = real
        assert not search_hook_texts.may_ask(repo, S1)  # control


def test_while_another_session_holds_the_index() -> None:
    """The index lacks a line and another session has it: the hooks still name the
    decisions, those they have told only once, and what needs the vectors says why it
    has none. Where no file can be had the hooks say nothing."""
    semantic: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.search.semantic"
    )
    with repo_dir() as repo:
        seeded(repo)
        file: str = "src/a.py"
        assert search_hook_texts.pointers(repo, S1, PROMPT)
        assert search_hook_texts.file_pointers(repo, S1, file)
        reading_mod.open_index(repo).close()
        by_hand(repo, json.dumps({
            "ts": "2026-12-26T10:00:00+01:00", "ev": "add", "id": "T-90",
            "type": "task", "title": "one more", "status": "open", "desc": "d",
        }))
        folder: Path = rkindex.index_dir(repo)
        holder: sqlite3.Connection = sqlite3.connect(
            folder / rkindex.INDEX_FILE, isolation_level=None
        )
        with contextlib.closing(holder):
            holder.execute("BEGIN IMMEDIATE")
            assert "- D-8 " in search_hook_texts.pointers(repo, S2, PROMPT)
            assert "- D-3 " in search_hook_texts.file_pointers(repo, S2, file)
            assert search_hook_texts.pointers(repo, S1, PROMPT) == ""  # told before
            assert search_hook_texts.file_pointers(repo, S1, file) == ""
            search_hook_texts.note_turn(repo, S2)
            assert search_hook_texts.may_ask(repo, S2)  # no stop that is not kept
            assert semantic._vectors_line(repo, folder) == f"vectors: {semantic.HELD}"
            assert search_find._embedded(repo, folder) == (None, semantic.HELD)
        blocker: Path = repo.parent / "blocker"
        blocker.write_text("x")
        with env(RK_INDEX_DIR=str(blocker)):
            assert search_hook_texts.pointers(repo, S2, PROMPT) == ""
            assert search_hook_texts.file_pointers(repo, S2, file) == ""
            assert search_find._embedded(repo, folder) == (None, semantic.NO_FOLDER)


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


def unseen_damage(repo: Path, page: int = 0) -> None:
    """Damages a page of the index, by itself the first of the table `entries`, as a
    disk does: size and time stay as they were."""
    file: Path = rkindex.index_dir(repo) / rkindex.INDEX_FILE
    con: sqlite3.Connection = sqlite3.connect(str(file))
    page = page or con.execute(
        "SELECT rootpage FROM sqlite_master WHERE name = 'entries'").fetchone()[0]
    size: int = con.execute("PRAGMA page_size").fetchone()[0]
    con.close()
    st: os.stat_result = file.stat()
    with file.open("r+b") as fh:
        fh.seek((page - 1) * size)
        fh.write(b"\x55" * size)
    os.utime(file, ns=(st.st_atime_ns, st.st_mtime_ns))


@contextlib.contextmanager
def damaged_after_open(repo: Path, other: bool) -> Iterator[None]:
    """The first open in the block finds a sound file, which is damaged before the first
    read; with `other` a second session has built it anew by then."""
    real: Callable[[sqlite3.Connection], None] = rkindex.schema

    def schema(con: sqlite3.Connection) -> None:
        """`schema`, the last step of an open, and the damage."""
        real(con)
        rkindex.schema = real
        unseen_damage(repo)
        if other:
            file: Path = rkindex.index_dir(repo) / rkindex.INDEX_FILE
            os.utime(file)  # the second session has a reason to look
            reading_mod.open_index(repo).close()
        con.execute("PRAGMA shrink_memory")  # forgets the pages it has read

    rkindex.schema = schema
    try:
        yield
    finally:
        rkindex.schema = real


def reads(repo: Path, sid: str) -> dict[str, Callable[[], str]]:
    """What reads the index and changes nothing, by name; `sid` was shown nothing."""
    return {
        "find": lambda: ok(repo, "find", "wrapper"),
        "brief": lambda: ok(repo, "brief"),
        "focus": lambda: ok(repo, "focus", "--sid", S1),
        "list": lambda: led(repo, "list"),
        "show": lambda: led(repo, "show", "D-6", "T-1"),
        "search": lambda: led(repo, "search", "wrapper"),
        "recent": lambda: led(repo, "recent"),
        "a prompt": lambda: search_hook_texts.pointers(repo, sid, PROMPT),
        "a start": lambda: search_hook_texts.session_block(repo, S1, "start", 9500),
        "a file": lambda: search_hook_texts.file_pointers(
            repo, sid, str(repo / "src" / "a.py")),
    }


def test_damage_met_in_the_middle_still_gives_the_answer() -> None:
    """The file is damaged after the open, or before it so that nobody can see it: each
    command and hook gives the answer of a sound index, and leaves one behind, also on
    Windows, which deletes no open file."""
    ways: list[str] = ["before", "after"]
    if sys.platform != "win32":
        ways.append("another session")
    bad: list[str] = []
    for name in reads(Path(), ""):
        for way in ways:
            system: contextlib.AbstractContextManager[None] = (
                contextlib.nullcontext() if way == "another session"
                else ledger_lines.open_files_stay()
            )
            with repo_dir() as repo, system:
                seeded(repo)
                want: list[str] = [reads(repo, "before")[name]()]
                assert want[0], name
                reading_mod.open_index(repo).close()  # empties the write-ahead log
                if way == "before":
                    unseen_damage(repo)
                    got: str = reads(repo, "now")[name]()
                else:
                    with damaged_after_open(repo, way != "after"):
                        try:
                            got = reads(repo, "now")[name]()
                        except AssertionError as e:
                            got = str(e)
                damaged: bool = rkindex.damaged(repo)
                want.append(reads(repo, "later")[name]())  # an age may have grown
                if got not in want or damaged:
                    bad.append(f"{name}, {way}: damaged {damaged}: {got[:90]!r}")
    assert not bad, "\n".join(bad)
    with repo_dir() as repo:
        seeded(repo)
        sound: str = ok(repo, "find", "wrapper")
        reading_mod.open_index(repo).close()
        (rkindex.index_dir(repo) / rkindex.INDEX_FILE).write_bytes(b"no base" * 900)
        assert ok(repo, "find", "wrapper") == sound and not rkindex.damaged(repo)


def through_rk(repo: Path, *argv: str) -> tuple[int, str, str]:
    """One command as rk's main runs it: exit code, stdout, stderr."""
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "argv", ["rk", *argv, "--repo", str(repo)]):
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code: int = rk.main()
    return code, out.getvalue(), err.getvalue()


def test_a_command_that_breaks_off_after_its_write_says_so() -> None:
    """The line is in the ledger, then the index cannot be read, or rk meets a fault of
    its own: no traceback, the user reads not to repeat it, and it counts as done. An
    item of the inbox is taken, so that nobody takes it twice."""
    add: tuple[str, ...] = ("add", "event", "a new one", "--desc", "d.")
    take: tuple[str, ...] = ("inbox", "take", "I-1", "--desc", "d.")
    faults: list[type[Exception]] = [sqlite3.DatabaseError, KeyError]
    for argv, where, name in (
        (add, "operations.entries.add", "_where"), (take, "operations.entries.add", "_where"),
        (("set", "T-1", "--note", "x"), "operations.entries.rests_on", "say_marks"),
    ):
        module: ModuleType = importlib.import_module(
            f"research_kit.scripts.ledger.{where}")
        for fault in faults + [OSError] * (name == "_where"):
            # no Mock: it would keep what it is called with, and the index open with it
            def breaks(*_: object, kind: type[Exception] = fault) -> None:
                """Ends the command."""
                raise kind("T-1")

            with repo_dir() as repo:
                seeded(repo)
                (repo / "pm" / "inbox.jsonl").write_text(json.dumps({
                    "ts": "2026-12-20T10:00:00+00:00", "who": "user", "ev": "add",
                    "id": "I-1", "f": {
                        "type": "debt", "title": "t", "text": "do it", "links": []},
                }) + "\n")
                before: int = len(events(repo))
                with mock.patch.object(module, name, breaks):
                    code, _, err = through_rk(repo, *argv)
                assert len(events(repo)) == before + 1, argv
                assert code == 0 and "Do not repeat the command" in err, (argv, err)
                if argv == take:
                    assert "I-1" not in through_rk(repo, "inbox")[1]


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
    by_hand(repo, *rows)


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
        # not `rk brief`: it reads the user's corrections too, core/entry_types/corrections.py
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


def test_a_daily_call_reads_no_more_of_a_larger_ledger() -> None:
    """R17: what the closed entries of a large ledger add is not read."""
    assert _reads(1800) == _reads(0)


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

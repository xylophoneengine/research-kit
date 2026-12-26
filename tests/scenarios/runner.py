"""Scenario runner: plays whole sessions (rk commands, hook calls, hand edits) in a
temp repo with real processes and checks what an agent would see. Stdlib only, Python
3.9+, macOS / Linux / Windows. Imported by test_scenarios.py; see README.md.

A scenario is a dict (SCENARIO in a scenarios/s*.py file); the format is in README.md.
The runner only ever works inside a temp dir it makes itself: every rk call gets that
repo (cwd and --repo), every hook call that repo as CLAUDE_PROJECT_DIR, and every step
RK_INDEX_DIR inside the temp dir. It never reads or writes the checkout it lives in
(except its own scenario and fixture files, read-only).
"""

from __future__ import annotations

import argparse
import copy
import glob
import importlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import stat
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, overload

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tests/
ledger_lines = importlib.import_module("ledger_lines")  # no checker finds tests/

PROJECT: str = "0123456789abcdef"  # the ledger of a scenario is in weekly files

HERE: Path = Path(__file__).resolve().parent
PLUGIN: Path = HERE.parents[1] / "adapters" / "plugin"  # of the clone it lives in
OUT_CAP: int = 9500  # design R10: the kit's ceiling for one hook output (host cap 10k)
DEFAULT_TIMEOUT_S: float = 30.0
HUNG: int = -999  # returncode of a step killed at its timeout
SESSION_ENV: str = "CLAUDE_CODE_SESSION_ID"
# hook name -> the event of `rk hook <event>` and of the launcher hooks/rk-hook.sh
# (0.3.2, D-421: one entry; pre-tool picks the guard by tool_name)
HOOKS: dict[str, str] = {
    "handoff-start": "start",
    "handoff-pre": "pre-compact",
    "handoff-post": "post-compact",
    "prompt": "prompt",
    "guard-delete": "pre-tool",
    "ledger-guard": "pre-tool",
}
STEP_KEYS: frozenset[str] = frozenset({
    "do", "as", "argv", "cwd", "expect", "name", "stdin", "env", "via", "save",
    "repeat", "timeout_s", "global", "path", "append", "write", "replace", "steps",
    "label", "repo_flag",
})
EXPECT_KEYS: frozenset[str] = frozenset({
    "exit", "out_has", "out_lacks", "out_re", "out_empty", "out_max_chars",
    "out_max_lines", "err_empty", "err_has", "max_s", "decision", "reason_has",
    "context_has", "ledger", "files", "same_as", "all_exit",
    "out_bytes_max", "out_lines_max", "ms_max",  # the plan's names (bytes / ms)
})
LEDGER_KEYS: frozenset[str] = frozenset({
    "lines", "parses", "ids", "unique_ids", "status", "events", "sid_on", "no_event",
    "unchanged",
})
SCENARIO_KEYS: frozenset[str] = frozenset({
    "id", "title", "tags", "source", "needs", "budget_s", "setup", "steps", "via",
    "variants", "_error",
})
SETUP_KEYS: frozenset[str] = frozenset({"preset", "git", "worktree", "one_file"})
PRESET_KEYS: frozenset[str] = frozenset({"fixture", "big", "ledger_file", "cut_at"})
TAGS: frozenset[str] = frozenset({"current", "target"})
BASE_ENV: tuple[str, ...] = (
    "PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "SystemDrive", "WINDIR", "COMSPEC",
    "PATHEXT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL",
)


class ScenarioError(Exception):
    """The scenario itself is wrong (bad key, missing fixture, setup failed)."""


@dataclass
class Result:
    """How one scenario ended."""

    id: str
    title: str
    status: str  # pass | fail | xfail | xpass | skip
    reason: str = ""
    report: str = ""
    elapsed: float = 0.0
    prompt_times: list[float] = field(default_factory=list)
    kept: str | None = None
    trace: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)


@dataclass
class Out:
    """What one process gave back, with the command and env to print on a failure."""

    rc: int
    out: str
    err: str
    secs: float
    cmd: str
    env: str


# ---- small helpers ----------------------------------------------------------------


def _timed() -> bool:
    """Are limits in seconds checked? They come from a known computer; on GitHub's
    machines (ci_suites.py sets the variable) they would say nothing about rk."""
    return "RK_NO_TIME_LIMITS" not in os.environ


def session_id(name: str) -> str:
    """The fixed, valid UUID of a named session ("A", "B", ...)."""
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, "rk-scenario-" + name))


def core_scripts(root: Path) -> Path:
    """The core's scripts beside a plugin root: <clone>/src/research_kit/scripts for
    <clone>/adapters/plugin (T-270 step 0; 0.3.3 W1 layout, D-457)."""
    return root.parent.parent / "src" / "research_kit" / "scripts"


def resolve_plugin_root(arg: str | None, env: Mapping[str, str]) -> Path:
    """--plugin-root, else RK_SCENARIO_PLUGIN_ROOT, else the clone this file lives in
    (<clone>/tests/scenarios: <clone>/adapters/plugin)."""
    given: str = arg or env.get("RK_SCENARIO_PLUGIN_ROOT", "") or ""
    root: Path = Path(given).resolve() if given else PLUGIN
    core: Path = core_scripts(root)
    need: list[Path] = [core / "rk.py", core / "hook" / "main.py",
                        root / "hooks" / "rk-hook.sh"]
    missing: list[str] = [str(p) for p in need if not p.is_file()]
    if missing:
        raise SystemExit(f"plugin root {root} lacks: {', '.join(missing)}")
    return root


def remove_tree(path: Path) -> None:
    """Deletes a temp dir, read-only files included; what still fails stays."""

    def onerr(func: Callable[..., object], p: str, _exc: object) -> None:
        """Makes the path writable and tries the failed call once more."""
        # read-only files (git objects)
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass

    shutil.rmtree(path, onerror=onerr)


def write_big_ledger(path: Path, n: int) -> None:
    """n minimal `add` events (tasks, every 25th a user decision) for size scenarios."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for i in range(1, n + 1):
            decision: bool = i % 25 == 0
            ev: dict[str, Any] = {
                "ts": f"2026-01-{1 + i % 28:02d}T10:00:00+00:00", "who": "gen",
                "ev": "add", "id": f"D-{i // 25}" if decision else f"T-{i}",
                "f": {
                    "type": "decision" if decision else "task",
                    "title": f"generated entry number {i} with a title of some length",
                    "status": "open" if (i % 10 == 0 and not decision) else "done",
                    "owner": "user" if decision else "gen", "stage": "",
                    "note": "n" * 120,
                    "links": [], "refs": [], "desc": "d" * 200,
                },
                "kit": "0.0",
            }
            f.write(json.dumps(ev) + "\n")


def parse_ts(text: str) -> datetime:
    """An ISO timestamp as an aware datetime (a trailing Z or no offset = UTC)."""
    t: datetime = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return t if t.tzinfo is not None else t.replace(tzinfo=timezone.utc)


def cut_ledger(src: Path, dst: Path, cut_at: str | None) -> int:
    """Copy `src` to `dst` keeping only the events with ts <= cut_at ("state at T",
    file order kept; a line without a readable ts is kept as it is). Returns the
    number of lines written. `src` is only read."""
    limit: datetime | None = parse_ts(cut_at) if cut_at else None
    kept: int = 0
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        for raw in fin:
            if limit is not None and raw.strip():
                try:
                    ts: str = json.loads(raw.decode("utf-8"))["ts"]
                    if parse_ts(ts) > limit:
                        continue
                except (ValueError, KeyError, TypeError):
                    pass
            fout.write(raw)
            kept += 1
    return kept


@overload
def subst(obj: dict[str, Any], values: dict[str, str]) -> dict[str, Any]: ...
@overload
def subst(obj: object, values: dict[str, str]) -> object: ...
def subst(obj: object, values: dict[str, str]) -> object:
    """Replace {name} in every string leaf (keys are left alone)."""
    if isinstance(obj, str):
        for k, v in values.items():
            obj = obj.replace("{" + k + "}", v)
        return obj
    if isinstance(obj, list):
        return [subst(x, values) for x in obj]
    if isinstance(obj, dict):
        return {k: subst(v, values) for k, v in obj.items()}
    return obj


def home_leak(out: str, root: Path, tmp: Path) -> bool:
    """The user's home prefix in hook output (R24). The plugin's and the core's own
    paths are cut out first (the rk() line prints the core's, the delete refusal the
    package's tools/waste.sh: W5, D-427); a temp dir under HOME makes the check moot."""
    home: str = os.path.expanduser("~")
    if len(home) < 4 or home == "~" or str(tmp).startswith(home):
        return False
    text: str = out
    core: Path = core_scripts(root)
    for p in {str(root), str(root.resolve()), root.as_posix()}:
        text = text.replace(p, "<plugin>")
    for p in {str(core), str(core.resolve()), core.as_posix()}:
        text = text.replace(p, "<core>")
    pkg: Path = core.resolve().parent  # research_kit/: tools/ beside scripts/
    for p in {str(core.parent), str(pkg), pkg.as_posix()}:
        text = text.replace(p, "<pkg>")
    return home in text or home.replace("\\", "/") in text


# ---- scenario files ---------------------------------------------------------------


def expand(scn: dict[str, Any]) -> list[dict[str, Any]]:
    """A scenario with `variants` becomes one scenario per variant (shallow
    override)."""
    variants: list[dict[str, Any]] = scn.get("variants") or []
    if not variants:
        return [scn]
    base: dict[str, Any] = {k: v for k, v in scn.items() if k != "variants"}
    return [{**copy.deepcopy(base), **copy.deepcopy(v)} for v in variants]


def load_scenarios(root: Path) -> list[tuple[dict[str, Any], Path]]:
    """Every scenarios/s<nn>_*.py and scenarios/incidents/i<nn>_*.py (SCENARIO or
    SCENARIOS), in name order. A file that does not import becomes a failing entry."""
    return _load_files(sorted(glob.glob(str(root / "s[0-9]*_*.py"))) + sorted(
        glob.glob(str(root / "incidents" / "i[0-9]*_*.py"))
    ))


def load_scenarios_dir(folder: Path) -> list[tuple[dict[str, Any], Path]]:
    """Scenario files of any folder (`--scenarios-dir`): <letter><nn>_*.py in it."""
    return _load_files(sorted(glob.glob(str(folder / "[a-z][0-9]*_*.py"))))


def _load_files(files: list[str]) -> list[tuple[dict[str, Any], Path]]:
    """(scenario, file) of each file, variants expanded."""
    found: list[tuple[dict[str, Any], Path]] = []
    for name in files:
        path: Path = Path(name)
        sys.path.insert(0, str(path.parent))  # a scenario file may import a sibling
        try:
            spec = importlib.util.spec_from_file_location("scn_file_" + path.stem, path)
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            raw: list[dict[str, Any]] = (
                list(mod.SCENARIOS) if hasattr(mod, "SCENARIOS") else [mod.SCENARIO]
            )
        except Exception:
            found.append(({
                "id": path.stem, "title": "import error", "tags": ["current"],
                "steps": [], "_error": traceback.format_exc(limit=3),
            }, path))
            continue
        finally:
            sys.path.remove(str(path.parent))
        for s in raw:
            found.extend((x, path) for x in expand(s))
    return found


def _check_keys(what: str, got: object, allowed: frozenset[str]) -> list[str]:
    """A complaint per key that is not allowed, or one that `got` is no dict."""
    if not isinstance(got, dict):
        return [f"{what} must be a dict"]
    return [f"{what}: unknown key '{k}'" for k in got if k not in allowed]


def _validate_step(step: dict[str, Any], where: str) -> list[str]:
    """What is wrong with one step, the inner steps of `par` included."""
    errs: list[str] = _check_keys(where, step, STEP_KEYS)
    if errs and not isinstance(step, dict):
        return errs
    do: Any = step.get("do")
    if do not in ("rk", "hook", "edit", "par", "check"):
        errs.append(f"{where}: 'do' must be rk|hook|edit|par|check, got {do!r}")
    if do == "hook" and step.get("name") not in HOOKS:
        errs.append(f"{where}: hook name {step.get('name')!r} not in {sorted(HOOKS)}")
    if do == "rk" and not isinstance(step.get("argv"), list):
        errs.append(f"{where}: rk step needs argv (a list)")
    if do == "par":
        for i, inner in enumerate(step.get("steps") or [], 1):
            errs += _validate_step(inner, f"{where}.{i}")
    exp: Any = step.get("expect", {})
    errs += _check_keys(f"{where} expect", exp, EXPECT_KEYS)
    if isinstance(exp, dict) and "ledger" in exp:
        errs += _check_keys(f"{where} expect.ledger", exp["ledger"], LEDGER_KEYS)
    return errs


def validate(scn: dict[str, Any]) -> list[str]:
    """Problems with a scenario dict (empty list = well formed)."""
    if "_error" in scn:
        return [f"import error: {scn['_error']}"]
    errs: list[str] = _check_keys("scenario", scn, SCENARIO_KEYS)
    errs += _check_keys("setup", scn.get("setup") or {}, SETUP_KEYS)
    pre: Any = (scn.get("setup") or {}).get("preset")
    if isinstance(pre, dict):
        errs += _check_keys("setup.preset", pre, PRESET_KEYS)
    for k in ("id", "title", "steps"):
        if k not in scn:
            errs.append(f"missing key '{k}'")
    tags: list[str] = list(scn.get("tags") or [])
    if not TAGS & set(tags):
        errs.append("tags must hold 'current' or 'target'")
    for i, step in enumerate(scn.get("steps") or [], 1):
        errs += _validate_step(step, f"step {i}")
    return errs


# ---- playing a scenario -----------------------------------------------------------


class Play:
    """One run of one scenario in its own temp dir."""

    def __init__(self, scn: dict[str, Any], root: Path, via: str,
                 source: Path | None) -> None:
        """Makes the temp dir and the rk stand-in the hooks call; `source`: the
        scenario's file."""
        self.scn: dict[str, Any] = scn
        self.root: Path = root
        self.via: str = scn.get("via") or via
        self.source: Path | None = source
        safe: str = re.sub(r"[^A-Za-z0-9_.-]", "_", str(scn["id"]))
        self.tmp: Path = Path(tempfile.mkdtemp(prefix=f"rk-scn-{safe}-")).resolve()
        self.repo: Path = self.tmp / "repo"
        setup: dict[str, Any] = scn.get("setup") or {}
        wt: Any = setup.get("worktree")
        self.wt: Path = self.tmp / (wt if isinstance(wt, str) else "wt")
        self.rk_py: Path = core_scripts(root) / "rk.py"
        # the hooks run rk through RK_BIN (I3): this checkout's rk.py, never an rk
        # installed on the machine
        self.rk_bin: Path = self.tmp / "bin" / ("rk.cmd" if os.name == "nt" else "rk")
        self.rk_bin.parent.mkdir()
        self.rk_bin.write_text(
            f'@"{sys.executable}" -I "{self.rk_py}" %*\n' if os.name == "nt"
            else f'#!/bin/sh\nexec "{sys.executable}" -I "{self.rk_py}" "$@"\n'
        )
        self.rk_bin.chmod(0o755)
        self.vals: dict[str, str] = {
            "repo": str(self.repo), "wt": str(self.wt), "T": str(self.tmp),
        }
        for name in self._session_names():
            self.vals["sid_" + name] = session_id(name)
            self.vals["sid8_" + name] = session_id(name)[:8]
        self.outs: dict[str, str] = {}
        self.prompt_times: list[float] = []
        self.total: int = len(scn["steps"])
        self.last: Out | None = None
        self.trace: list[str] = []

    def _session_names(self) -> set[str]:
        """The session names a scenario mentions, as actor or in {sid_X}."""
        text: str = json.dumps(self.scn)
        names: set[str] = set(re.findall(r'"as": "(\w+)"', text))
        names |= set(re.findall(r"\{sid8?_(\w+)\}", text))
        return names

    # -- environment and processes

    def env(self, extra: dict[str, str] | None = None, sid: str = "") -> dict[str, str]:
        """A clean environment whose state folders all lie in the temp dir."""
        e: dict[str, str] = {k: os.environ[k] for k in BASE_ENV if k in os.environ}
        e["RK_INDEX_DIR"] = str(self.tmp / "index")  # design: never the home cache
        e["XDG_CACHE_HOME"] = str(self.tmp / "cache")  # R18 session state, same
        e["CLAUDE_CONFIG_DIR"] = str(self.tmp / "claude")  # D-313: no user plugin list
        e["PYTHONIOENCODING"] = "utf-8"
        e["RK_BIN"] = str(self.rk_bin)
        if sid:
            e[SESSION_ENV] = sid
        e.update(extra or {})
        return e

    def git_env(self) -> dict[str, str]:
        """`env` with git's config off and a fixed identity."""
        e: dict[str, str] = self.env()
        e.update({
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            # the identity the anon allowlist already holds (reserved .invalid TLD)
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
        })
        return e

    def inside(self, path: Path) -> bool:
        """Whether `path`, links followed, lies in the temp dir."""
        try:
            path.resolve().relative_to(self.tmp)
            return True
        except ValueError:
            return False

    def cwd_of(self, step: dict[str, Any]) -> Path:
        """The folder a step runs in: repo, the worktree, or a path below the temp
        dir."""
        c: str = step.get("cwd") or "repo"
        if c == "repo":
            return self.repo
        if c == self.wt.name:
            return self.wt
        p: Path = Path(c)
        return p if p.is_absolute() else self.tmp / p

    def run(self, cmd: list[str], cwd: Path, env: dict[str, str], stdin: str,
            timeout: float) -> tuple[int, str, str, float]:
        """(exit, stdout, stderr, seconds); refuses a cwd outside the temp dir. A
        process that hangs ends as HUNG."""
        if not self.inside(cwd):
            raise ScenarioError(f"cwd {cwd} is outside the temp dir {self.tmp}")
        t0: float = time.monotonic()
        try:
            r: subprocess.CompletedProcess[bytes] = subprocess.run(
                cmd, cwd=str(cwd), env=env, input=stdin.encode("utf-8", "replace"),
                capture_output=True, timeout=timeout,
            )
        except subprocess.TimeoutExpired as e:
            out: bytes = e.stdout or b""
            return HUNG, out.decode("utf-8", "replace"), f"hung after {timeout:g} s", \
                time.monotonic() - t0
        except OSError as e:
            return 127, "", f"cannot start {cmd[0]}: {e}", time.monotonic() - t0
        secs: float = time.monotonic() - t0

        def fix(b: bytes) -> str:
            """Text with Unix line ends."""
            return b.decode("utf-8", "replace").replace("\r\n", "\n")

        return r.returncode, fix(r.stdout), fix(r.stderr), secs

    # -- setup

    def fixture(self, name: str) -> Path:
        """A fixture beside the scenario file first, else of the built-in ones."""
        cands: list[Path] = [HERE / "fixtures" / name]
        if self.source is not None:
            cands[:0] = [
                self.source.parent / "fixtures" / name, self.source.parent / name
            ]
        for c in cands:
            if c.is_file():
                return c
        raise ScenarioError(f"fixture {name} not found in {[str(c) for c in cands]}")

    def git(self, *args: str) -> None:
        """git in the repo; a failure is a scenario error."""
        r: subprocess.CompletedProcess[bytes] = subprocess.run(
            ["git", *args], cwd=str(self.repo), env=self.git_env(),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        if r.returncode != 0:
            raise ScenarioError(
                f"git {' '.join(args)}: {r.stdout.decode('utf-8', 'replace')}"
            )

    def _write_ledger(self, preset: object, ledger: Path) -> None:
        """The ledger a preset asks for; an unknown preset is a scenario error."""
        if isinstance(preset, dict) and "fixture" in preset:
            shutil.copyfile(self.fixture(preset["fixture"]), ledger)
        elif isinstance(preset, dict) and "big" in preset:
            write_big_ledger(ledger, int(preset["big"]))
        elif isinstance(preset, dict) and "ledger_file" in preset:
            self._cut_from_file(preset, ledger)
        elif preset in ("empty", "stage-open"):
            ledger.write_text("", encoding="utf-8")
        else:
            raise ScenarioError(f"unknown preset {preset!r}")

    def _cut_from_file(self, preset: dict[str, str], ledger: Path) -> None:
        """A copy of `ledger_file`, cut at `cut_at`."""
        src: Path = Path(preset["ledger_file"])
        if not src.is_absolute() and self.source is not None:
            src = self.source.parent / src
        if not src.is_file():
            raise ScenarioError(f"ledger_file {src} is not a file")
        try:
            cut_ledger(src, ledger, preset.get("cut_at"))
        except ValueError as e:
            raise ScenarioError(f"cut_at {preset.get('cut_at')!r}: {e}") from e

    def setup(self) -> None:
        """Makes the repo as the scenario's `setup` says."""
        cfg: dict[str, Any] = self.scn.get("setup") or {}
        (self.repo / "pm" / "kinds").mkdir(parents=True)
        ledger: Path = self.repo / "pm" / "ledger.jsonl"
        preset: Any = cfg.get("preset", "empty")
        self._write_ledger(preset, ledger)
        if not cfg.get("one_file"):
            self._to_weeks(preset, ledger)
        if cfg.get("git") or cfg.get("worktree"):
            self.git("init", "-q")
            self.git("commit", "-q", "--allow-empty", "-m", "scenario base")
        if cfg.get("worktree"):
            self.git("worktree", "add", "-q", str(self.wt), "-b", "scn-worktree")
        if preset == "stage-open":  # through the tool, so the event shape follows it
            o: Out = self.rk_call(["add", "stage", "software-demo", "--open", "--desc",
                                   "Demo stage for the scenarios."], who="lead")
            if o.rc != 0:
                raise ScenarioError(f"stage-open preset failed: {o.out}{o.err}")

    def _to_weeks(self, preset: object, ledger: Path) -> None:
        """Puts the ledger of a preset into weekly files; a copy of a real ledger
        (`ledger_file`) stays in one file, as it is."""
        if isinstance(preset, dict) and "ledger_file" in preset:
            return
        lines: list[str] = ledger.read_text(encoding="utf-8").splitlines()
        if not lines:
            ledger.unlink()  # this preset's own empty file
            ledger_lines.init(self.repo)
            return
        ledger_lines.write(self.repo, ledger_lines.in_weeks(lines), PROJECT)

    def ledger_path(self, rel: str) -> Path:
        """The file a scenario names; for pm/ledger.jsonl of weekly files the newest
        week's file, where the lines are."""
        weeks: list[Path] = sorted(self.repo.glob("pm/ledger/*/*-ledger.jsonl"))
        return weeks[-1] if rel == ledger_lines.LEDGER and weeks else self.repo / rel

    def rk_call(self, argv: list[str], who: str = "", sid: str = "",
                cwd: Path | None = None, repo_flag: bool = True,
                timeout: float = DEFAULT_TIMEOUT_S) -> Out:
        """One rk call of this checkout; adds --repo, --who and a stage's origin
        where they are missing."""
        if argv[:2] == ["add", "stage"] and "--open" in argv and "--why" not in argv:
            argv = [*argv, *self.stage_origin()]
        cmd: list[str] = [sys.executable, "-I", str(self.rk_py), *argv]
        where: Path = cwd or self.repo
        if repo_flag and where == self.repo and "--repo" not in argv:
            cmd += ["--repo", str(self.repo)]
        if who and "--who" not in argv:
            cmd += ["--who", who]
        rc, out, err, secs = self.run(cmd, where, self.env(None, sid), "", timeout)
        return Out(rc, out, err, secs, self.show(cmd), "")

    def stage_origin(self) -> list[str]:
        """What a stage that opens needs (T-508): a why, and a decision it comes from.
        That one is E-1, an event made a decision, so that the decisions a scenario
        logs keep their numbers from D-1."""
        if b'"E-1"' not in self.ledger_bytes():
            for argv in (
                ["add", "event", "the scenario opens its stage"],
                ["set", "E-1", "--type", "decision", "--owner", "lead", "--desc",
                 "Setup of the scenario.", "--then", "nothing:setup", "--because",
                 "setup"],
            ):
                o: Out = self.rk_call(argv, who="lead")
                if o.rc != 0:
                    raise ScenarioError(f"stage origin failed: {o.out}{o.err}")
        return ["--why", "The scenario needs it.", "--why-by", "agent", "--from", "E-1"]

    def show(self, cmd: list[str]) -> str:
        """`cmd` for a report, without this machine's paths."""
        text: str = shlex.join(cmd[2:] if cmd[:1] == [sys.executable] else cmd)
        for real, name in ((str(self.root), "<plugin>"),
                           (str(self.rk_py.parent), "<core>"),
                           (str(self.repo), "<repo>"), (str(self.tmp), "<T>")):
            text = text.replace(real, name)
        return text

    # -- steps

    def invoke(self, step: dict[str, Any], run_no: int | None) -> Out:
        """Runs an rk or hook step, without judging it."""
        do: str = step["do"]
        who: str = step.get("as", "")
        sid: str = session_id(who) if who else ""
        timeout: float = float(step.get("timeout_s", DEFAULT_TIMEOUT_S))
        cwd: Path = self.cwd_of(step)
        if do == "rk":
            o: Out = self.rk_call(
                step["argv"], who=who, sid=sid, cwd=cwd,
                repo_flag=step.get("repo_flag", True), timeout=timeout,
            )
            o.env = self.env_note(step, sid)
            return o
        # hook
        name: str = step["name"]
        via: str = step.get("via") or self.via
        stdin: Any = step.get("stdin")
        if isinstance(stdin, dict):
            data: dict[str, Any] = dict(stdin)
            if who:
                data.setdefault("session_id", sid)
            text: str = json.dumps(data)
        else:
            text = stdin or ""
        extra: dict[str, str] = {"CLAUDE_PLUGIN_ROOT": str(self.root),
                                 "CLAUDE_PROJECT_DIR": str(cwd)}
        extra.update(step.get("env") or {})
        if via == "sh":  # the launcher, running this checkout's rk (RK_HOOK_BIN, N1)
            extra.setdefault("RK_HOOK_BIN", str(self.rk_bin))
            cmd: list[str] = [shutil.which("bash") or "bash",
                              str(self.root / "hooks" / "rk-hook.sh"), HOOKS[name]]
        else:
            cmd = [sys.executable, "-I", str(self.rk_py), "hook", HOOKS[name]]
        rc, out, err, secs = self.run(cmd, cwd, self.env(extra), text, timeout)
        if name == "prompt":
            self.prompt_times.append(secs)
        return Out(rc, out, err, secs, self.show(cmd), self.env_note(step, sid))

    def env_note(self, step: dict[str, Any], sid: str) -> str:
        """The part of the environment a report shows."""
        bits: list[str] = ["RK_INDEX_DIR=<T>/index"]
        if sid:
            bits.append(f"{SESSION_ENV}={sid[:8]}...")
        bits += [f"{k}={v}" for k, v in (step.get("env") or {}).items()]
        return " ".join(bits)

    def ledger_bytes(self) -> bytes:
        """The lines of the ledger as they are, empty when it cannot be read. Of weekly
        files also what pm/ledger.jsonl holds beside its marker: a write there is a
        change of the ledger too."""
        ledger: Path = self.repo / ledger_lines.LEDGER
        try:
            data: bytes = ledger.read_bytes()
            mark: bytes = ledger_lines.jsonl.weekly.FORM_MARK
            if mark not in data:
                return data
            lines: list[str] = ledger_lines.read(self.repo)
            stray: list[bytes] = [
                x for x in data.split(b"\n") if x.strip() and mark not in x
            ]
            return b"".join(x + b"\n" for x in [*(y.encode() for y in lines), *stray])
        except (OSError, UnicodeDecodeError):
            return b""

    def check(self, step: dict[str, Any], o: Out, before: bytes) -> list[str]:
        """What a step's result misses of its `expect`, and of the rules every hook
        keeps unless `global` is false."""
        exp: dict[str, Any] = step.get("expect") or {}
        bad: list[str] = []
        hook: bool = step.get("do") == "hook"
        glob_on: bool = hook and step.get("global", True) is not False
        if o.rc == HUNG:
            return [f"hung: killed after {step.get('timeout_s', DEFAULT_TIMEOUT_S)} s"]
        want: int = 0 if glob_on else int(exp.get("exit", 0))
        if o.rc != want:
            bad.append(f"exit {o.rc}, want {want}" + (" (global: a hook exits 0)"
                                                      if glob_on else ""))
        if glob_on:
            if "Traceback" in o.out or "Traceback" in o.err:
                bad.append("global: 'Traceback' in the hook output")
            if len(o.out) > OUT_CAP:
                bad.append(f"global: output {len(o.out)} chars, cap {OUT_CAP}")
            if home_leak(o.out, self.root, self.tmp):
                bad.append("global: the home directory path is in the hook output")
        bad += self.check_text(exp, o)
        if "ledger" in exp:
            bad += self.check_ledger(exp["ledger"], before)
        if "files" in exp:
            bad += self.check_files(exp["files"])
        return bad

    def check_text(self, exp: dict[str, Any], o: Out) -> list[str]:
        """What stdout, stderr and the time miss of `exp`."""
        out: str = o.out
        bad: list[str] = self.check_content(exp, out)
        bad += self.check_size(exp, o)
        bad += self.check_errors(exp, o)
        if any(k in exp for k in ("decision", "reason_has", "context_has")):
            bad += self.check_decision(exp, out)
        if "same_as" in exp:
            ref: str | None = self.outs.get(str(exp["same_as"]))
            if ref is None:
                bad.append(f"same_as: step {exp['same_as']} has no output (yet)")
            elif ref != out:
                bad.append(f"same_as: output differs from step {exp['same_as']}")
        return bad

    @staticmethod
    def check_content(exp: dict[str, Any], out: str) -> list[str]:
        """The texts and patterns stdout must or must not have."""
        bad: list[str] = []
        for s in exp.get("out_has", []):
            if s not in out:
                bad.append(f"out_has {s!r} not found")
        for s in exp.get("out_lacks", []):
            if s in out:
                bad.append(f"out_lacks {s!r} found")
        for p in exp.get("out_re", []):
            if not re.search(p, out, re.M):
                bad.append(f"out_re {p!r} does not match")
        return bad

    @staticmethod
    def check_size(exp: dict[str, Any], o: Out) -> list[str]:
        """The limits on how much stdout has and how fast it came."""
        bad: list[str] = []
        out: str = o.out
        nbytes: int = len(out.encode("utf-8"))
        if "out_bytes_max" in exp and nbytes > exp["out_bytes_max"]:
            bad.append(f"out_bytes_max: {nbytes} > {exp['out_bytes_max']}")
        if "out_lines_max" in exp and len(out.splitlines()) > exp["out_lines_max"]:
            bad.append(
                f"out_lines_max: {len(out.splitlines())} > {exp['out_lines_max']}"
            )
        if _timed() and "ms_max" in exp and o.secs * 1000 > exp["ms_max"]:
            bad.append(f"ms_max: {o.secs * 1000:.0f} ms > {exp['ms_max']} ms")
        if exp.get("out_empty") and out.strip():
            bad.append(f"out_empty: stdout has {len(out)} chars")
        if "out_max_chars" in exp and len(out) > exp["out_max_chars"]:
            bad.append(f"out_max_chars: {len(out)} > {exp['out_max_chars']}")
        if "out_max_lines" in exp and len(out.splitlines()) > exp["out_max_lines"]:
            bad.append(
                f"out_max_lines: {len(out.splitlines())} > {exp['out_max_lines']}"
            )
        return bad

    @staticmethod
    def check_errors(exp: dict[str, Any], o: Out) -> list[str]:
        """What stderr must say and the run time limit in seconds."""
        bad: list[str] = []
        if exp.get("err_empty") and o.err.strip():
            bad.append(f"err_empty: stderr has {o.err.strip()[:80]!r}")
        for s in exp.get("err_has", []):
            if s not in o.err:
                bad.append(f"err_has {s!r} not found")
        if _timed() and "max_s" in exp and o.secs > exp["max_s"]:
            bad.append(f"max_s: {o.secs:.2f} s > {exp['max_s']} s")
        return bad

    @staticmethod
    def check_decision(exp: dict[str, Any], out: str) -> list[str]:
        """The permission decision, reason and context of the hook's JSON answer."""
        bad: list[str] = []
        spec: dict[str, Any] = {}
        for line in out.splitlines():
            if line.lstrip().startswith("{"):
                try:
                    obj: Any = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict) and isinstance(
                    obj.get("hookSpecificOutput"), dict
                ):
                    spec = obj["hookSpecificOutput"]
                    break
        got: str = str(spec.get("permissionDecision", "none"))
        if "decision" in exp and got != exp["decision"]:
            bad.append(f"decision: got {got!r}, want {exp['decision']!r}")
        for s in exp.get("reason_has", []):
            if s not in str(spec.get("permissionDecisionReason", "")):
                bad.append(f"reason_has {s!r} not found")
        for s in exp.get("context_has", []):
            if s not in str(spec.get("additionalContext", "")):
                bad.append(f"context_has {s!r} not found")
        return bad

    def check_files(self, spec: dict[str, str]) -> list[str]:
        """Per glob in the repo: exists, absent, has:TEXT or lacks:TEXT."""
        bad: list[str] = []
        for pat, want in spec.items():
            hits: list[str] = glob.glob(os.path.join(str(self.repo), pat))
            if want == "exists" and not hits:
                bad.append(f"files: {pat} does not exist")
            elif want == "absent" and hits:
                bad.append(f"files: {pat} exists")
            elif want.startswith(("has:", "lacks:")):
                needle: str = want.split(":", 1)[1]
                named: Path = self.ledger_path(pat)  # of weekly files a week's
                text: str = (
                    (named if pat == ledger_lines.LEDGER else Path(hits[0]))
                    .read_text(encoding="utf-8", errors="replace")
                    if hits else ""
                )
                if not hits:
                    bad.append(f"files: {pat} does not exist")
                elif want.startswith("has:") and needle not in text:
                    bad.append(f"files: {pat} lacks {needle!r}")
                elif want.startswith("lacks:") and needle in text:
                    bad.append(f"files: {pat} has {needle!r}")
        return bad

    def check_ledger(self, spec: dict[str, Any], before: bytes) -> list[str]:
        """What the ledger file misses of `spec`; `before`: its bytes before the
        step."""
        data: bytes = self.ledger_bytes()
        lines: list[str] = [x for x in data.decode("utf-8", "replace").splitlines()
                            if x.strip()]
        events: list[dict[str, Any]] = []
        broken: list[int] = []
        for i, line in enumerate(lines, 1):
            try:
                ev: Any = json.loads(line)
                if not isinstance(ev, dict):
                    raise ValueError
                events.append(ev)
            except ValueError:
                broken.append(i)
        bad: list[str] = self.check_ids(spec, lines, broken, events)
        bad += self.check_events(spec, events)
        if "status" in spec:
            rows: dict[str, str] = self.status_rows()
            for i, st in spec["status"].items():
                if rows.get(i) != st:
                    bad.append(f"ledger.status[{i}]: {rows.get(i)!r}, want {st!r}")
        if spec.get("unchanged") and data != before:
            bad.append("ledger.unchanged: the ledger bytes changed")
        return bad

    @staticmethod
    def check_ids(
        spec: dict[str, Any], lines: list[str], broken: list[int],
        events: list[dict[str, Any]],
    ) -> list[str]:
        """Line count, whether every line parses, and the ids that were added."""
        bad: list[str] = []
        adds: list[str] = [str(e.get("id")) for e in events if e.get("ev") == "add"]
        if "lines" in spec and len(lines) != spec["lines"]:
            bad.append(f"ledger.lines: {len(lines)}, want {spec['lines']}")
        if "parses" in spec and (not broken) != spec["parses"]:
            bad.append(f"ledger.parses: want {spec['parses']}, broken lines {broken}")
        for i in spec.get("ids", []):
            if i not in adds:
                bad.append(f"ledger.ids: {i} has no add event")
        if spec.get("unique_ids"):
            dup: list[str] = sorted({i for i in adds if adds.count(i) > 1})
            if dup:
                bad.append(f"ledger.unique_ids: duplicate ids {dup}")
        return bad

    @staticmethod
    def check_events(
        spec: dict[str, Any], events: list[dict[str, Any]]
    ) -> list[str]:
        """Events counted by kind, the session on an add, and one that must not be
        there."""
        bad: list[str] = []
        for ev_name, n in (spec.get("events") or {}).items():
            got: int = sum(1 for e in events if e.get("ev") == ev_name)
            if got != n:
                bad.append(f"ledger.events[{ev_name}]: {got}, want {n}")
        for i, who in (spec.get("sid_on") or {}).items():
            sids: list[Any] = [e.get("sid") for e in events
                               if e.get("ev") == "add" and e.get("id") == i]
            if sids != [session_id(who)]:
                bad.append(f"ledger.sid_on[{i}]: {sids}, want session {who}")
        if "no_event" in spec:
            m: dict[str, Any] = spec["no_event"]
            for e in events:
                f: dict[str, Any] = e.get("f") if isinstance(e.get("f"), dict) else {}
                ok: bool = ((m.get("ev") in (None, e.get("ev")))
                            and (m.get("type") in (None, f.get("type")))
                            and (m.get("id") in (None, e.get("id")))
                            and (m.get("who") in (None, e.get("who")))
                            and (m.get("sid") is None
                                 or e.get("sid") == session_id(m["sid"])))
                if ok:
                    bad.append(f"ledger.no_event: found {json.dumps(e)[:160]}")
                    break
        return bad

    def status_rows(self) -> dict[str, str]:
        """id -> status, as `rk list --all` shows them."""
        o: Out = self.rk_call(["list", "--all"])
        rows: dict[str, str] = {}
        for line in o.out.splitlines():
            t: list[str] = line.split()
            if len(t) >= 2 and re.fullmatch(r"[A-Z]+-\d+", t[0]):
                rows[t[0]] = t[1]
        return rows

    def do_edit(self, step: dict[str, Any]) -> None:
        """A hand edit of a repo file: append, write or replace once."""
        p: Path = self.ledger_path(step["path"])
        if not self.inside(p):
            raise ScenarioError(f"edit path {p} is outside the temp dir")
        if "append" in step:
            with open(p, "ab") as f:
                f.write(step["append"].encode("utf-8"))
        elif "write" in step:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(step["write"].encode("utf-8"))
        elif "replace" in step:
            old, new = step["replace"]
            text: str = p.read_bytes().decode("utf-8")
            if old not in text:
                raise ScenarioError(f"edit: {old!r} not in {step['path']}")
            p.write_bytes(text.replace(old, new, 1).encode("utf-8"))
        else:
            raise ScenarioError("edit step needs append, write or replace")

    def note(self, label: str, step: dict[str, Any], o: Out) -> None:
        """Record what a step printed (shown by --trace)."""
        what: str = step.get("name") or " ".join(map(str, step.get("argv", [])[:3]))
        who: str = f" as {step['as']}" if step.get("as") else ""
        head: str = (f"  step {label} [{step['do']} {what}{who}] exit {o.rc}, "
                     f"{o.secs * 1000:.0f} ms, {len(o.out)} chars")
        self.trace.append(
            "\n".join([head] + ["      " + x for x in o.out.splitlines()])
        )

    def one(self, step: dict[str, Any], label: str, run_no: int | None) -> list[str]:
        """Run one rk / hook step once; failure texts (empty = ok)."""
        before: bytes = self.ledger_bytes()
        o: Out = self.invoke(step, run_no)
        self.note(label, step, o)
        self.last = o
        self.outs[label] = o.out
        bad: list[str] = self.check(step, o, before)
        for name, pat in (step.get("save") or {}).items():
            m: re.Match[str] | None = re.search(pat, o.out, re.M)
            if m is None:
                bad.append(f"save {name}: {pat!r} not found")
            else:
                self.vals[name] = m.group(1)
        return bad

    def play(self) -> tuple[str, list[str]]:
        """('', []) when all steps hold, else (step label, failure texts)."""
        for i, raw in enumerate(self.scn["steps"], 1):
            label: str = str(i)
            try:
                where, bad = self.step(raw, label)
            except ScenarioError as e:
                return label, [str(e)]
            if bad:
                return where, bad
        return "", []

    def step(self, raw: dict[str, Any], label: str) -> tuple[str, list[str]]:
        """Run one top-level step: (label to report, failures); failures empty = ok."""
        step: dict[str, Any] = subst(raw, self.vals)
        do: str = step["do"]
        if do == "edit":
            self.do_edit(step)
            return label, []
        if do == "check":
            self.last = None
            return label, self.check_state(
                step.get("expect") or {}, self.ledger_bytes()
            )
        if do == "par":
            return self.par(step, label)
        for n in range(1, int(step.get("repeat", 1)) + 1):
            if "repeat" in step:
                self.vals["n"] = str(n)
                step = subst(raw, self.vals)
            bad: list[str] = self.one(step, label, n)
            if bad:
                more: str = (
                    f" (run {n} of {step['repeat']})" if "repeat" in step else ""
                )
                return label + more, bad
        return label, []

    def check_state(self, exp: dict[str, Any], before: bytes) -> list[str]:
        """What of `exp` needs no process output: ledger and files."""
        bad: list[str] = []
        if "ledger" in exp:
            bad += self.check_ledger(exp["ledger"], before)
        if "files" in exp:
            bad += self.check_files(exp["files"])
        return bad

    def par(self, step: dict[str, Any], label: str) -> tuple[str, list[str]]:
        """Runs the inner steps at the same time; reports the first that fails, else
        what the step expects of them all."""
        inner: list[dict[str, Any]] = step["steps"]
        done: dict[int, tuple[Out, list[str]]] = {}
        errors: dict[int, str] = {}
        before: bytes = self.ledger_bytes()

        def work(k: int, s: dict[str, Any]) -> None:
            """One inner step, its result kept by number."""
            try:
                s = subst(s, self.vals)
                o: Out = self.invoke(s, None)
                self.note(f"{label}.{k}", s, o)
                done[k] = (o, self.check(s, o, before))
                self.outs[f"{label}.{k}"] = o.out
            except ScenarioError as e:
                errors[k] = str(e)

        threads: list[threading.Thread] = [
            threading.Thread(target=work, args=(k, s)) for k, s in enumerate(inner, 1)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for k in range(1, len(inner) + 1):
            if k in errors:
                return f"{label}.{k}", [errors[k]]
            if done[k][1]:
                self.last = done[k][0]
                return f"{label}.{k}", done[k][1]
        exp: dict[str, Any] = step.get("expect") or {}
        bad: list[str] = []
        codes: list[int] = [o.rc for o, _ in done.values()]
        if "all_exit" in exp and any(c != exp["all_exit"] for c in codes):
            bad.append(f"all_exit: exit codes {codes}, want all {exp['all_exit']}")
        return label, bad + self.check_state(exp, before)

    # -- report

    def report(self, where: str, bad: list[str]) -> str:
        """The failure text: step, command, output and ledger size."""
        head: str = (f"FAIL {self.scn['id']} {self.scn['title']}\n  step {where} of "
                     f"{self.total}: " + bad[0])
        lines: list[str] = [head] + [f"    also: {b}" for b in bad[1:]]
        o: Out | None = self.last
        if o is not None:
            lines.append(f"  command : {o.cmd}")
            lines.append(f"  env     : {o.env}")
            first: list[str] = o.out.splitlines()[:20]
            lines.append(f"  exit {o.rc}, {o.secs * 1000:.0f} ms, stdout {len(o.out)} "
                         f"chars / {len(o.out.splitlines())} lines; first 20 lines:")
            lines += ["      " + x for x in first]
            tail: list[str] = o.err.splitlines()[-10:]
            lines.append("  stderr (last 10 lines): " + ("(empty)" if not tail else ""))
            lines += ["      " + x for x in tail]
        data: bytes = self.ledger_bytes()
        n: int = len([x for x in data.splitlines() if x.strip()])
        lines.append(f"  ledger  : {n} lines")
        return "\n".join(lines)


def missing_tool(scn: dict[str, Any], via: str) -> str | None:
    """The first program the scenario needs that is not installed."""
    needs: list[str] = list(scn.get("needs") or [])
    setup: dict[str, Any] = scn.get("setup") or {}
    if setup.get("git") or setup.get("worktree"):
        needs.append("git")
    if (scn.get("via") or via) == "sh":
        needs.append("bash")
    return next((t for t in needs if shutil.which(t) is None), None)


def play_out(p: Play) -> tuple[str, list[str]]:
    """Sets the scenario up and plays it; a crash counts as a failure, too."""
    try:
        p.setup()
        return p.play()
    except ScenarioError as e:
        return "setup", [str(e)]
    except Exception:
        return "runner", ["runner crashed: " + traceback.format_exc(limit=4)]


def run_scenario(scn: dict[str, Any], plugin_root: Path, via: str = "py",
                 keep: bool = False, source: Path | None = None,
                 discard: bool = False) -> Result:
    """One scenario from its check to its status; the temp dir stays when it failed
    (unless `discard`) or `keep` is set."""
    sid: str = str(scn.get("id", "?"))
    title: str = str(scn.get("title", ""))
    tags: list[str] = list(scn.get("tags") or [])
    res: Result = Result(sid, title, "fail", tags=tags)
    errs: list[str] = validate(scn)
    if errs:
        res.report = f"FAIL {sid} {title}\n  scenario is wrong: " + "\n  ".join(errs)
        res.reason = errs[0]
        return res
    tool: str | None = missing_tool(scn, via)
    if tool is not None:
        res.status, res.reason = "skip", f"needs {tool}"
        return res
    t0: float = time.monotonic()
    p: Play = Play(scn, plugin_root, via, source)
    where, bad = play_out(p)
    res.elapsed = time.monotonic() - t0
    res.prompt_times = p.prompt_times
    res.trace = p.trace
    budget: Any = scn.get("budget_s")
    if _timed() and not bad and budget is not None and res.elapsed > float(budget):
        where, bad = "end", [f"budget_s: the scenario took {res.elapsed:.1f} s, "
                             f"budget {budget} s"]
    failed: bool = bool(bad)
    if failed:
        res.report = p.report(where, bad)
        res.reason = f"step {where}: {bad[0]}"
    if "target" in tags and "current" not in tags:
        res.status = "xfail" if failed else "xpass"
    else:
        res.status = "fail" if failed else "pass"
    if (res.status == "fail" and not discard) or keep:  # not an expected failure
        res.kept = str(p.tmp)
        if failed:
            res.report += f"\n  repo kept: {p.tmp}"
    else:
        remove_tree(p.tmp)
    return res


# ---- command line -----------------------------------------------------------------


def parse_args(argv: list[str]) -> argparse.Namespace:
    """The options of test_scenarios.py; --only takes comma lists."""
    ap: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="test_scenarios.py", description="Scenario suite (see README.md)."
    )
    ap.add_argument(
        "--only", action="append", default=[],
        help="scenario id, comma list ok, repeatable (skips the self-tests)",
    )
    ap.add_argument(
        "--scenarios-dir", action="append", default=[],
        help="load <letter><nn>_*.py scenario files from this folder "
             "(repeatable) instead of the built-in ones; skips the self-tests",
    )
    ap.add_argument("--builtin", action="store_true",
                    help="with --scenarios-dir: also load the built-in scenarios")
    ap.add_argument("--list", action="store_true", help="list scenarios and stop")
    ap.add_argument("--keep", action="store_true", help="keep every temp repo")
    ap.add_argument(
        "--discard", action="store_true",
        help="remove the temp repos of failing scenarios too (many expected "
             "failures, e.g. replays on a ledger copy)",
    )
    ap.add_argument("--trace", nargs="?", type=int, const=14, default=None,
                    metavar="LINES", help="print every step's command, time and the "
                    "first LINES lines of its stdout (default 14)")
    ap.add_argument(
        "--timing", action="store_true",
        help="median prompt-hook time; would-pass state of target scenarios",
    )
    ap.add_argument("--plugin-root", default=None,
                    help="plugin under test (default: the tree this file lives in)")
    ap.add_argument("--via", choices=("py", "sh"), default="py",
                    help="hooks through rk hook (default) or the launcher rk-hook.sh")
    ap.add_argument("--strict-xpass", action="store_true",
                    help="a target scenario that passes counts as a failure")
    ns: argparse.Namespace = ap.parse_args(argv)
    ns.only = [x for chunk in ns.only for x in chunk.split(",") if x]
    return ns


def run_all(root: Path, opts: argparse.Namespace) -> int:
    """Run the scenario files under `root`; the number of failures (0 = fine)."""
    plugin: Path = resolve_plugin_root(opts.plugin_root, os.environ)
    found: list[tuple[dict[str, Any], Path]] = []
    for d in opts.scenarios_dir:
        found += load_scenarios_dir(Path(d))
    if opts.builtin or not opts.scenarios_dir:
        found += load_scenarios(root)
    if opts.only:
        found = [(s, p) for s, p in found if s.get("id") in opts.only]
    if opts.list:
        for s, _ in found:
            print(f"{s.get('id')} [{','.join(s.get('tags') or [])}] {s.get('title')}")
        return 0
    results: list[Result] = []
    t0: float = time.monotonic()
    for scn, path in found:
        r: Result = run_scenario(scn, plugin, opts.via, opts.keep, path, opts.discard)
        results.append(r)
        if opts.trace is not None:
            print_trace(r, opts.trace)
        print_result(r)
    count: dict[str, int] = {}
    for r in results:
        count[r.status] = count.get(r.status, 0) + 1
    print("scenarios: " + ", ".join(f"{count.get(k, 0)} {k}" for k in
                                    ("pass", "fail", "xfail", "xpass", "skip"))
          + f" ({time.monotonic() - t0:.1f} s, plugin {plugin.name})")
    if opts.timing:
        print_timing(results)
    return count.get("fail", 0) + (count.get("xpass", 0) if opts.strict_xpass else 0)


def print_trace(r: Result, lines: int) -> None:
    """Each step's head and the first `lines` lines of its output."""
    print(f"--- {r.id} {r.title}")
    for block in r.trace:
        rows: list[str] = block.split("\n")
        print("\n".join(
            [rows[0]] + [x[:400] for x in rows[1:1 + lines]]
            + (["      ..."] if len(rows) - 1 > lines else [])
        ))


def print_result(r: Result) -> None:
    """The one line of a scenario, or its whole failure report."""
    tail: str = f" ({r.elapsed:.1f} s)"
    if r.status == "pass":
        print(f"PASS scenario {r.id} {r.title}{tail}")
    elif r.status == "fail":
        print(r.report)
    elif r.status == "xfail":
        print(f"XFAIL scenario {r.id} {r.title}: {r.reason[:200]}")
    elif r.status == "xpass":
        print(f"XPASS scenario {r.id} {r.title}: target behaviour is present; "
              f"change the tag to current{tail}")
    else:
        print(f"SKIP scenario {r.id} {r.title}: {r.reason}")


def print_timing(results: list[Result]) -> None:
    """The median prompt-hook time and whether each target scenario would pass."""
    times: list[float] = [t for r in results for t in r.prompt_times]
    if times:
        print(f"timing: {len(times)} prompt-hook runs, median "
              f"{statistics.median(times) * 1000:.0f} ms (design R13 target 150 ms "
              f"on a 1,500-event ledger)")
    else:
        print("timing: no prompt-hook step ran")
    for r in results:
        if "target" in r.tags and "current" not in r.tags:
            now: str = "WOULD PASS NOW" if r.status == "xpass" else "still fails"
            print(f"target {r.id}: {now}" + (f" ({r.reason[:120]})"
                                             if r.status == "xfail" else ""))

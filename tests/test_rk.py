#!/usr/bin/env python3
"""Tests for rk.py. Run: python3 -I test_rk.py (prints PASS/FAIL per test)."""

from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterator
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import TextIO

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import ledger_lines  # noqa: E402
import test_stand_in as stand  # noqa: E402

RK_PY: Path = stand.SCRIPTS / "rk.py"
PROJECT: str = "0123456789abcdef"  # the ledger of a test is in weekly files
# loaded by path, rk.py makes the package known
_spec: ModuleSpec | None = importlib.util.spec_from_file_location("rk", RK_PY)
assert _spec is not None and _spec.loader is not None
rk: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rk)
kit_sync: ModuleType = importlib.import_module("research_kit.scripts.kit.sync")
kit_files: ModuleType = importlib.import_module("research_kit.scripts.kit.files")
kit_setup: ModuleType = importlib.import_module("research_kit.scripts.kit.setup")

REAL_TEMPLATE: Path = kit_files.TEMPLATE_DIR


def _parts(package: str) -> list[str]:
    """The files of scripts/<package>/, as "ledger/core/entry.py". A test that looks
    into all of them must not pass because there are none any more."""
    found: list[str] = sorted(
        p.relative_to(RK_PY.parent).as_posix()
        for p in (RK_PY.parent / package).rglob("*.py")
    )
    assert f"{package}/__init__.py" in found and len(found) > 5, (package, found)
    return found


# the hooks build a lookup index: in a temp dir, never under the user's home cache
_INDEX_TMP: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory()
os.environ["RK_INDEX_DIR"] = _INDEX_TMP.name
# the CLAUDE.md rows are Claude Code's (DB-234)
os.environ["RK_HARNESS"] = "claude-code"

FAKE_CORE: str = (
    "<!-- research-kit: T1 -->\n# core\nrule A\nrule B\n"
    "## Project appendix\n\nMode: light\nGit policy: user commits\n"
    "<!-- rk:kinds -->\n<!-- /rk:kinds -->\n"
)


def fake_template(root: Path) -> Path:
    """Copy of the real gitignore + pm/ skeletons, synthetic core and kinds."""
    tpl: Path = root / "template"
    (tpl / "kinds").mkdir(parents=True)
    shutil.copy(REAL_TEMPLATE / "gitignore", tpl / "gitignore")
    shutil.copy(REAL_TEMPLATE / "gitattributes", tpl / "gitattributes")
    shutil.copytree(REAL_TEMPLATE / "pm", tpl / "pm")
    shutil.copy(
        REAL_TEMPLATE / "compact-instructions.md", tpl / "compact-instructions.md"
    )
    shutil.copy(REAL_TEMPLATE / "global-claude.md", tpl / "global-claude.md")
    (tpl / "AGENTS.md").write_text(FAKE_CORE)
    for k in kit_files.KINDS:
        (tpl / "kinds" / f"{k}.md").write_text(
            f"<!-- research-kit-kind {k}: T1 -->\n# Kind {k}\nkind rule {k}\n"
        )
    return tpl


def setup(root: Path) -> Path:
    """Point rk at a fake template under root; return an empty repo dir."""
    kit_files.TEMPLATE_DIR = fake_template(root)
    repo: Path = root / "repo"
    repo.mkdir()
    return repo


def run(fn: Callable[..., int], *args: object) -> tuple[int, str]:
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code: int = fn(*args)
    return code, buf.getvalue()


def snapshot(root: Path) -> dict[str, bytes | None]:
    """Every path under root (dirs too) -> file bytes or None for a dir."""
    return {
        p.relative_to(root).as_posix(): (p.read_bytes() if p.is_file() else None)
        for p in sorted(root.rglob("*"))
    }


def appendix(repo: Path) -> str:
    return kit_files.split((repo / "AGENTS.md").read_text(), "repo")[1]


# ---- Task 2: helpers + init ---------------------------------------------------


def test_git_policy_integrator() -> None:  # R5a (D-155): init and sync --git
    with tempfile.TemporaryDirectory() as d:  # D-170: integrator needs pm/ local
        repo: Path = setup(Path(d))
        before: dict[str, bytes | None] = snapshot(repo)
        code, out = run(kit_setup.cmd_init, repo, ["software"], "full", "integrator")
        assert code == 1 and out == kit_setup.INTEGRATOR_REFUSAL + "\n", out
        code, out = run(kit_setup.cmd_init, repo, ["software"], "full", "integrator",
                        "tracked")
        assert code == 1 and "needs a local-only pm/" in out, out
        assert snapshot(repo) == before
        assert run(kit_setup.cmd_init, repo, ["software"], "full", "user")[0] == 0
        before = snapshot(repo)
        code, out = run(kit_sync.cmd_sync, repo, True, False, None, "integrator")
        assert code == 1 and out.endswith(kit_setup.INTEGRATOR_REFUSAL + "\n"), out
        assert snapshot(repo) == before  # tracked pm/: nothing written
        code, out = run(kit_sync.cmd_sync, repo, True, False, "local", "integrator")
        assert code == 0, out  # --pm local in the same call
        assert kit_files.get_field(appendix(repo), "Git policy") == "integrator commits"
    with tempfile.TemporaryDirectory() as d:
        repo = setup(Path(d))
        code, out = run(kit_setup.cmd_init, repo, ["software"], "full", "integrator",
                        "local")
        assert code == 0 and "git policy 'integrator commits'" in out, out
        both: str = "Git policy: integrator commits\nIntegrator: <session name>\n"
        assert both in appendix(repo), appendix(repo)
        assert "up to date" in run(kit_sync.cmd_sync, repo, False, False)[1]
        # sync --git: the line changes; Integrator stays, filled in or not
        code, out = run(kit_sync.cmd_sync, repo, True, False, None, "user")
        assert code == 0 and "-Git policy: integrator commits" in out, out
        app: str = appendix(repo)
        assert kit_files.get_field(app, "Git policy") == "user commits", app
        assert kit_files.get_field(app, "Integrator") == "<session name>", app
        agents: Path = repo / "AGENTS.md"
        agents.write_text(agents.read_text().replace("<session name>", "S6_core"))
        assert run(kit_sync.cmd_sync, repo, True, False, None, "integrator")[0] == 0
        app = appendix(repo)
        assert kit_files.get_field(app, "Git policy") == "integrator commits", app
        assert app.count("Integrator:") == 1 and "Integrator: S6_core" in app, app
        code, out = run(kit_sync.cmd_sync, repo, True, False, None, "x")
        assert code == 1 and "git must be one of" in out, out
        # an appendix without the line: integrator adds both
        agents.write_text(agents.read_text().replace("Integrator: S6_core\n", "")
                          .replace("Git policy: integrator commits\n", ""))
        assert run(kit_sync.cmd_sync, repo, True, False, None, "integrator")[0] == 0
        assert both in appendix(repo), appendix(repo)


def test_init_refuses_existing() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        before: dict[str, bytes | None] = snapshot(repo)
        code, out = run(kit_setup.cmd_init, repo, [], "full", "user")  # --kinds ''
        assert code == 1 and "software" in out and snapshot(repo) == before, out
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        before = snapshot(repo)
        code, out = run(kit_setup.cmd_init, repo, ["software"], "light", "user")
        assert code == 1, out
        assert snapshot(repo) == before
    for name in ("pm", "pm/logs", "pm/kinds"):  # a file where a folder belongs
        with tempfile.TemporaryDirectory() as d:
            repo = setup(Path(d))
            (repo / name).parent.mkdir(exist_ok=True)
            (repo / name).write_text("mine\n")
            before = snapshot(repo)
            code, out = run(kit_setup.cmd_init, repo, ["paper"], "full", "user")
            assert code == 1 and "move it away" in out, (name, out)
            assert snapshot(repo) == before, name


def _plant(repo: Path, state: str) -> None:
    """Puts `state` where the ledger of `repo` belongs; the repo has none yet."""
    pm: Path = repo / "pm"
    pm.mkdir(exist_ok=True)
    file: Path = pm / "ledger.jsonl"
    folder: Path = pm / "ledger"
    if state == "dead link":
        file.symlink_to(repo.parent / "away" / "ledger.jsonl")
    elif state == "pm/ledger is a file":
        folder.write_text("mine\n")
    elif state == "pm/ledger is a link":
        (repo.parent / "elsewhere").mkdir()
        folder.symlink_to(repo.parent / "elsewhere", target_is_directory=True)
    elif state in ("a user's file", "a user's data.jsonl", "a lone .DS_Store"):
        name: str = {"a user's file": "notes.txt", "a lone .DS_Store": ".DS_Store",
                     "a user's data.jsonl": "2026/data.jsonl"}[state]
        (folder / name).parent.mkdir(parents=True)
        (folder / name).write_text("mine\n")
    elif state == "an empty folder":
        folder.mkdir()
    elif state == "one file":
        file.write_text("{}\n")
    elif state == "an empty file":
        file.write_text("")
    elif state.startswith("weekly files"):
        ledger_lines.init(repo)
        if state == "weekly files without a marker":
            file.unlink()


@contextlib.contextmanager
def _planted(command: str, state: str) -> Iterator[tuple[Path, int, str, bool]]:
    """Runs `command` (init or sync) on a repo with `state` in the ledger's place:
    (repo, exit code, output, whether nothing was written)."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        if command == "sync":
            assert run(kit_setup.cmd_init, repo, ["software"], "light", "user")[0] == 0
            (repo / "pm" / "ledger.jsonl").unlink()
            shutil.rmtree(repo / "pm" / "ledger")
        _plant(repo, state)
        before: dict[str, bytes | None] = snapshot(repo)
        code, out = run(kit_setup.cmd_init, repo, ["software"], "light", "user") if (
            command == "init"
        ) else run(kit_sync.cmd_sync, repo, True, False)
        yield repo, code, out, snapshot(repo) == before


def test_init_and_sync_stop_where_something_else_stands_for_the_ledger() -> None:
    """Exit 1 before the first write: nothing of the user's is replaced."""
    for state in ("dead link", "pm/ledger is a file", "pm/ledger is a link",
                  "a user's file", "a user's data.jsonl"):
        for command in ("init", "sync"):
            with _planted(command, state) as (_repo, code, out, untouched):
                said: bool = "Nothing was written." in out
                assert code == 1 and untouched and said, (command, state, code, out)


def test_init_and_sync_go_on_from_every_good_state_of_the_ledger() -> None:
    """A new ledger begins where there is none; one that is there stays as it is."""
    for state in ("nothing", "an empty folder", "a lone .DS_Store", "one file",
                  "weekly files", "weekly files without a marker", "an empty file"):
        for command in ("init", "sync"):
            with _planted(command, state) as (repo, code, out, _untouched):
                case: tuple[str, str, str] = (command, state, out)
                assert code == 0, case
                file: Path = repo / "pm" / "ledger.jsonl"
                weeks: list[Path] = list(repo.glob("pm/ledger/*/*-ledger.jsonl"))
                if state == "an empty file":  # rk migrate moves it
                    for argv in (("migrate",), ("list",)):
                        p = _rk_cli(*argv, "--repo", str(repo))
                        assert p.returncode == 0, (case, p.stderr)
                elif state == "one file":
                    assert file.read_text() == "{}\n" and not weeks, case
                elif state == "weekly files without a marker":
                    assert not file.exists() and len(weeks) == 1, case
                    assert "pm/ledger.jsonl" in out, case
                else:
                    assert b'"ev": "form"' in file.read_bytes(), case
                    assert len(weeks) == 1, case


def test_gitattributes_block() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        ga: Path = repo / ".gitattributes"
        line: str = "pm/ledger.jsonl merge=union text eol=lf"
        weeks: str = "pm/ledger/**/*.jsonl merge=union text eol=lf"
        record: str = "pm/stages/*/LEDGER.md merge=union"  # T-728
        text: str = ga.read_text()
        assert text == (
            f"{kit_files.GI_START}\n{line}\n{weeks}\n{record}\n{kit_files.GI_END}\n"
        ), text
        _g(repo, "init", "-q")
        week: str = "pm/ledger/2026/12-W52-ledger.jsonl"
        attr: str = _g(repo, "check-attr", "merge", "--", week)
        assert attr.strip().endswith("merge: union"), attr
        assert "pm/backups/" in (repo / ".gitignore").read_text()
        above: str = "*.png binary\n"
        ga.write_text(above + text.replace(line, "OLD") + "tail")
        before: dict[str, bytes | None] = snapshot(repo)
        code, out = run(kit_sync.cmd_sync, repo, False, False)
        assert code == 0 and "== .gitattributes ==" in out and f"+{line}" in out, out
        assert snapshot(repo) == before, "dry run wrote something"
        assert run(kit_sync.cmd_sync, repo, True, False)[0] == 0
        text = ga.read_text()
        assert text.startswith(above) and text.endswith("tail"), text
        assert line in text and "OLD" not in text, text
        assert (
            text.count(kit_files.GI_START) == 1 and text.count(kit_files.GI_END) == 1
        ), text
        assert "up to date" in run(kit_sync.cmd_sync, repo, True, False)[1]


# ---- Task 3: add-kind + upgrade -----------------------------------------------


def test_add_kind() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        shutil.rmtree(repo / "pm/kinds")
        code, out = run(kit_setup.cmd_add_kind, repo, "experiment")
        assert code == 0, out
        app: str = appendix(repo)
        assert kit_files.kinds_block(["paper", "experiment"]) in app, app
        assert kit_files.active_kinds(app) == ["paper", "experiment"]
        assert (repo / "pm/kinds/experiment.md").is_file()


# ---- Task 4: sync -------------------------------------------------------------


def test_sync_updates_kind() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["software"], "full", "user")[0] == 0
        kfile: Path = repo / "pm/kinds/software.md"
        old: str = kfile.read_text()
        tpl: Path = kit_files.TEMPLATE_DIR / "kinds/software.md"
        # Version bump + new rule: the old stamp must not count as a drop.
        new_tpl: str = tpl.read_text().replace(": T1 -->", ": T2 -->") + "new rule\n"
        tpl.write_text(new_tpl)
        code, out = run(kit_sync.cmd_sync, repo, False, False)
        assert code == 0 and "+new rule" in out and "DROPPED" not in out, out
        assert kfile.read_text() == old
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        assert code == 0, out
        assert kfile.read_text() == new_tpl
        assert "up to date" in run(kit_sync.cmd_sync, repo, False, False)[1]


def test_sync_kind_drop_refused() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["software"], "full", "user")[0] == 0
        kfile: Path = repo / "pm/kinds/software.md"
        edited: str = kfile.read_text() + "my local line\n"
        kfile.write_text(edited)
        code, out = run(kit_sync.cmd_sync, repo, False, False)
        assert code == 0 and "DROPPED" in out and "my local line" in out, out
        assert "  pm/kinds/software.md | my local line\n" in out, out
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        assert code == 2, out
        assert kfile.read_text() == edited
        code, out = run(kit_sync.cmd_sync, repo, True, True)
        assert code == 0, out
        assert (
            kfile.read_text()
            == (kit_files.TEMPLATE_DIR / "kinds/software.md").read_text()
        )
        agents: Path = repo / "AGENTS.md"  # an own rule in rk's part of AGENTS.md
        mine: str = agents.read_text().replace("\n## ", "\nmy rule\n## ", 1)
        agents.write_text(mine)
        assert run(kit_sync.cmd_sync, repo, True, False)[0] == 2
        assert agents.read_text() == mine


# ---- Tasks 5-8: real template content (other teammates deliver it) -----------


def test_init_real_template() -> None:
    """Round trip on the shipped template (needs Task 5 core AGENTS.md)."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d)
        code, out = run(kit_setup.cmd_init, repo, ["software", "paper"], "full", "user")
        assert code == 0, out
        app: str = appendix(repo)
        assert kit_files.get_field(app, "Mode") == "full", app
        assert kit_files.get_field(app, "Git policy") == "user commits", app
        assert kit_files.active_kinds(app) == ["paper", "software"], app
        assert app.count("<!-- rk:kinds -->") == 1, app
        code, out = run(kit_sync.cmd_sync, repo, False, False)
        assert code == 0 and "up to date" in out, out


# ---- the core AGENTS.md holds only the parts of the repo's own setup ----------

VARIANTS: list[tuple[str, str, str]] = [
    (g, m, p) for g in ("user", "orchestrator", "integrator")
    for m in ("full", "light") for p in ("tracked", "local")
]


def _when(names: str, line: str) -> str:
    return f"<!-- rk:when {names} -->\n{line}\n<!-- /rk:when -->\n"


FAKE_PARTS: str = (
    "<!-- research-kit: T1 -->\n# core\nrule A\n"
    + _when("user", "user rule") + _when("orchestrator integrator", "worktree rule")
    + _when("orchestrator tracked", "ledger rule") + _when("full", "stage rule")
    + _when("light", "no stages") + _when("local", "local rule") + "tail\n"
    + FAKE_CORE[FAKE_CORE.index("## Project appendix"):]
)


def _fake_lines(git: str, mode: str, pm: str) -> list[str]:
    """The generic lines FAKE_PARTS gives a repo with these values."""
    return [
        "<!-- research-kit: T1 -->",
        f"<!-- rk:written-for git={git} mode={mode} pm={pm} -->", "# core", "rule A",
        *["user rule"] * (git == "user"), *["worktree rule"] * (git != "user"),
        *["ledger rule"] * (git == "orchestrator" and pm == "tracked"),
        "stage rule" if mode == "full" else "no stages",
        *["local rule"] * (pm == "local"), "tail",
    ]


def _parts_repo(root: Path) -> Path:
    repo: Path = setup(root)
    (kit_files.TEMPLATE_DIR / "AGENTS.md").write_text(FAKE_PARTS)
    return repo


def _generic(repo: Path) -> list[str]:
    return kit_files.split((repo / "AGENTS.md").read_text(), "repo")[0].splitlines()


def _edit(repo: Path, old: str, new: str) -> None:
    path: Path = repo / "AGENTS.md"
    text: str = path.read_text()
    assert old in text, old
    path.write_text(text.replace(old, new, 1))


def _behind(repo: Path) -> list[str]:
    """What the doctor lists as a rule file behind the kit."""
    out: str = run(rk.ledger.cli.main, ["doctor", "--repo", str(repo)])[1]
    m: re.Match[str] | None = re.search(
        r"(?m)^SOFT rule file behind the kit .*\n((?:  .*\n)+)", out
    )
    return [ln.strip() for ln in m.group(1).splitlines()] if m else []


def test_init_writes_only_the_parts_of_the_setup() -> None:
    for git, mode, pm in VARIANTS:
        with tempfile.TemporaryDirectory() as d:
            repo: Path = _parts_repo(Path(d))
            code, out = runk(kit_setup.cmd_init, repo, ["paper"], mode, git, pm=pm)
            if (git, pm) == ("integrator", "tracked"):
                assert code == 1 and out == kit_setup.INTEGRATOR_REFUSAL + "\n", out
                head: str = kit_files.split(kit_files.render_core(
                    FAKE_PARTS, {"git": git, "mode": mode, "pm": pm}), "t")[0]
                assert head.splitlines() == _fake_lines(git, mode, pm), head
                continue
            assert code == 0, out
            assert _generic(repo) == _fake_lines(git, mode, pm), _generic(repo)
            assert _behind(repo) == [], (git, mode, pm)
            assert "up to date" in runk(kit_sync.cmd_sync, repo, False, False)[1]


def test_switched_setup_is_named_by_the_doctor_and_mended_by_sync() -> None:
    """Every ordered pair of variants a repo may have: the appendix and the config
    change, the doctor says which value, sync mends it and drops nothing."""
    allowed: list[tuple[str, str, str]] = [
        v for v in VARIANTS if (v[0], v[2]) != ("integrator", "tracked")
    ]
    for old in allowed:
        for new in allowed:
            if old == new:
                continue
            with tempfile.TemporaryDirectory() as d:
                repo: Path = _parts_repo(Path(d))
                assert runk(kit_setup.cmd_init, repo, ["paper"], old[1], old[0],
                            pm=old[2])[0] == 0
                _edit(repo, f"Git policy: {old[0]} commits",
                      f"Git policy: {new[0]} commits")
                _edit(repo, f"Mode: {old[1]}", f"Mode: {new[1]}")
                (repo / "pm/config.json").write_text(json.dumps({"pm": new[2]}))
                want: str = ", ".join(
                    f"{k}={b} (written for {a})"
                    for k, a, b in zip(("git", "mode", "pm"), old, new) if a != b
                )
                assert _behind(repo) == [f"AGENTS.md does not fit {want}"], (old, new)
                start: str = run(
                    rk.ledger.cli.main, ["doctor", "--start", "--repo", str(repo)])[1]
                assert f"AGENTS.md does not fit {want}: run " in start, start
                code, out = runk(kit_sync.cmd_sync, repo, True, False)
                assert code == 0 and "DROPPED" not in out, (old, new, out)
                assert _generic(repo) == _fake_lines(*new), (old, new)
                assert _behind(repo) == []


def test_upgrade_leaves_an_edited_or_older_file_to_sync() -> None:
    for old, new in (("rule A\n", "rule A\nmy own rule\n"), ("T1 -->", "T0 -->")):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = _parts_repo(Path(d))
            assert run(kit_setup.cmd_init, repo, ["paper"], "light", "user")[0] == 0
            _edit(repo, old, new)
            agents: Path = repo / "AGENTS.md"
            agents.write_text(
                agents.read_text().replace("\nMode: light\n", "\nMode: light (ask)\n")
            )
            before: list[str] = _generic(repo)
            code, out = run(kit_setup.cmd_upgrade, repo)
            assert code == 0 and "run sync" in out, out
            assert kit_files.get_field(appendix(repo), "Mode") == "full (ask)"
            assert kit_files.set_git("Git policy: user commits (x)\n", "integrator") \
                == "Git policy: integrator commits (x)\nIntegrator: <session name>\n"
            assert (repo / "pm/stages").is_dir() and _generic(repo) == before
            assert _behind(repo) == ["AGENTS.md does not fit mode=full (written for "
                                     "light)"]


# the numbered headings of a written AGENTS.md
SECTIONS_FULL: list[str] = (
    "0 1 2 3 3.1 3.2 3.3 4 4.1 4.2 4.4 5 5.1 5.2 5.3 5.4 6 7 8").split()
SECTIONS_LIGHT: list[str] = "0 1 2 3 4 4.1 4.2 4.4 5 5.1 5.2 5.3 5.4 6 7 8 9".split()


def _block(repo: Path) -> str:
    return (repo / "CLAUDE.md").read_text()


def _init(repo: Path) -> None:
    code, out = run(kit_setup.cmd_init, repo, ["software"], "light", "user")
    assert code == 0, out


def test_compact_block_preserves_user_text() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        _init(repo)
        above: str = "# My repo\n\nuser rule 1  \n\tuser rule 2\n\n"
        below: str = "\n## Mine\nkeep me\nno trailing newline"
        old: str = (
            f"{kit_files.CB_START}\n## Compact Instructions\nOLD "
            f"TEXT\n{kit_files.CB_END}\n"
        )
        (repo / "CLAUDE.md").write_text(above + old + below)
        assert run(kit_sync.cmd_sync, repo, False, False)[0] == 0  # a dry run
        assert (repo / "CLAUDE.md").read_text() == above + old + below
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        assert code == 0, out
        text: str = _block(repo)
        assert text.startswith(above) and text.endswith(below), text
        assert "OLD TEXT" not in text and "Keep verbatim" in text, text
        assert text.count(kit_files.CB_START) == 1, text


def test_global_rules() -> None:
    with tempfile.TemporaryDirectory() as d:
        setup(Path(d))
        f: Path = Path(d) / "home" / "CLAUDE.md"
        before: dict[str, bytes | None] = snapshot(Path(d))
        code, out = run(kit_sync.cmd_global_rules, f, False)
        assert code == 0 and "dry run" in out and "team roles" in out, out
        assert snapshot(Path(d)) == before and not f.exists()
        code, out = run(kit_sync.cmd_global_rules, f, True)
        body: str = (kit_files.TEMPLATE_DIR / "global-claude.md").read_text()
        want: str = f"{kit_files.GB_START}\n{body}{kit_files.GB_END}\n"
        assert code == 0 and f.read_text() == want, f.read_text()
        _, out = run(kit_sync.cmd_global_rules, f, True)
        assert out == "up to date\n" and f.read_text() == want, out
        above: str = "# Mine\n\n\tuser rule  \n"
        below: str = "\n## Tail\nno trailing newline"
        f.write_text(above + want.replace("team roles", "OLD") + below)
        run(kit_sync.cmd_global_rules, f, True)
        text: str = f.read_text()
        assert text == above + want + below, text
        assert kit_files.CB_START not in text


def test_ledger_end_to_end() -> None:
    """Spec 9: open, spawn, close, decide, supersede; no git call; one file dirty."""
    real_git: str | None = shutil.which("git")
    assert real_git is not None, "git not found"
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = root / "repo"
        repo.mkdir()
        code, out = run(kit_setup.cmd_init, repo, ["software"], "full", "user")
        assert code == 0, out
        fake: Path = root / "fakebin"
        fake.mkdir()
        marker: Path = root / "git-called"
        stand.stand_in(fake / "git", f"#!/bin/sh\ntouch '{marker}'\n")
        genv: dict[str, str] = {
            **os.environ,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        }
        git: list[str] = [
            real_git, "-C", str(repo), "-c", "user.name=t",
            "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
            "-c", "core.hooksPath=/dev/null",
        ]  # fmt: skip
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "base"]):
            r = subprocess.run([*git, *args], env=genv, capture_output=True, text=True)
            assert r.returncode == 0, r.stderr
        tenv: dict[str, str] = {
            **os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}"
        }

        def tool(*argv: str, stdin: str = "") -> str:
            r = subprocess.run(
                [sys.executable, "-I", str(RK_PY), *argv, "--repo", str(repo)],
                env=tenv, input=stdin, capture_output=True, text=True,
            )  # fmt: skip
            assert r.returncode == 0, (argv, r.stdout, r.stderr)
            return r.stdout

        why: tuple[str, ...] = ("--then", "nothing:d", "--because", "d")  # D-636
        tool("add", "decision", "metric dE76", "--owner", "user", "--desc", "d", *why)
        tool("add", "stage", "software-x", "--open", "--desc", "d",
             "--why", "d", "--why-by", "agent", "--from", "D-1")
        tool("add", "task", "build", "--owner", "sr1", "--note", "n", "--desc", "d")
        tool(
            "brief-check", "--who", "hook",
            stdin="You are sr1\nDELIVERABLE: d\nTASK: T-1\n",
        )  # fmt: skip
        tool("supersede", "D-1", "metric dE00", "--owner", "user", "--desc", "d", *why)
        assert not marker.exists(), "the tool called git"
        # a close with a --ref file reads git (uncommitted-ref warning, DB-78)
        tool("close", "T-1", "--note", "done", "--ref", "AGENTS.md",
             "--desc", "Done.")  # the ref must exist; DB-89: an ending needs --desc
        assert marker.exists(), "close with --ref did not check git status"
        status: str = (repo / "pm" / "STATUS.md").read_text()
        recent: str = status.split("## Recent decisions", 1)[1].split("\n## ", 1)[0]
        assert "D-2" in recent and "D-1" not in status and "T-1" not in status, status
        stages: str = status.split("## Stages", 1)[1].split("\n## ", 1)[0]
        assert "S-1" in stages, status
        r = subprocess.run(
            [*git, "status", "--porcelain"], env=genv, capture_output=True, text=True
        )
        (week,) = (repo / "pm" / "ledger").glob("*/*-ledger.jsonl")
        assert r.stdout == f" M {week.relative_to(repo).as_posix()}\n", r.stdout


# ---- local-only mode (S-4, design-local-only-mode R2 to R14; W1: red first) ---
# `rk init|sync --pm local` declares pm/config.json {"pm": "local"} and writes
# a block into git's exclude file instead of .gitignore/.gitattributes. Texts
# are those of design I4 (block) and I5 (output lines).

START_LOCAL: str = "# >>> research-kit (local only)"


def block(prefix: str = "") -> str:
    """The exclude block of design I4 (addendum v2, D-76, D-77, D-78): anchored to
    the repo folder, `prefix` = its path below the git top level ("" or "sub/");
    its start line carries the prefix (D-78), so each kit folder owns a block."""
    body: str = "".join(
        f"/{prefix}{p}\n" for p in ("pm/", "AGENTS.md", "CLAUDE.md", "**/_dry/")
    )
    start: str = f"{START_LOCAL} {prefix}" if prefix else START_LOCAL
    return f"{start}\n{body}# <<< research-kit\n"


BLOCK: str = block()  # a repo folder at the git top level
OLD_BLOCK: str = f"{START_LOCAL}\nOLD\n# <<< research-kit\n"
TRACKED_BLOCK: str = "# >>> research-kit\npm/waste/\n# <<< research-kit\n"
CONFIG_LOCAL: str = '{\n  "pm": "local"\n}\n'
CONFIG_TRACKED: str = '{\n  "pm": "tracked"\n}\n'
REFUSAL: str = (
    "pm/ has files in git; local-only needs them untracked first "
    "(git rm -r --cached pm/ is yours to run)"
)
NOTE_EXCLUDE: str = (
    "note: .git/info/exclude holds a research-kit block; remove it by hand"
)
BROKEN: list[tuple[str, str]] = [  # (file text, <what> of design I2)
    ("[1]\n", "not a JSON object"),
    ("{torn", "not a JSON object"),
    ('{"pm": "x"}', '"pm" must be "local" or "tracked"'),
    ('{"pm": 1}', '"pm" must be "local" or "tracked"'),
]


def runk(fn: Callable[..., int], *args: object, **kw: object) -> tuple[int, str]:
    """Like run, with keyword arguments (pm=...)."""
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code: int = fn(*args, **kw)
    return code, buf.getvalue()


@contextlib.contextmanager
def _path(value: str) -> Iterator[None]:
    """PATH set to `value`, restored afterwards."""
    old: str | None = os.environ.get("PATH")
    os.environ["PATH"] = value
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = old


@contextlib.contextmanager
def _git_exe(root: str) -> Iterator[None]:
    """The real git also under the name git.exe, the only one the hooks start with the
    Windows switch on. On Windows it has that name."""
    folder: Path = Path(root) / "git-exe"
    if not stand.WINDOWS:
        folder.mkdir()
        stand.stand_in(folder / "git.exe", '#!/bin/sh\nexec git "$@"\n')
    with _path(f"{os.environ['PATH']}{os.pathsep}{folder}"):
        yield


def _g(repo: Path, *args: str) -> str:
    """A real git command in `repo` without the user's config; its stdout."""
    exe: str | None = shutil.which("git")
    assert exe is not None, "git not found"
    r: subprocess.CompletedProcess[str] = subprocess.run(
        [exe, "-C", str(repo), "-c", "user.name=t",
         "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
         "-c", "core.hooksPath=/dev/null", *args],
        env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1",
             "GIT_CONFIG_GLOBAL": "/dev/null"},
        capture_output=True, text=True,
    )  # fmt: skip
    assert r.returncode == 0, (args, r.stderr)
    return r.stdout


def _git_repo(root: Path) -> Path:
    """setup(root) plus `git init` in its repo dir."""
    repo: Path = setup(root)
    _g(repo, "init", "-q")
    return repo


def _tree(repo: Path) -> dict[str, bytes | None]:
    """snapshot without .git (git's own files change by themselves)."""
    return {
        k: v for k, v in snapshot(repo).items()
        if k != ".git" and not k.startswith(".git/")
    }


def _excl(repo: Path) -> Path:
    return repo / ".git/info/exclude"


def _excl_text(repo: Path) -> str:
    return _excl(repo).read_text() if _excl(repo).exists() else ""


def _config_but_trail(repo: Path) -> str:
    """The text of pm/config.json without the key `trail_since`, which every install
    of the commit hook in a git repo leaves there (T-498)."""
    text: str = (repo / "pm/config.json").read_text()
    cfg: dict[str, object] = json.loads(text)
    assert text == json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", text
    assert isinstance(cfg.pop("trail_since"), str), text
    return json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"


# R4: broken config: init, sync (dry run and write), add-kind, upgrade exit 1,
# print a line with `pm/config.json: <what>` and write nothing
def test_local_broken_config_writes_nothing() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = setup(root)
        assert run(kit_setup.cmd_init, repo, ["paper"], "light", "user")[0] == 0
        fresh: Path = root / "fresh"  # init: no AGENTS.md yet
        (fresh / "pm").mkdir(parents=True)
        for text, what in BROKEN:
            want: str = f"pm/config.json: {what}"
            (repo / "pm/config.json").write_text(text)
            before: dict[str, bytes | None] = _tree(repo)
            calls: list[tuple[str, Callable[..., int], tuple[object, ...]]] = [
                ("sync", kit_sync.cmd_sync, (repo, False, False)),
                ("sync --write", kit_sync.cmd_sync, (repo, True, False)),
                ("add-kind", kit_setup.cmd_add_kind, (repo, "software")),
                ("upgrade", kit_setup.cmd_upgrade, (repo,)),
            ]
            for name, fn, args in calls:
                code, out = run(fn, *args)
                assert code == 1 and want in out, (name, text, out)
                assert _tree(repo) == before, (name, text)
            (fresh / "pm/config.json").write_text(text)
            before = _tree(fresh)
            code, out = run(kit_setup.cmd_init, fresh, ["paper"], "light", "user")
            assert code == 1 and want in out, ("init", text, out)
            assert _tree(fresh) == before, ("init", text)


# R9, I1, I4, I5i: init in a git repo: config, one exclude block, nothing else
def test_local_init_in_git_repo() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _git_repo(Path(d))
        old: str = _excl_text(repo)
        code, out = runk(
            kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local"
        )
        assert code == 0, out
        assert _config_but_trail(repo) == CONFIG_LOCAL
        text: str = _excl(repo).read_text()
        assert text.startswith(old) and text.endswith(BLOCK), text
        assert text.count(START_LOCAL) == 1 and text.count(kit_files.GI_END) == 1, text
        assert not (repo / ".gitignore").exists(), "init wrote .gitignore"
        assert not (repo / ".gitattributes").exists(), "init wrote .gitattributes"
        assert "pm/config.json" in out and ".git/info/exclude" in out, out
        assert ".gitignore" not in out and ".gitattributes" not in out, out
        assert _g(repo, "status", "--porcelain") == "", "something is not excluded"
        _g(repo, "check-ignore", "-q", "pm/ledger.jsonl")  # rc 0: ignored
        (Path(d) / "two").mkdir()  # a worktree: git reads the main one's exclude file
        main: Path = _git_repo(Path(d) / "two")
        _g(main, "commit", "-q", "--allow-empty", "-m", "c")
        wt: Path = Path(d) / "wt"
        _g(main, "worktree", "add", "-q", "-b", "wtb", str(wt))
        assert runk(
            kit_setup.cmd_init, wt, ["paper"], "full", "user", pm="local")[0] == 0
        assert _g(wt, "status", "--porcelain") == "", "private records show in git"


# R9: text outside the markers stays byte-equal; a 0.2.5 tracked block in the
# exclude file (start line `# >>> research-kit`) is never matched by the block
def test_local_exclude_block_keeps_text_outside() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        (root / "a").mkdir()
        repo: Path = _git_repo(root / "a")  # appended after other text
        other: str = f"{START_LOCAL} sub/two/\nits/\n# <<< research-kit\n"
        above: str = f"# mine\nmy/\n{TRACKED_BLOCK}\n{other}mid/\n"  # another kit's
        _excl(repo).write_text(above)
        code, out = runk(
            kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local"
        )
        assert code == 0, out
        text: str = _excl(repo).read_text()
        assert text.startswith(above) and text.endswith(BLOCK), text
        assert text.count(START_LOCAL) == 2, text
        (root / "b").mkdir()
        repo = _git_repo(root / "b")  # last line without a newline
        _excl(repo).write_text("mine/")
        assert (
            runk(kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local")[0]
            == 0
        )
        text = _excl(repo).read_text()
        assert text.startswith("mine/\n") and text.endswith(BLOCK), text
        assert text.count(START_LOCAL) == 1, text
        (root / "c").mkdir()
        repo = _git_repo(root / "c")  # an old block is refreshed in place
        below: str = "\nbelow/\nno-newline-at-end"
        _excl(repo).write_text(above + OLD_BLOCK + below)
        assert (
            runk(kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local")[0]
            == 0
        )
        assert _excl(repo).read_text() == above + BLOCK + below, _excl(repo).read_text()


# R12, I5h: `--pm local` with files of pm/ in git: exit 1, the refusal, nothing
# written (AGENTS.md included), for init and for sync (dry run and write)
def test_local_refuses_tracked_pm() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        (root / "a").mkdir()
        repo: Path = _git_repo(root / "a")
        (repo / "pm").mkdir()
        (repo / "pm/x.md").write_text("x\n")
        _g(repo, "add", "pm/x.md")
        before: dict[str, bytes | None] = _tree(repo)
        excl: bytes = _excl(repo).read_bytes()
        code, out = runk(
            kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local"
        )
        assert code == 1 and REFUSAL in out, out
        assert _tree(repo) == before and not (repo / "AGENTS.md").exists()
        assert _excl(repo).read_bytes() == excl
        (root / "b").mkdir()
        repo = _git_repo(root / "b")
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        _g(repo, "add", "pm/ledger.jsonl")
        before = _tree(repo)
        excl = _excl(repo).read_bytes()
        for write in (False, True):
            code, out = runk(kit_sync.cmd_sync, repo, write, False, pm="local")
            assert code == 1 and REFUSAL in out, (write, out)
            assert _tree(repo) == before, write
            assert _excl(repo).read_bytes() == excl, write


# R13, I5g, I5e: `sync --pm tracked --write` on a local repo: config tracked,
# the 0.2.5 blocks, the exclude file byte-equal, the note
def test_local_switch_to_tracked() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _git_repo(Path(d))
        assert (
            runk(kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local")[0]
            == 0
        )
        excl: bytes = _excl(repo).read_bytes()
        before: dict[str, bytes | None] = _tree(repo)
        code, out = runk(kit_sync.cmd_sync, repo, False, False, pm="tracked")  # dry run
        assert code == 0 and NOTE_EXCLUDE in out, out
        assert "== .gitignore ==" in out, out
        assert _tree(repo) == before, "a dry run wrote something"
        code, out = runk(kit_sync.cmd_sync, repo, True, False, pm="tracked")
        assert code == 0, out
        assert NOTE_EXCLUDE in out and "wrote pm/config.json" in out, out
        assert "wrote .gitignore" in out and "wrote .gitattributes" in out, out
        assert _config_but_trail(repo) == CONFIG_TRACKED
        assert (repo / ".gitignore").read_text() == kit_files.gitignore_text(""), out
        line: str = "pm/ledger.jsonl merge=union text eol=lf"
        record: str = "pm/stages/*/LEDGER.md merge=union"  # T-728
        weeks: str = "pm/ledger/**/*.jsonl merge=union text eol=lf"
        want: str = (
            f"{kit_files.GI_START}\n{line}\n{weeks}\n{record}\n{kit_files.GI_END}\n"
        )
        assert (repo / ".gitattributes").read_text() == want
        assert _excl(repo).read_bytes() == excl, "the exclude file was changed"
        code, out = run(kit_sync.cmd_sync, repo, True, False)  # now a tracked repo
        assert code == 0 and "up to date" in out and "note:" not in out, out
        cfg: Path = repo / "pm/config.json"  # the user's own setting stays
        cfg.write_text('{"sandbox": "off", "pm": "tracked"}')
        assert runk(kit_sync.cmd_sync, repo, True, False, pm="local")[0] == 0
        kept: dict[str, object] = json.loads(cfg.read_text())
        assert (kept.get("sandbox"), kept["pm"]) == ("off", "local"), kept


# ---- debt batch (S-4, design-debt-batch R1, R2, R7, R10, R22 to R25; T-82) ----
# Red first, except R1, R2 and R7 (jr1 writes those texts in parallel).

PLUGIN_ROOT: Path = stand.PLUGIN  # 0.3.3 W1 (D-457)


def test_a_character_the_output_cannot_show_ends_no_command() -> None:  # T-929
    """rk add had written its entry before the print failed, so it was run twice. The
    code of the character stands for it, a "?" would be taken for the text. On Windows,
    and for a hook, rk always writes UTF-8, which can show the character."""
    code: str = "utf-8" if stand.WINDOWS else "latin-1"
    shown: str = "\U0001f600" if stand.WINDOWS else r"\U0001f600"
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d) / "repo"
        (repo / "pm").mkdir(parents=True)
        ledger_lines.init(repo)
        env: dict[str, str] = stand.bare_env(
            PYTHONIOENCODING="latin-1", RK_SESSION_ID="rk-test-sid", HOME=d,
            XDG_CACHE_HOME=str(Path(d) / "cache"),
        )

        def said(*argv: str) -> str:  # no -I: it drops the encoding asked for
            r: subprocess.CompletedProcess[str] = subprocess.run(
                [sys.executable, str(RK_PY), *argv, "--repo", str(repo)],
                env=env, capture_output=True, encoding=code,
            )
            assert r.returncode == 0, (argv, r.stdout, r.stderr[-400:])
            return r.stdout

        said("add", "task", "job \U0001f600 one", "--note", "n", "--desc", "d")
        out: str = said("list")
        assert out.count(f"job {shown} one") == 1, out  # written, and once
        r = subprocess.run(
            [sys.executable, str(RK_PY), "list", "--repo", str(repo)],
            env={**env, "RK_HOOK_CALL": str(repo)}, capture_output=True,
        )
        assert "job \U0001f600 one".encode() in r.stdout, r
        said("add", "decision", "smile \U0001f600 often", "--owner", "user",
             "--note", "n", "--desc", "d", "--then", "nothing:n", "--because", "b")
        said("pin", "D-1", "--note", "n")
        out = said("session-start")
        assert f"smile {shown} often" in out, out
        # who read the output is gone, as with `| head`: short and long output
        unread: dict[tuple[str, ...], int] = {
            ("list",): 1, ("--help",): 1, ("add", "event", "unread", "--desc", "d"): 0
        }
        for argv, code_then in unread.items():
            if stand.WINDOWS:  # it has another error for this
                break
            read_end, write_end = os.pipe()
            os.close(read_end)
            r = subprocess.run(
                [sys.executable, str(RK_PY), *argv], cwd=repo, env=env,
                stdout=write_end, stderr=subprocess.PIPE,
            )
            os.close(write_end)
            assert r.returncode == code_then and b"Traceback" not in r.stderr, r
            assert b"Exception ignored" not in r.stderr, r
            if not code_then:  # written, and once
                assert said("list", "--type", "event", "--all").count("unread") == 1


def test_text_io_names_utf8() -> None:
    """Every text read names encoding=, every text write goes through the UTF-8
    LF helper: the Windows default is the code page (cp1252) and \\r\\n. A source
    check, because here (UTF-8 mode, \\n) a missing encoding= cannot fail."""
    for name in ("rk.py", *(f"kit/{n}.py" for n in ("files", "setup", "sync", "tiers")),
                *_parts("ledger")):
        tree: ast.Module = ast.parse((RK_PY.parent / name).read_text("utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)):
                continue
            attr: str = node.func.attr
            kws: set[str | None] = {k.arg for k in node.keywords}
            where: str = f"{name}:{node.lineno}"
            if attr == "read_text":
                assert "encoding" in kws, where
            elif attr == "write_text":
                raise AssertionError(f"{where}: write_text; use write_utf8")
            elif attr == "open" and not (
                isinstance(node.func.value, ast.Name)
                and node.func.value.id in ("os", "webbrowser")
            ):
                mode: object = next(
                    (a.value for a in node.args[:1] if isinstance(a, ast.Constant)),
                    "r",
                )
                assert (isinstance(mode, str) and "b" in mode) or "encoding" in kws, (
                    where
                )


WIN_START: str = '''\
"""rk.py with no fcntl at all (as on Windows, DB-81) and a no-op msvcrt:
argv[1] = rk.py, argv[2] = an empty repo dir. Prints "<command> -> <rc>"."""
import importlib.util, sys, types
import subprocess  # before the fake msvcrt, which it would take for the real one
sys.modules["fcntl"] = None  # any "import fcntl" now raises ImportError
rk_py, repo = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("rk", rk_py)
rk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rk)
m = types.ModuleType("msvcrt")
m.LK_UNLCK, m.LK_LOCK, m.LK_NBLCK = 0, 1, 2
m.locking = lambda fd, mode, n: None
sys.modules["msvcrt"] = m
rk.ledger.constants.WINDOWS = True
for argv in (["init", repo, "--kinds", "software", "--mode", "light"],
             ["add", "task", "t", "--note", "n", "--desc", "d", "--repo", repo],
             ["list", "--repo", repo], ["doctor", "--repo", repo],
             ["ui", "--status"]):
    sys.argv = [rk_py, *argv]
    print(f"{argv[0]} -> {rk.main()}", flush=True)
'''


def test_windows_start_without_fcntl() -> None:
    """DB-81: with fcntl unimportable and the Windows paths on, init, add,
    list, doctor and ui --status run (simulated: no real Windows here)."""
    with tempfile.TemporaryDirectory() as d:
        sim: Path = Path(d) / "win_start.py"
        sim.write_text(WIN_START, encoding="utf-8")
        repo: Path = Path(d) / "repo"
        repo.mkdir()
        r: subprocess.CompletedProcess[str] = subprocess.run(
            [sys.executable, "-I", str(sim), str(RK_PY), str(repo)],
            capture_output=True, text=True, timeout=120,
        )
        rcs: list[str] = [ln for ln in r.stdout.splitlines() if " -> " in ln]
        assert r.returncode == 0 and rcs == [
            f"{c} -> 0" for c in ("init", "add", "list", "doctor", "ui")
        ], (r.stdout, r.stderr)
        files: list[Path] = sorted((repo / "pm").rglob("*.jsonl"))
        assert len(files) == 2, files  # the marker and this week's file
        assert all(b"\r" not in f.read_bytes() for f in files), files


HOOKS: Path = PLUGIN_ROOT / "hooks"


def _hook_module() -> ModuleType:
    """hook/main.py, loaded by path (D-131: the hooks' one implementation;
    0.3.2 W1: it moved from the plugin's hooks folder into the package).
    Its parts are read anew too: what a test sets on one is gone with the next load."""
    for part in _parts("hook"):
        stand.forget(part[:-3].replace("/", "."))
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        "hook_t", RK_PY.parent / "hook" / "main.py"
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def judged(
    h: ModuleType, cmd: str, powershell: bool = False, ledger: bool = True, cwd: str = ""
) -> tuple[str, str]:
    """What the delete guard says of `cmd`: the kind and the reason."""
    return h.hook.guard.delete.verdict(
        h.hook.base.Call(), cmd, powershell, ledger, cwd
    )[:2]


def _rk_cli(*argv: str) -> subprocess.CompletedProcess[str]:
    """rk.py <argv> as a child process, output captured."""
    return subprocess.run(
        [sys.executable, "-I", str(RK_PY), *argv], capture_output=True, text=True
    )


def test_package_data_ships_every_data_file_and_no_test() -> None:  # 0.3.2 W1 m6, N5
    """Every non-test, non-.py file of the package matches a package-data glob of
    pyproject.toml, and no test-* or test_* file does. Not shipped on purpose: the
    viewer's sources (ui/ but ui/dist)."""
    text: str = (stand.REPO / "pyproject.toml").read_text(encoding="utf-8")
    m: re.Match[str] | None = re.search(r"(?ms)^research_kit = \[(.*?)\]", text)
    assert m is not None, "no package-data list"
    globs: list[str] = re.findall(r'"([^"]+)"', m.group(1))
    pkg: Path = stand.PKG
    shipped: set[Path] = {p for g in globs for p in pkg.glob(g) if p.is_file()}
    data: set[Path] = set()
    for d, dirs, files in os.walk(pkg):
        rel: tuple[str, ...] = Path(d).relative_to(pkg).parts
        dirs[:] = [
            x for x in dirs
            if not x.startswith(".") and x not in ("__pycache__", "node_modules")
            and not (rel == ("ui",) and x != "dist")
        ]
        if rel == ("ui",):  # the viewer's sources and build files, not shipped
            continue
        data |= {
            Path(d) / f for f in files
            if not f.startswith((".", "test-", "test_")) and not f.endswith(".py")
        }
    assert data, "no data files found"
    assert data <= shipped, sorted(str(p.relative_to(pkg)) for p in data - shipped)
    tests: list[str] = sorted(
        str(p.relative_to(pkg)) for p in shipped if p.name.startswith(("test-", "test_"))
    )
    assert not tests, tests


def test_hook_caps_fit_the_hooks_json_timeout() -> None:  # 0.3.2 W1, crit13 m2
    """hooks.json gives every hook 30 s. RK_RECALL_WAIT is cut at 12 s, and all calls of one `rk hook` run share HOOK_BUDGET, so the longest path
    of every event ends under 28 s (+2 s the launcher's stdin wait, +2 s start)."""
    text: str = (PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8")
    timeouts: list[str] = re.findall(r'"timeout":\s*(\d+)', text)
    assert len(timeouts) == len(re.findall(r'"command":', text)) == 8, timeouts
    assert set(timeouts) == {"30"}, timeouts
    h: ModuleType = _hook_module()
    assert h.hook.base.RECALL_WAIT_MAX == 12.0 and h.hook.base.HOOK_BUDGET + 2 + 2 <= 28
    # one pointers call fits whole
    assert h.hook.base.RECALL_WAIT_MAX + 1 <= h.hook.base.HOOK_BUDGET
    from unittest import mock

    with mock.patch.dict(os.environ, {"RK_RECALL_WAIT": "99"}):
        assert h.hook.session._wait() == 12.0
    # the shared budget: a call is cut where the budget ends, and a call after its
    # end starts nothing. Not cut by the budget,
    # this program would end by itself with 0, long before its timeout
    base: ModuleType = h.hook.base
    slow: list[str] = [sys.executable, "-c", "import time; time.sleep(5)"]
    quick: list[str] = [sys.executable, "-c", "pass"]
    late = base.Call(time.monotonic() - base.HOOK_BUDGET + 0.5)
    rc, _ = late.run(slow, ".", most=60)
    assert rc == 124, rc
    assert late.run(quick, ".")[0] == 124
    # what one call has spent is not spent for the next
    assert base.Call().run(quick, ".")[0] == 0


def test_windows_hooks_run_the_installed_exe() -> None:
    """On Windows the hooks start the git.exe of a full folder on PATH, also where Python's own search stops at a program of the project or at a .bat, which
    cmd.exe would run."""
    from unittest import mock

    base: ModuleType = _hook_module().hook.base
    base.hook.constants.WINDOWS = True
    done: subprocess.CompletedProcess[bytes] = subprocess.CompletedProcess([], 0, b"")
    here: str = os.getcwd()
    with tempfile.TemporaryDirectory() as d:
        batch, installed, repo = (Path(d) / n for n in ("batch", "installed", "repo"))
        for folder, ending in ((batch, "bat"), (installed, "exe"), (repo, "exe")):
            folder.mkdir()
            (folder / f"git.{ending}").touch()
            (folder / f"git.{ending}").chmod(0o755)
        path: str = os.pathsep.join([".", "", str(batch), str(installed)])
        started: list[str] = []
        os.chdir(repo)
        try:
            with mock.patch.dict(os.environ, {"PATH": path}), \
                    mock.patch.object(shutil, "which") as which, \
                    mock.patch.object(subprocess, "run", return_value=done) as runs:
                for folder, ending in ((Path("."), "exe"), (batch, "bat")):
                    runs.call_args = None
                    which.side_effect = lambda name: os.path.join(
                        ".", folder, f"{name.split('.')[0]}.{ending}"
                    )
                    base.Call().run(["git", "status"], str(repo))
                    started.append(
                        runs.call_args.args[0][0] if runs.call_args else ""
                    )
        finally:
            os.chdir(here)
        assert started == [str(installed / "git.exe")] * 2, started


# one call per rk command that its parser accepts; a refusal later on is fine here
WHO_CALLS: dict[str, list[str]] = {
    "init": [".", "--kinds", "paper", "--mode", "light"], "add-kind": [".", "paper"],
    "upgrade": ["."], "sync": ["."], "global-rules": ["--claude-md", "none.md"],
    "migrate": ["--from", "none.jsonl"],  # a refusal: there is no such file
    "add": ["task", "t", "--note", "n", "--desc", "d"], "start": ["T-1"],
    "close": ["T-9", "--note", "n", "--desc", "d"],
    "drop": ["T-9", "--note", "n", "--desc", "d"],
    "shelve": ["T-9", "--note", "n", "--desc", "d"],
    "reopen": ["T-9", "--note", "n"], "set": ["T-1", "--note", "m"],
    "supersede": ["D-9", "t", "--desc", "d"], "check-again": ["T-1", "--still", "w"],
    "list": [], "show": ["T-1"],
    "search": ["t"], "recent": [], "render": [], "brief-check": ["none.md"],
    "import": ["none.jsonl"], "doctor": [], "reref": ["a", "b"],
    "stage-open": ["S-9"], "stage-close": ["S-9"],
    "stage-result": ["S-9", "--turns", "T-1"],
    "stage-rename": ["S-9", "x"], "stage-claim": ["S-9"], "stage-unclaim": ["S-9"],
    "stage-sessions": ["S-9"], "staged": ["T-9"], "land": ["T-9"],
    "teardown": ["T-9"], "token": [], "note": ["list"], "inbox": [],
    "find": ["t"], "inforce": [], "brief": [], "focus": [], "index": [],
    "pin": ["T-9"], "unpin": ["T-9"], "story": [], "trace": ["T-1"], "trail": [],
    "caps": [], "commit": ["none", "--title", "t"],  # a refusal: zed is a teammate
    "handoff": ["snapshot"], "task-brief": ["T-9", "--to", "jr1"], "guide": [],
    "ui": ["--statusline"], "run": ["--", "true"], "semantic": ["status"],
    "browser": ["tabs"],  # a refusal: zed has no task (test_browser.py)
    "session-start": [], "pointers": ["--kind", "file"], "hook": ["start"],
}
WHO_SAME: tuple[str, ...] = (  # read-only: --who changes nothing
    "note", "inbox", "story", "trace", "trail", "caps", "guide", "ui", "semantic",
    "list",
)


def test_every_command_takes_who() -> None:  # DB-287
    """--who NAME (and --who=NAME) is no usage error on any rk command; a command that
    only reads ignores it, a write still records it, and a --who before the command
    is refused, never dropped (the write would be logged as the lead's)."""
    # one line in `rk --help` for each command that rk starts
    shown: list[str] = re.findall(
        r"^[a-z ]{8}([a-z][a-z-]*) {2,}", _rk_cli("--help").stdout, re.M
    )
    real: list[str] = list(
        next(a for a in rk._parser()._actions if a.dest == "cmd").choices or []
    )
    assert sorted(shown) == sorted(real) == sorted(WHO_CALLS), (
        set(shown) ^ set(real), set(real) ^ set(WHO_CALLS)
    )
    # what each of them does, for the guard: a new command is put in one list (T-985)
    said_of: ModuleType = rk.ledger.constants
    lists: list[str] = [
        *said_of.RK_READS, *said_of.RK_LOGS, *said_of.RK_FILES, *said_of.RK_MORE
    ]
    assert sorted(lists) == sorted(WHO_CALLS), set(lists) ^ set(WHO_CALLS)
    assert said_of.RK_ALONE <= said_of.RK_READS | said_of.RK_LOGS
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d) / "repo"
        env: dict[str, str] = stand.bare_env(
            HOME=d, XDG_CACHE_HOME=str(Path(d) / "c"), RK_INDEX_DIR=str(Path(d) / "i"),
            RK_HARNESS="none",
        )

        def call(*argv: str) -> tuple[int, str, str]:
            r: subprocess.CompletedProcess[str] = subprocess.run(
                [sys.executable, "-I", str(RK_PY), *argv], cwd=repo, env=env,
                input="", capture_output=True, text=True, timeout=60, check=False,
            )
            return r.returncode, stand.unaged(r.stdout), r.stderr

        def last_who() -> str:
            return str(json.loads(ledger_lines.read(repo)[-1])["who"])

        ledger_lines.init(repo)
        assert call("add", "task", "t", "--note", "n", "--desc", "d")[0] == 0
        bad: list[str] = []
        for cmd, args in WHO_CALLS.items():
            for who in (["--who", "zed"], ["--who=zed"]):
                same: tuple[int, str, str] | None = (
                    call(cmd, *args) if cmd in WHO_SAME else None
                )
                assert same is None or same[0] == 0, (cmd, same)
                # first: after `rk run`'s -- it would be the command's own; a
                # subcommand (note, handoff) comes before it
                at: int = 1 if cmd in ("note", "handoff", "hook") else 0
                got: tuple[int, str, str] = call(cmd, *args[:at], *who, *args[at:])
                # rk guide's list says usage: itself
                if got != same if same else "usage:" in got[1] + got[2]:
                    bad.append(f"{cmd} {who[0]}")
        assert not bad, bad
        if sys.platform in ("darwin", "linux"):  # rk run: the command's own --who stays
            said: tuple[int, str, str] = call(
                "run", "--who", "zed", "--", sys.executable, "-c",
                "import sys; print(sys.argv[1:])", "--who", "x")
            assert said[1].strip() == "['--who', 'x']", said
        assert call("add", "task", "u", "--note", "n", "--desc", "d",
                    "--who", "zed")[0] == 0 and last_who() == "zed"
        assert call("note", "add", "hello", "--who", "zed")[0] == 0
        assert "zed" in call("note", "list")[1]
        # a name that is a subcommand's word is still a name; a --repo before the
        # subcommand does not hide a write, whose --who must not get lost
        assert call("note", "list", "--who", "add") == call("note", "list")
        assert call("inbox", "--who", "take") == call("inbox")
        assert call("note", "--repo", ".", "add", "hi", "--who", "yan")[0] == 0
        assert "yan" in call("note", "list")[1]
        for argv in (["note", "--repo", ".", "add", "t", "--who", "yan"],
                     ["inbox", "--repo=.", "take", "I-1", "--who", "yan"],
                     ["inbox", "--rep", ".", "take", "I-1", "--who", "yan"],
                     ["note", "--r", ".", "add", "t", "--who=yan"],
                     ["inbox", "--json", "dismiss", "I-1", "--who=yan"]):
            assert rk._drop_who(argv) == argv, argv
        # a folder named like a subcommand, on a read: an error, no wrong name
        got = call("note", "list", "--repo", "add", "--who", "zed")
        assert got[0] == 2 and "--who" in got[2], got
        before: list[str] = ledger_lines.read(repo)
        assert call("--who", "zed", "add", "task", "v", "--note", "n",
                    "--desc", "d")[0] == 2
        assert call("story", "--who")[0] == 2  # no name: still an error
        for argv in (["list"], ["find", "t"], ["guide"]):  # no folder: said once
            got = call(*argv, "--repo")
            assert got[0] == 2 and got[2].count("usage:") == 1, got
        assert ledger_lines.read(repo) == before


# ---- the user's bytes, and what a hook call loads -------------------------------

# not UTF-8 (Latin-1), \r\n line ends, one line that ends in \n alone
ODD: bytes = b"# caf\xe9\r\nbuild/\r\nmixed\nlast\r\n"


def crlf_only(block: bytes) -> bool:
    return bool(block) and block.count(b"\n") == block.count(b"\r\n")


def test_files_that_are_not_utf8_or_have_crlf_keep_their_bytes() -> None:
    """init, sync --write and add-kind change only the lines rk owns, which get the
    line ends of the file; what they print is text a terminal can show."""
    for pm in ("tracked", "local"):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = setup(Path(d))
            _g(repo, "init", "-q")
            files: list[Path] = [repo / "CLAUDE.md"] + (
                [_excl(repo)] if pm == "local"
                else [repo / ".gitignore", repo / ".gitattributes"]
            )
            for f in files:
                f.parent.mkdir(exist_ok=True)
                f.write_bytes(ODD)
            code, out = run(kit_setup.cmd_init, repo, ["paper"], "full", "user", pm)
            assert code == 0, out
            made: dict[Path, bytes] = {f: f.read_bytes() for f in files}
            for f, raw in made.items():
                assert raw.startswith(ODD) and crlf_only(raw[len(ODD):]), (f, raw)
            assert "up to date" in run(kit_sync.cmd_sync, repo, True, False)[1]
            for f, raw in made.items():  # a stray line in rk's block, the user's below
                lines: list[bytes] = raw[len(ODD):].splitlines(keepends=True)
                lines.insert(-1, b"stray\r\n")
                f.write_bytes(ODD + b"".join(lines) + ODD)
            code, out = run(kit_sync.cmd_sync, repo, True, False)
            assert code == 0 and out.encode("utf-8"), out
            for f, raw in made.items():
                assert f.read_bytes() == raw + ODD, (f, f.read_bytes())
            assert run(kit_setup.cmd_add_kind, repo, "software")[0] == 0
            for f, raw in made.items():
                assert f.read_bytes() == raw + ODD, f


def test_unreadable_file_stops_before_the_first_write() -> None:
    """A folder in place of a file rk has to change: one line that names it, and
    nothing was written, whichever command it is."""
    for name in (".gitignore", ".gitattributes", "CLAUDE.md"):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = setup(Path(d))
            (repo / name).mkdir()
            before: dict[str, bytes | None] = snapshot(repo)
            code, out = run(kit_setup.cmd_init, repo, ["paper"], "light", "user")
            assert code == 1 and snapshot(repo) == before, out
            assert out.count("\n") == 1 and name in out, out
            assert "nothing was written" in out, out
            (repo / name).rmdir()
            assert run(kit_setup.cmd_init, repo, ["paper"], "light", "user")[0] == 0
            (repo / name).unlink()
            (repo / name).mkdir()
            before = snapshot(repo)
            for call in (
                (kit_setup.cmd_add_kind, repo, "software"),
                (kit_setup.cmd_upgrade, repo),
                (kit_sync.cmd_sync, repo, True, False),
            ):
                code, out = run(*call)
                assert code == 1 and "nothing was written" in out, (call, out)
                assert snapshot(repo) == before, call
            (repo / name).rmdir()
            agents: Path = repo / "AGENTS.md"  # saved in another encoding
            latin: bytes = agents.read_bytes() + b"caf\xe9\n"
            agents.write_bytes(latin)
            assert run(kit_sync.cmd_sync, repo, True, True)[0] == 1
            assert agents.read_bytes() == latin
            agents.unlink()
            (repo / "AGENTS.md").mkdir()
            code, out = run(kit_sync.cmd_sync, repo, True, False)
            assert code == 1 and "AGENTS.md cannot be read" in out, out


def _run_until(fn: Callable[..., int], args: tuple[object, ...], stop: int) -> bool:
    """Runs a command whose file write number `stop` gets only half of its bytes to the
    disk; whether it came to its end."""
    real: Callable[[Path, bytes], int] = Path.write_bytes
    count: Iterator[int] = iter(range(stop + 1))

    def half(path: Path, data: bytes) -> int:
        if next(count) < stop:
            return real(path, data)
        real(path, data[: len(data) // 2])
        raise OSError(28, "No space left on device")

    Path.write_bytes = half  # type: ignore[method-assign, assignment]
    try:
        assert run(fn, *args)[0] == 0, (fn, stop)
    except OSError:
        return False
    finally:
        Path.write_bytes = real  # type: ignore[method-assign]
    return True


def test_a_command_broken_off_at_any_write_leaves_old_or_new() -> None:
    """Never half a file, and the same command run again finishes. All four bring every
    block of the kit up to date and keep what is the user's."""
    own: tuple[str, ...] = (".gitignore", ".gitattributes", "CLAUDE.md")
    names: tuple[str, ...] = (*own, "AGENTS.md", "pm/README.md", "pm/kinds/paper.md",
                              "pm/kinds/software.md")
    calls: dict[Callable[..., int], tuple[object, ...]] = {
        kit_setup.cmd_init: (["paper", "software"], "full", "user"),
        kit_setup.cmd_add_kind: ("software",),
        kit_setup.cmd_upgrade: (),
        kit_sync.cmd_sync: (True, False),
    }
    for fn, args in calls.items():
        new: dict[str, bytes | None] = {}
        for stop in (99, *range(99)):  # first unbroken: what a whole run leaves
            with tempfile.TemporaryDirectory() as d:
                repo: Path = setup(Path(d))
                if fn is not kit_setup.cmd_init:
                    assert run(kit_setup.cmd_init, repo, ["paper"], "light", "user"
                               )[0] == 0
                    _edit(repo, "Mode: light\n", "Mode: light\nmy rule\n")
                    (repo / "pm/README.md").unlink()
                (repo.parent / "mine.md").write_text("mine\n")
                (repo / "CLAUDE.md").unlink(missing_ok=True)
                (repo / "CLAUDE.md").symlink_to(repo.parent / "mine.md")
                for name in own[:2]:
                    (repo / name).write_text("mine\n")
                old: dict[str, bytes | None] = snapshot(repo)
                whole: bool = _run_until(fn, (repo, *args), stop)
                now: dict[str, bytes | None] = snapshot(repo)
                new = new or now
                for name in names:
                    here: tuple[object, ...] = (fn.__name__, stop, name)
                    assert now.get(name) in (old.get(name), new.get(name)), here
                assert not [n for n in now if ".rk-" in n], (fn.__name__, stop)
                assert whole or _run_until(fn, (repo, *args), 99), (fn.__name__, stop)
                now = snapshot(repo)
                assert all(now.get(n) == new.get(n) for n in names), (fn.__name__, stop)
                assert (repo / "CLAUDE.md").is_symlink()
                for name in own:
                    raw: bytes = now[name] or b""
                    assert raw.startswith(b"mine\n"), name
                    assert b"<<< research-kit" in raw, (fn.__name__, name)
                assert fn is kit_setup.cmd_init or "\nmy rule\n" in appendix(repo)
            if whole and stop != 99:
                break


def test_hook_call_loads_ledger_only_when_it_needs_it() -> None:
    """Every Bash and every Edit pays for what a hook loads: a part of the ledger comes
    in only for a rule that asks it (here: is the sandbox switched off), and never
    ledger/cli.py, which loads every part."""
    probe: str = (
        "import importlib.util, sys\n"
        "path = sys.argv[1]\n"
        "sys.argv = ['rk', 'hook', 'pre-tool']\n"
        "spec = importlib.util.spec_from_file_location('rk', path)\n"
        "rk = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(rk)\n"  # as the installed `rk` does
        "code = rk.main()\n"
        # a folder's empty __init__.py is no part
        "led = [n for n, m in sys.modules.items() if not hasattr(m, '__path__')\n"
        "       and n.startswith('research_kit.scripts.ledger.')]\n"
        "print(*[m.rsplit('.', 1)[1] for m in led] or ['none'], file=sys.stderr)\n"
        "sys.exit(code)\n"
    )
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d) / "repo"
        (repo / "pm").mkdir(parents=True)
        (repo / "pm" / "ledger.jsonl").write_text("", encoding="utf-8")
        _g(repo, "init", "-q")

        def call(command: str, **more: str) -> tuple[str, str]:
            data: dict[str, object] = {
                "tool_name": "Bash", "tool_input": {"command": command},
                "cwd": str(repo), "session_id": "s-1", **more,
            }
            r: subprocess.CompletedProcess[str] = subprocess.run(
                [sys.executable, "-I", "-c", probe, str(RK_PY)], cwd=repo,
                env=stand.bare_env(HOME=d, XDG_CACHE_HOME=str(Path(d) / "c"),
                                   RK_HARNESS="claude-code"),
                input=json.dumps(data), capture_output=True, text=True, timeout=60,
                check=False,
            )
            assert r.returncode == 0, r
            return r.stdout, r.stderr.strip()

        assert call("ls") == ("", "none")
        said, loaded = call("rm -rf build")
        assert '"deny"' in said or '"ask"' in said, said
        assert loaded == "none", loaded
        said, loaded = call("python3 plot.py", agent_id="a1")
        assert "Hand it to the lead" in said and loaded != "none", (said, loaded)
        assert "cli" not in loaded.split(), loaded


# an rk as uv installs one, so it is also the rk that its hook finds. Each launch adds a
# line to the file LOG; BREAK=<part>:<how> spoils one part of a session start: `stages`
# (which stage is open) or `block` (all that comes after the handoff files)
LOGGING_RK: str = """
import importlib.util, os, sys
spec = importlib.util.spec_from_file_location("rk_main", %r)
rk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rk)

def broken(*a, **k):
    if how == "exit":
        os._exit(3)  # like a killed program: nothing is written any more
    raise RuntimeError("spoilt")

with open(os.environ["LOG"], "a") as f:
    f.write(" ".join(sys.argv[1:3]) + "\\n")
part, _, how = os.environ.get("BREAK", "").partition(":")
if part == "stages" and sys.argv[1] != "hook":
    rk.ledger.cli.HANDLERS["token"] = broken
if part == "block" and sys.argv[1] != "hook":
    rk.hook.start_text.start_block = broken
sys.exit(rk.main())
"""


def _start(top: Path, spoilt: str = "") -> tuple[str, list[str]]:
    """(what `rk hook start` prints, the launches it took) in a repo below `top` with an
    open stage that has a handoff file; the plugin has another version than rk."""
    row: str = (
        '{"ts": "2026-01-05T09:0%d:00+00:00", "who": "lead", "ev": "add", "id": "%s", '
        '"f": {"type": "%s", "title": "%s", "status": "open", "owner": "lead", '
        '"stage": "", "note": "n", "desc": "d", "links": [], "refs": []}}'
    )
    notes: Path = top / "repo" / "pm" / "handoffs" / "compact"
    notes.mkdir(parents=True)
    rows: list[str] = [
        row % (0, "S-1", "stage", "01-paper-x"), row % (1, "T-1", "task", "first job")
    ]
    ledger_lines.write(top / "repo", ledger_lines.in_weeks(rows), PROJECT)
    (notes / "handoff-2026-01-02-01.md").write_text("# h\n", encoding="utf-8")
    plugin: Path = top / "plugin" / ".claude-plugin"
    plugin.mkdir(parents=True)
    (plugin / "plugin.json").write_text('{"version": "0.0.1"}', encoding="utf-8")
    exe: Path = stand.console_script(top / "rk", LOGGING_RK % str(RK_PY))
    r: subprocess.CompletedProcess[str] = subprocess.run(
        [str(exe), "hook", "start"], cwd=top / "repo", input='{"session_id": "s-1"}',
        env=stand.bare_env(
            HOME=str(top), XDG_CACHE_HOME=str(top / "c"), RK_BIN=str(exe),
            RK_HARNESS="claude-code", CLAUDE_PLUGIN_ROOT=str(top / "plugin"),
            LOG=str(top / "log"), BREAK=spoilt,
        ),
        capture_output=True, text=True, timeout=120, check=False,
    )
    assert r.returncode == 0, r
    return r.stdout, (top / "log").read_text(encoding="utf-8").splitlines()


def test_a_session_start_launches_rk_once() -> None:  # T-716
    """The hook asks one rk for the handoff files and the start block, and knows its own
    version, which it still holds against the plugin's."""
    with tempfile.TemporaryDirectory() as d:
        said, launches = _start(Path(d))
        version: str = (stand.PKG / "VERSION").read_text(encoding="utf-8").strip()
        parts: list[int] = [said.find(x) for x in (
            f"the plugin is 0.0.1 but rk is {version}", "\nhandoff S-1 01: ",
            "\nverbs (claude-code)", "first job",
        )]
        assert -1 not in parts and parts == sorted(parts), said
        assert launches == ["hook start", "session-start --mode"], launches


def test_a_spoilt_part_leaves_the_rest_of_a_session_start() -> None:  # T-716
    """Each part once had a launch of its own. In one launch the handoff lines still
    come when the block after them fails or its program dies, and the other way round."""
    for spoilt, handoffs, block in (
        ("stages:raise", False, True), ("block:raise", True, False),
        ("block:exit", True, False),
    ):
        with tempfile.TemporaryDirectory() as d:
            said: str = _start(Path(d), spoilt)[0]
            assert ("\nhandoff S-1 01: " in said) == handoffs, (spoilt, said)
            assert ("first job" in said) == block, (spoilt, said)


def _after_compact(top: Path, folder: str = "repo", **given: str) -> str:
    """What `rk hook post-compact` tells session s-1, or with `given` in its input a
    helper of it, in `folder` below `top`. The repo there holds a task, a decision of
    the lead, a correction of the user, a handoff file, a fresh state file, two briefs
    of exp7 and one of exp73."""
    pm: Path = top / "repo" / "pm"
    team: Path = pm / "stages" / "01-paper-x" / "notes" / "team"
    team.mkdir(parents=True)
    rows: list[tuple[str, dict[str, object]]] = [
        ("T-1", {"type": "task", "title": "first job", "status": "open"}),
        ("D-1", {"type": "decision", "title": "a ruling of the lead"}),
        ("D-2", {"type": "decision", "title": "one plain command", "owner": "user",
                 "pin": True, "corrections_list": True, "because": "too many"}),
    ]
    base: dict[str, object] = {
        "status": "done", "owner": "lead", "stage": "", "note": "n", "desc": "d",
        "links": [], "refs": [],
    }
    lines: list[str] = [
        json.dumps({"ts": "2026-01-05T09:00:00+00:00", "who": "lead", "ev": "add",
                    "id": i, "f": {**base, **f}}) for i, f in rows
    ]
    ledger_lines.write(top / "repo", ledger_lines.in_weeks(lines), PROJECT)
    notes: Path = pm / "handoffs" / "compact"
    notes.mkdir(parents=True)
    (notes / "handoff-2026-01-02-s-1.md").write_text("# h\n", encoding="utf-8")
    (notes / "auto-20260105T090000Z-s-1.md").write_text("# a\n", encoding="utf-8")
    for age, name in enumerate(("exp7-brief-T-2-r2", "exp73-brief-T-3-r1",
                                "exp7-brief-T-1-r1")):
        path: Path = team / f"{name}.md"
        path.write_text("DELIVERABLE: x\n", encoding="utf-8")
        os.utime(path, (2e9 - age, 2e9 - age))
    r: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-I", str(RK_PY), "hook", "post-compact"], cwd=top / folder,
        input=json.dumps({"session_id": "s-1", "source": "compact", **given}),
        env=stand.bare_env(
            HOME=str(top), XDG_CACHE_HOME=str(top / "c"), RK_HARNESS="claude-code",
            RK_BIN=str(stand.console_script(top / "rk", LOGGING_RK % str(RK_PY))),
            LOG=str(top / "log"), BREAK="",
        ),
        capture_output=True, text=True, encoding="utf-8",
    )
    assert r.returncode == 0, r.stderr
    return r.stdout


LEADS: tuple[str, ...] = (  # what only the main session is told after a compact
    "handoff-2026-01-02-s-1.md", "auto-20260105T090000Z-s-1.md", "T-1", "D-1",
    "surviving-compaction skill", "[rk focus]",
)


def test_a_helper_gets_its_own_brief_after_a_compact() -> None:  # DB-367
    """Its newest brief, the way to rk and the user's corrections, and nothing of the
    lead's; a helper without a name is sent to its brief without a path."""
    for agent, brief in (("aexp7-0f1e2d", "exp7-brief-T-2-r2.md"), ("a0f1e2d", "")):
        with tempfile.TemporaryDirectory() as d:
            said: str = _after_compact(Path(d), agent_id=agent)
            assert "read your brief again" in said and "Ledger tool" in said, said
            assert "one plain command" in said and "too many" in said, said
            assert [x for x in LEADS if x in said] == [], said
            assert re.findall(r"exp\d+-brief-\S+\.md", said) == ([brief] * bool(brief))


def test_the_main_session_keeps_its_block_after_a_compact() -> None:
    """A lead started with --agent has an agent_type too: that is no sign of a helper."""
    for given in ({}, {"agent_type": "general-purpose"}):
        with tempfile.TemporaryDirectory() as d:
            said: str = _after_compact(Path(d), **given)
            assert [x for x in LEADS if x not in said] == [], said
            assert "one plain command" in said and "-brief-" not in said, said


# hooks with guards that raise what nobody expects; argv: hook/main.py, the hook's words
CRASHING_HOOK: str = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("hook_t", sys.argv[1])
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)
def boom(call, *a, **k):
    if "--answered" in sys.argv:
        call.deny("the guard's own answer")
    raise KeyError("a secret path")
h.hook.guard.calls.guard_delete = h.hook.guard.calls.ledger_guard = h.hook.guard.calls.guard_patch = boom
h.hook.session.prompt = boom
h.hook.guard.calls.opencode_patch_guard = h.hook.guard.calls.opencode_codemode_guard = boom
h.hook.vibe.write_guard = boom
h.hook.base.Call.hook_input = boom
sys.exit(h.main([a for a in sys.argv[2:] if a != "--answered"]))
"""


def _hook_run(
    argv: list[str], data: object, cwd: str, harness: str = "claude-code"
) -> tuple[int, str, str]:
    """(exit code, stdout, stderr) of a hook started as `argv` with `data` as input (a
    text as it stands), in a home of its own under `cwd`."""
    env: dict[str, str] = {
        **{k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "RK_"))},
        "RK_HARNESS": harness, "HOME": cwd,
        "XDG_CACHE_HOME": os.path.join(cwd, "cache"),
        "RK_INDEX_DIR": os.path.join(cwd, "index"),
    }
    raw: str = data if isinstance(data, str) else json.dumps(data)
    r: subprocess.CompletedProcess[bytes] = subprocess.run(
        [sys.executable, "-I", *argv], input=raw.encode("utf-8"), env=env, cwd=cwd,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
    )
    return r.returncode, r.stdout.decode("utf-8"), r.stderr.decode("utf-8")


def test_hook_crash_says_whether_the_call_may_run() -> None:
    """After an exception nobody expects the hook ends with 70 (the call may run
    unchecked) or 71 (it stays refused), and its last line names the exception and its
    place, not the text of it."""
    with tempfile.TemporaryDirectory() as d:
        top: str = os.path.realpath(d)
        sim: Path = Path(top) / "crash.py"
        sim.write_text(CRASHING_HOOK, encoding="utf-8")
        start: list[str] = [str(sim), str(RK_PY.parent / "hook" / "main.py")]

        def crash(
            tool: str, given: dict[str, object], harness: str = "claude-code",
            *more: str, **keys: object,
        ) -> int:
            words: list[str] = ["pre-tool"] + (["vibe"] if harness == "vibe" else [])
            rc, out, _ = _hook_run([*start, *words, *more], {
                "session_id": "s1", "cwd": top, "tool_name": tool, "tool_input": given,
                **keys,
            }, top, harness)
            last: str = out.splitlines()[-1]
            assert re.fullmatch(r"KeyError in \w+, hook/main\.py line \d+", last), out
            return rc

        def bash(command: str, **keys: object) -> int:
            return crash("Bash", {"command": command}, **keys)

        for line in ("npm test", "echo form > a.txt", "git commit -m 'a farm'"):
            assert bash(line) == 70, line
            assert bash(line, agent_id="a1") == 71, line  # a teammate's
        for line in (
            "rm -rf build", "cd a\nrm b", "r''m f", "r\\m f", "find . -delete",
            "git clean -fd", "git reset --hard", "git checkout -- .", "git stash drop",
            "git branch -D old", "git worktree remove ../w", "rk teardown --run",
            "rk migrate", "Remove-Item x", "cmd /c del x", "pwsh -enc abcd",
            "echo x >> pm/ledger.jsonl", "cp a pm/STATUS.md",
            "echo x > PM/LEDGER~1.JSO", "python3 -c 'os.unlink(1)'",
            "node -e \"fs.rmSync('x')\"", "bun -e \"fs.rmSync('x')\"",
        ):
            assert bash(line) == 71, line
        assert crash("Bash", {"command": ["bash", "-lc", "rm f"]}) == 71
        # an edit is judged by its file, not by its text
        assert crash("Edit", {"file_path": "a.md", "new_string": "rm the ledger"}) == 70
        assert crash("Edit", {"file_path": "pm/ledger.jsonl"}) == 71
        assert crash("Edit", {"file_path": "a.md"}, agent_id="a1") == 71
        # a brief's text is no command
        assert crash("Agent", {"prompt": "DELIVERABLE: remove x from the ledger"}) == 70
        # a patch by its headers, Code Mode's own tools by what they do
        patch: str = "*** Begin Patch\n*** {}\n+rm f\n*** End Patch"
        for head, want in (("Add File: a.txt", 70), ("Delete File: a.txt", 71),
                           ("Update File: pm/ledger.jsonl", 71)):
            text: str = patch.format(head)
            assert crash("apply_patch", {"command": text}, "codex") == want, head
            assert crash("patch", {"patchText": text}, "opencode") == want, head
        for tool in ("opencode_worktree_remove", "automation_create"):
            assert crash(tool, {"a": "b"}, "opencode", codemode=True) == 71, tool
        for tool, given, want in (
            ("file_system.bash", {"command": "npm test"}, 70),
            ("file_system.bash", {"command": "rm f"}, 71),
            ("process.write", {"text": "ls"}, 70),
            ("process.write", {"bytesBase64": "cm0geAo="}, 71),
        ):
            assert crash(tool, given, "vibe") == want, (tool, given)
        child: str = "child-0123"
        assert crash("file_system.bash", {"command": "npm test"}, "vibe",
                     session_id=child) == 71
        # the guard had refused the call before the crash
        # what the guard had answered holds, also where Vibe's form was still to come
        assert crash("Bash", {"command": "npm test"}, "claude-code", "--answered") == 71
        assert crash(
            "file_system.bash", {"command": "npm test"}, "vibe", "--answered"
        ) == 71
        # another event refuses nothing
        rc, out, err = _hook_run([*start, "prompt"], {"prompt": "rm"}, top)
        assert rc == 70 and out.startswith("KeyError in _dispatch"), (rc, out)
        assert "a secret path" not in out and "Traceback" in err, (out, err)
        # a fault in another file of the hooks: the note names that file
        rc, out, _ = _hook_run([*start, "start"], {"session_id": "s1"}, top)
        assert rc == 70 and re.match(
            r"KeyError in session_of, hook/start\.py line \d+", out
        ), (rc, out)


def test_guard_sees_a_copy_that_lands_on_the_ledger() -> None:
    """A copy names the folder it writes to, not the file: the source's name gives it.
    Other files go into pm/ as before, and the ledger may be copied out."""
    h: ModuleType = _hook_module()
    with tempfile.TemporaryDirectory() as d:
        repo: str = os.path.realpath(d)
        (Path(repo) / "pm").mkdir()
        writes: list[str] = [
            "cp /tmp/ledger.jsonl pm/", "cp /tmp/ledger.jsonl pm",
            "mv /tmp/ledger.jsonl pm/", "cp -p a.md /tmp/STATUS.md pm/",
            "install -m 644 /tmp/ledger.jsonl pm/",
            "rsync -a /tmp/ledger.jsonl pm/", "rsync host:ledger.jsonl pm/",
            "cp -t pm /tmp/ledger.jsonl", "cp -vt pm /tmp/ledger.jsonl",
            "cp --target-directory=pm /tmp/ledger.jsonl", "mv -tpm /tmp/ledger.jsonl",
            "cd pm && cp /tmp/ledger.jsonl .", "gcp /tmp/ledger.jsonl pm/",
            "gcp a pm/ledger.jsonl", "sudo cp /tmp/ledger.jsonl pm/",
            "cp /tmp/LEDGER.md pm/stages/01-a/",
            "> pm/ledger.jsonl", "ls; > pm/ledger.jsonl",  # no command: it empties
            "sort -u -o pm/ledger.jsonl pm/ledger.jsonl",
            "sort -u pm/ledger.jsonl -o pm/ledger.jsonl",
            "sort --output=pm/ledger.jsonl a", "curl -o pm/ledger.jsonl http://x",
            "curl -sSLo pm/ledger.jsonl http://x",
            "curl --output pm/ledger.jsonl http://x",
            "patch pm/ledger.jsonl fix.diff", "patch -o pm/ledger.jsonl a fix.diff",
            "sponge pm/ledger.jsonl < a", "awk -i inplace 1 pm/ledger.jsonl",
            "gawk --include=inplace 1 pm/ledger.jsonl",
            "cp /tmp/x pm/ledger/2026/12-W52-ledger.jsonl", "cp -R x pm/ledger",
            "cp /tmp/x pm/ledger/", "cp -t pm/ledger /tmp/x.jsonl",
        ]
        missed: list[str] = [
            c for c in writes if judged(h, c, cwd=repo)[0] != "ledger"
        ]
        assert not missed, missed
        passes: list[str] = [
            "cp /tmp/config.json pm/", "cp a.md b.md pm/", "mv notes.md pm/",
            "cp -t pm a.md", "cd pm && cp /tmp/a.md .", "rsync -a docs/ pm/",
            "cp pm/ledger.jsonl /tmp/copy/", "cp pm/ledger.jsonl .",
            "cp -R pm /tmp/copy/", "cp /tmp/ledger.jsonl .",
            "rsync -t pm/ledger.jsonl host:backup/", "sort pm/ledger.jsonl -o a",
            "sort pm/ledger.jsonl", "curl -o pm/a.json http://x",
            "awk '{print $1}' pm/ledger.jsonl", "awk -i lib 1 pm/ledger.jsonl",
            "cp -R pm/ledger /tmp/copy/", "cp a.md pm/ledger-notes/",
        ]
        wrong: list[tuple[str, tuple[str, str]]] = [
            (c, judged(h, c, cwd=repo)) for c in passes
            if judged(h, c, cwd=repo)[0]
        ]
        assert not wrong, wrong


def test_guard_follows_a_cd_in_git_bash_on_windows() -> None:  # T-652
    """A Bash line on Windows is judged in the folder its plain cd leads to, as on
    macOS and Linux. The PowerShell tool follows none, as before."""
    h: ModuleType = _hook_module()
    with tempfile.TemporaryDirectory() as d, _git_exe(d):
        repo: Path = Path(os.path.realpath(d)) / "repo"
        for folder in ("docs", "pm", "sub"):
            (repo / folder).mkdir(parents=True)
        for name in ("a.txt", "b.txt", "docs/c.txt", "docs/d.txt", "pm/ledger.jsonl"):
            (repo / name).write_text("old\n", encoding="utf-8")
        _g(repo, "init", "-q")
        _g(repo, "add", ".")
        _g(repo, "commit", "-qm", "x")
        for name in ("a.txt", "docs/d.txt", "pm/ledger.jsonl"):
            (repo / name).write_text("new\n", encoding="utf-8")
        at: str = str(repo)
        top: str = repo.as_posix()
        rows: list[tuple[str, str]] = [
            ("ask", f"cd {top} && git checkout a.txt"),
            ("ask", f"cd {top}; git checkout a.txt"),
            ("ask", "cd docs && git checkout d.txt"),
            ("ask", "cd docs; git checkout d.txt"),
            ("ask", "cd docs\ngit checkout d.txt"),
            ("ask", "ls && cd docs && git checkout d.txt"),
            ("ask", "cd ./docs/ && git checkout d.txt"),
            ("ask", 'cd "docs" 2>/dev/null && git checkout d.txt'),
            ("ask", "cd docs && cd .. && git checkout a.txt"),
            ("ask", "cd docs || exit 1; git checkout d.txt"),
            ("ask", "cd docs && ls | wc -l && git checkout d.txt"),
            ("ask", "cd docs && git checkout d.txt || true"),
            ("", f"cd {top} && git checkout -- b.txt"),
            ("", "cd docs && git checkout -- c.txt"),
            ("", "cd docs && echo x > STATUS.md"),
            ("", "cd pm && cd .. && echo x >> ledger.jsonl"),
            ("", "cd /tmp && echo x > STATUS.md"),
            ("", "cd ~/notes && echo x >> STATUS.md"),
            ("", "mkdir -p out && cd out && echo x > STATUS.md"),
            ("commit", "cd sub && git commit -m x ../pm/ledger.jsonl"),
            ("hint", "cd sub && git commit -am x"),
            # a cd that may not have run, or cannot be read, is not followed
            ("ask", "(cd docs) && git checkout -- b.txt"),
            ("ask", "cd nowhere; git checkout -- b.txt"),
            ("ask", 'cd "$D" && git checkout -- b.txt'),
            ("ledger", "cd pm && echo x >> ledger.jsonl"),
            ("ledger", "cd nowhere; echo x > STATUS.md"),
        ]
        wrong: list[tuple[bool, str, str]] = []
        for windows in (False, True):
            h.hook.constants.WINDOWS = windows
            got: list[tuple[str, str]] = [
                (judged(h, c, cwd=at)[0], c) for _, c in rows
            ]
            wrong += [(windows, *g) for g, row in zip(got, rows) if g != row]
        assert not wrong, wrong
        for want, line in (
            ("", "cd docs; git checkout d.txt"),
            ("ask", "cd docs; git checkout -- c.txt"),
            ("ledger", "cd docs; echo x > STATUS.md"),
        ):
            assert judged(h, line, True, cwd=at)[0] == want, line


def _py(code: str, head: str = "python3 - <<'EOF'") -> str:
    """A line that hands `code` to a command as its heredoc."""
    return f"{head}\n{code}\nEOF"


NOTE: str = "cat > notes.md <<'EOF'\nrm the old one\nEOF\n"
MAKE: str = "cat > notes.md <<'EOF'\nall:\n\trm f\nEOF\n"
DASH: str = "cat x &>/dev/null rm y"  # bash: rm and y are cat's; dash: a delete
SUM: str = "((cat<<1))\n\"\n1\nrm f #\""  # bash: a sum and a text; dash: a delete
# T-755: a Python file that starts a delete, and a test that only names one
STARTS: str = _py(
    "import subprocess\nsubprocess.run(['rm', '-rf', 'd'])", "cat > x.py <<'EOF'"
) + "\n"
NAMES: str = _py(
    "import subprocess\n\ndef test_rm():\n    assert run('rm -rf d') == 'deny'",
    "cat > x.py <<'EOF'",
) + "\n"
# T-650: per point of the blind review, what the guard passes and the lines beside it
# that delete, or that it cannot prove harmless
SMALL_FAULTS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "a delete behind another command word": (
        (
            "fd -e tmp", "fd -etx rm src", "fd rm", "fd -e py -x grep -x rm",
            "trap - EXIT", "trap 'echo done' EXIT", "trap", "gls", "su pat",
            "gfind . -name rm", "gsed -n 1p rm", "su -c 'ls'", "fish -c 'ls'",
            "poetry run pytest", "poetry remove rm", "conda run -n x python app.py",
            "conda remove -n x rm", "mise exec -- node app.js", "mise use rm",
            "git submodule foreach 'git status'", "git submodule update --init",
            "git rebase -x 'make test' main", "git rebase -X ours main", "noglob ls",
            "tar -cf a.tar d", "tar --record-size=1 -cf a.tar rm",
        ),
        (
            "fd -e tmp -x rm", "fd -e tmp -X rm -rf", "fdfind -Hx rm",
            "fd -e tmp --exec-batch rm", "fd tmp --exec=rm",
            r"fd -x echo {} \; -x rm {}", "trap 'rm -rf build' EXIT",
            "trap -- 'rm f' INT TERM", "grm f", "gfind . -name '*.tmp' -delete",
            "gtimeout 5 rm -rf build", "ls | gxargs rm", "genv -u X rm f",
            "su -c 'rm f'", "su - pat -lc 'rm f'", "su --command='rm f' root",
            "fish -c 'rm f'", "echo rm f | fish", "poetry run rm f",
            "poetry -C d run rm f", "conda run -n x rm f",
            "conda run --no-capture-output rm f", "mise exec -- rm f",
            "mise x node@20 -- rm f", "mise exec node@20 -c 'rm f'",
            "git submodule foreach 'rm f'", "git submodule foreach git clean -fd",
            "git submodule --quiet foreach --recursive 'git clean -fd'",
            "git rebase -ix 'rm f' main", "git rebase --exec='rm f' main",
            "noglob rm f", "nocorrect rm f", "tar --remove-files -cf a.tar d",
            "gtar -cf a.tar --remove-f d", "sudo --weird v fd -x rm",
            "python3 -c \"from pathlib import Path; Path('d').rmdir()\"",
            # a pod, a folder or a container named fish is not the shell of the line
            "kubectl exec fish -c main -- sh -c 'rm f'",
            "apptainer exec -B /data/fish -c x.sif bash -c 'rm f'",
            "docker exec fish find . -name x -exec sh -c 'rm f' ';'",
        ),
    ),
    "Python on stdin": (
        (),
        (
            _py("from os import unlink\nunlink('f')"),
            _py("from os import remove as rm\nrm('f')"),
            _py("from sh import rm\nrm('f')"),
            _py("import os\nrm = 'rm f'\nos.system(rm)"),
            _py("import os\nrm = getattr(os, 'remove')\nx = rm\nx('f')"),
            _py("import pathlib\nrm = pathlib.os\nrm.remove('f')"),
            _py("rm = 'f'\nprint('rm', rm)", "python3 - <<'EOF' | sh"),
            _py("rm = 'f'\nprint('rm', rm)", "python3 - <<'EOF' > x.sh") + "\nsh x.sh",
            _py("rm = 1\nopen('x.sh', 'w').write('''\nrm f\n''')") + "\nsh x.sh",
            _py("rm = eval(input())"), _py("from numpy import *\nrm = 1"),
            _py("rm = f", "sh <<'EOF'"), _py("rm = f", "python3 x.py <<'EOF'"),
            _py("rm = 1", "python3 -i <<'EOF'"), _py("rm = f", "python3 - 3<<'EOF'"),
        ),
    ),
    # T-755: a program that Python starts, and a delete function under its bare name
    "what Python code starts": (
        (
            _py("agent.run('rm the old plot and draw a new one')"),
            _py("import subprocess\nsubprocess.run(args=['git', 'status'])"),
            _py("import os\nos.system(f'git status {d}')\nos.system('ls ' + d)"),
            _py("tool.run(args=['rm', 'd'])"), _py("from tools import remove\nremove('d')"),
            "python3 -c \"print('rm -rf d')\"", "python3 -c \"rm = 1; print(rm)\"",
            "python3 -c \"import subprocess; subprocess.run(['git', 'status'])\"",
            "python3 -c \"import subprocess; subprocess.run(['grep', '-rn', 'rm d'])\"",
            "python3 -c \"agent.run('rm the old plot')\"",
            "python3 -c \"x = [1]; x.remove(1)\"",
            "python3 -c \"import os; os.environ.pop('A', None)\"",
            "python3 -c \"from tools import remove; remove('d')\"",
            "python3 -c \"from os import path; remove = print; remove('d')\"",
            "python3 -c \"from os import remove\"",
            "echo python3 -c \"os.system('rm d')\"",
            _py("print(1)", "python3 - \"os.system('rm d')\" <<'EOF'"),
            "python3 -c \"from os import remove; remove = f()\"",
            # a file that is only written, and read by what runs none
            STARTS + "ruff check x.py", STARTS + "chmod +x x.py", STARTS + "rk doctor",
            STARTS + "python3 -m py_compile x.py", STARTS + "python3 -m mypy x.py",
            STARTS + "uv run python -m ruff check x.py", NAMES + "uv run pytest -q x.py",
        ),
        (
            "python3 -c \"import os; os.system('rm -rf d')\"",
            "python3 -Ic \"import subprocess; subprocess.run(['rm', '-rf', 'd'])\"",
            "python3 -c \"import subprocess as s; s.run('rm d', shell=True)\"",
            "uv run python -c \"import os; os.popen('git clean -fd')\"",
            "ls | xargs python3.12 -W ignore -c \"import os; os.system('rm d')\"",
            "docker exec c python3 -c \"import os; os.system('rm d')\"",
            "python3 -c \"import subprocess; subprocess.run(args=['rm', 'd'])\"",
            "python3 -c \"import os, sys; os.system(f'rm -rf {sys.argv[1]}')\" d",
            "python3 -c \"import os; d = 'x'; os.system('rm -rf ' + d + '/y')\"",
            "python3 -c \"import subprocess; subprocess.run(['rm', '-rf'] + dirs)\"",
            "python3 -c \"import subprocess; subprocess.run(['sh', '-c', f'rm {d}'])\"",
            "python3 -c \"from os import remove; remove('d')\"",
            "python3 -c \"from os import path, unlink as u; u('d')\"",
            "python3 -c \"from os import *; removedirs('d')\"",
            "python3 -c \"from os import rmdir; list(map(rmdir, ['d']))\"",
            _py("import subprocess\nsubprocess.run(args=['rm', 'd'])"),
            _py("import subprocess\nsubprocess.run(args='rm d', shell=True)"),
            _py("import os\nd = 'x'\nos.system(f'rm -rf {d}')"),
            _py("import os\nd = 'x'\nos.system(f'cd {d} && rm -rf y')"),
            _py("import os\nd = 'x'\nos.system('rm -rf ' + d)"),
            _py("from os import remove\nremove('d')"),
            _py("from os import removedirs as r\nr('d')"),
            # the code of a Python that is not the command word of its heredoc
            _py("import os\nos.system('rm d')", "uv run python - <<'EOF'"),
            _py("import os\nos.system('rm d')", "cat <<'EOF' | python3 -"),
            STARTS + "python3 x.py", STARTS + "uv run python x.py",
            STARTS + "python3 -m py_compile x.py && python3 x.py",
            STARTS + "sh x.sh python3 -m py_compile x.py", STARTS + "python3 -m",
            STARTS + "find . -exec python3 -m py_compile {} \\; -exec python3 {} \\;",
        ),
    ),
    "what node and perl code starts": (
        (
            "node -e \"/x/.exec('rm -rf d')\"", "node -e \"db.exec('rm d')\"",
            "node -e \"console.log('rm -rf d')\"",
            "node -e \"require('child_process').execSync('git status')\"",
            "node -e \"require('child_process').spawnSync('echo', ['a; rm d'])\"",
            "node app.js --ask \"why does child_process execSync('rm d') fail\"",
            "perl -e 'system(\"git status\")'", "perl -e 'print \"rm -rf d\"'",
            "perl -pi -e 's/Run `rm d`/Run `ls`/' a.md",
            "perl -pi -e 's/a/system(\"rm d\")/' a.pl",
            "perl -pi -e 's{`rm d`}{`ls`}' a.md", "perl -pe 's/(`rm d`)/x/' a.md",
            # \" in the text: the quotes that the shell reads
            "node -e 'require(\"child_process\").execSync(\"git commit -m \\\"a; rm b\\\"\")'",
            "node -e 'require(\"child_process\").execSync(\"grep -E \\\"mv|rm|cp\\\" a\")'",
            "perl -e 'system(\"git commit -m \\\"a; rm b\\\"\")'",
            "perl -e \"system('grep a\\|rm f')\"",  # '...' of Perl: the shell gets \|
        ),
        (
            "node -e \"require('child_process').execSync('rm -rf d')\"",
            "node -p \"require('node:child_process').spawnSync('rm', ['-rf', 'd'])\"",
            "node -e \"require('child_process').spawnSync('git', ['clean', '-fd'])\"",
            "node --eval=\"const c = require('child_process'); c.exec('rm d')\"",
            "bun -e \"require('child_process').execFileSync('rm', ['d'])\"",
            "yarn node -e \"require('child_process').spawn('rm', ['d'])\"",
            "perl -e 'system(\"rm -rf d\")'", "perl -e 'system \"rm\", \"-rf\", \"d\"'",
            "ls | perl -ne 'chomp; system(\"rm $_\")'", "perl -we '`rm -rf d`'",
            "perl -e 'my $x = `rm d`; print $x'", "perl -e 'exec \"rm d\"'",
            "perl -E 'if (system(\"rm d\") == 0) { print 1 }'",
            "node -e 'require(\"child_process\").execSync(\"cd a\\nrm d\")'",
            "node -e 'require(\"child_process\").execSync(\"bash -c \\\"rm d\\\"\")'",
            "perl -e 'chdir \"a\" and system(\"rm d\")'", "perl -e 'print `rm d`'",
            "perl -e 'chdir(\"a\") && system(\"rm d\")'",
            "perl -e 'for (@ARGV) { system(\"rm $_\") }' a",
            "perl -e \"system('find . \\( -name a -o -name b \\) -delete')\"",
        ),
    ),
    # T-755: { } or ( ) before or behind the |
    "a group and a pipe": (
        (
            "{ echo ls; echo pwd; } | sh", "(cd a && ls) | sh", "(echo 'rm d') | cat",
            "{ echo 'rm d'; } | tee f | wc -l", "echo 'rm d' | (cd a; cat)",
            "(echo 'rm d'); ls | sh", "{ echo 'rm d'; }; ls | (cd a && sh)",
            "(echo 'rm d'; sh x.sh) | cat", "f() { echo 'rm d'; }; ls | sh",
            "cat <<'E' | (cd a && sh)\nls\nE", "{ cat <<'E'\ngit status\nE\n} | sh",
            "{ echo '{'; cat x; echo '}'; } | python3 -m json.tool", "() | ()", "{ | }",
            "ls | sh x.sh | { cat; echo 'rm d'; }",
        ),
        (
            "{ echo 'rm -rf d'; } | sh", "(echo 'rm -rf d') | sh",
            "(cd a && echo 'rm d') 2>&1 | bash -s", "( (echo 'rm d') ) | sh",
            "{ { echo 'rm d'; } | cat; } | sh", "{ ls; echo 'rm d'; } | (cat | (cd a; sh))",
            "{ function f { ls; }; echo 'rm d'; } | sh", "! { echo 'rm d'; } | sh",
            "if a; then { echo 'rm d'; } | sh; fi", "echo \"$( (echo 'rm d') | sh)\"",
            "bash -c \"(echo 'rm d') | sh\"", "echo 'rm d' | { cd a; sh; }",
            "{ echo '{'; echo 'rm d'; } | sh",
            "{ case $x in a) ls;; esac; echo 'rm d'; } | sh",
            "cat <<'E' | (cd a && sh)\nrm -rf d\nE", "{ cat <<'E'\nrm -rf d\nE\n} | sh",
            "(cat <<'E'\nrm d\nE\n) | (cd a; bash)",
            "cat <<'E' | (cd a; python3 -)\nimport shutil\nshutil.rmtree('d')\nE",
            "{ cat <<'E'\nimport os\nos.system('rm d')\nE\n} | python3 -",
            # as in a plain pipe: each word may be all that a command prints
            "grep rm x | python3 x.py", "(cd a && grep rm x) | python3 x.py",
        ),
    ),
    "words left of a pipe": (
        (),
        (
            "grep rm x.sh | sh", "grep -h rm x.sh | bash -s", "echo rm f | sh",
            "git log --grep rm --format=%b | sh", "grep rm x.sh | python3 -",
            "grep rm x.sh | python3 -c 'exec(input())'",
            "grep rm x.sh | python3 -c 'breakpoint()'",
            "grep rm x.sh | python3 -c 'import sys; sys.breakpointhook()'",
            "grep rm x.sh | python3 -i -c 'x = 1'", "grep rm x.sh | python3 run.py",
            "grep rm x.sh | python3 -c \"$X\"", "grep rm x.sh | sh -c 'cat | sh'",
            "grep rm x.sh | sh -c '. /dev/stdin'", "grep rm x.sh | sh -c 'cat' | sh",
            "grep rm x.sh | python3 -c 'print(input())' > y.sh; sh y.sh",
            "grep rm x.sh | tee csv.py | python3 -c 'import csv'",
            "grep rm x.sh | tee json.py | python3 -m json.tool",
            "grep rm x.sh | python3 -c 'import sys; open(\"csv.py\", \"w\").write("
            "sys.stdin.read())'; python3 -c 'import csv'",
            "grep rm x | python3 -c 'import sys, numpy; "
            "numpy.lib.format.read_array(sys.stdin.buffer, True)'",
            "grep rm x.sh | PYTHONINSPECT=1 python3 -c 'x = 1'",
        ),
    ),
    "<< in (( )) and quotes in ${ }": (  # dash reads (( as two parentheses
        (),
        (
            SUM, f"eval '{SUM}'", f"sh -c '{SUM}'",
            f"bash a.sh; ssh host <<'E'\n{SUM}\nE", "((cat <<1) )\nx\n1\nrm f",
            "a=${b%$'\\'}; rm f; echo '}'",
            "echo ${b:-$'\\''}; rm f; echo ''", "${x:-'a'}; rm f; echo '}'",
            "echo \"${b:-it's}\"; rm f; echo \"it's\"",
            "cat <<E\n${b:-it's}\nE\nrm f; echo it\\'s",
        ),
    ),
    "a note beside a tool's run": (
        (),
        (
            MAKE + "(make -f -) < notes.md", MAKE + "cat notes.md | (true; make -f -)",
            MAKE + "(npm test) < notes.md",
            NOTE + "sh notes.md", NOTE + "make -f notes.md", NOTE + "npm exec sh",
            NOTE + "npm run x -- *.md", NOTE + "npm run x -- $F", NOTE + "X=1 make",
            NOTE + "npm exec sh < notes.md", NOTE + "npm run lint | sh",
            NOTE + "make; sh notes.md", NOTE + "make && rm notes.md",
            NOTE + "cargo test", NOTE + "pytest",  # doc tests
            NOTE.replace("notes.md", "x.sh") + "npm run lint",
            NOTE.replace("notes.md", "Makefile") + "make",
            NOTE.replace("notes.md", "package.json") + "npm run x",
            NOTE.replace("notes.md", ".git/x.md") + "make",
        ),
    ),
    "sh may be dash": (
        (
            DASH, "sh -c 'cat x &>/dev/null'", "sh -c 'make &>log; tail log'",
            "sh <<'EOF'\necho $'it\\'s'\nEOF",
        ),
        (  # also where bash is named: a nested text is always read both ways
            f"bash -c '{DASH}'", f"bash <<'EOF'\n{DASH}\nEOF", f"eval '{DASH}'",
            f"bash a.sh; ssh host <<'E'\n{DASH}\nE", f"trap '{DASH}' EXIT",
            f"sh -c '{DASH}'", "dash -c 'cat x &>>l rm y'", f"sh <<'EOF'\n{DASH}\nEOF",
            f"echo '{DASH}' | sh", f"sh -c \"eval '{DASH}'\"", f"sh -c '({DASH})'",
            f"sh -c 'echo `{DASH}`'", f"git -c alias.x='!{DASH}' x",
            "sh -c \"grep \\$'a\\\\'; rm f #'\"",
        ),
    ),
    # T-740: bash before 4.0 (macOS) ends a $( ) at the ) of a case pattern, every
    # other shell does not: a line is judged in both ways
    "a case in a $( )": (
        (
            'out="$(case $1 in clean) echo a;; *) echo b;; esac)"',
            "echo $(case $x in (a) ls;; b) echo rm;; esac)", "echo $(echo case x in a)",
            'x="$(case $1 in a|b) echo "rm f";; esac)"; echo "rm f"',
        ),
        (
            'out="$(case $1 in clean) rm -rf build; echo ok;; *) echo no;; esac)"',
            "echo $(case $x in a) rm f;; b) ls;; esac)",
            'echo "$(case $x in a) ls;; b|c) rm f;; esac)"',
            'echo "$(case $x in\na)\n  ls\n  ;;\nb)\n  rm f\n  ;;\nesac)"',
            'echo "$(case $x\nin a) # it\n rm f;; esac)"',
            'echo "$(case $x in (a) ls;; b) rm f;; esac)"',
            'echo "$(case $x in a) ls;& b) ls;;& c) rm f;; esac)"',
            'echo "$(case $x in @(a|b)) rm f;; esac)"',
            'echo "$( (case $x in a) ls;; b) rm f;; esac) )"',
            'echo "$(case $x in a) case $y in b) ls;; esac;; c) rm f;; esac)"',
            'echo "$(case $x in a) echo $(case $y in b) rm f;; esac);; esac)"',
            'echo "$(case $(ls) in a) rm f;; esac)"',
            'echo "$(if true; then case $x in a) rm f;; esac; fi)"',
            'echo "$(f() { case $1 in a) rm f;; esac; }; f a)"',
            'echo "$(function f { case $1 in a) rm f;; esac; }; f a)"',
            'echo "$(case $x in a) ls;; esac; (ls); rm f)"',
            'echo "$(case $x in a) [[ $x =~ b|esac ]];; c) rm f;; esac)"',
            'diff <(case $x in a) rm f;; esac) "b"', 'x="`echo $(case $x in a) rm f;; esac)`"',
            'cat <<E\n$(case $x in a) rm f;; esac)\nE',
            "sh -c 'echo \"$(case $x in a) rm f;; esac)\"'",
            "bash <<'E'\necho \"$(case $x in a) rm f;; esac)\"\nE",
            'echo "$(case $x in a) cat <<E\nb) it\nE\nrm f;; esac)"',
            # a case that is none, and a line that only the older way reads
            'echo $(echo case x in a) && rm f; echo esac',
            'echo "$(echo case x in a)"; rm f; echo ") ;; esac)"',
            'echo "$(\'case\' x in a)"; rm f; echo ") ;; esac)"',
            'echo "$(case x in a)"; rm f; echo ") ;; esac)"',
            'rm f\necho "$(case x in a) esac"',
        ),
    ),
    # T-727: a word before the ) of a case is no command; more that pass: CASE_PATTERNS
    "the patterns of a case": (
        (
            "if ! case $x in rm) true;; esac; then ls; fi",
            "while { case $x in rm) false;; esac; }; do ls; done",
        ),
        (
            "case $x in rm) rm f;; esac", "case $x in a) echo a;; b|c) rm f;; esac",
            "case $x in a) echo a;; b) echo b;; esac; rm f",
            "case $x in a) ;; esac && rm f", "case $x in a) ;; esac | xargs rm",
            "case $x in\na) ;;\nesac\nrm f", "case $x in a|b) ;; $(rm f)) ;; esac",
            "case $x in `rm f`|b) ;; esac", "case $(rm f) in a|b) ;; esac",
            "case $x in a) case $y in b) ;; esac; rm f;; esac",
            "echo $(case $x in a) echo a;; b) rm f;; esac)",
            "echo $(case $x in a) rm f;; b|rm) ls;; esac)",
            'y="$(case $x in rm|mv) rm f;; esac)"',
            "echo case x in a; rm f", "(echo case x in a|b) && rm f",
            "echo case x in a|rm f", "(echo 'rm f' case x in y|sh)",
            "echo 'rm f' case x in y|sh", "echo a \\;; rm f; echo b",
            "for ((;;)); do rm f; done", "for ((;;i++)); do rm f; done",
            # case as an argument or a file starts no pattern
            "ls | xargs -a case -E in rm", "(ls | xargs -a case -E in rm)",
            "echo $(ls | xargs -a case -E in rm)", "ls | xargs 2> case -E in rm",
            "ls | xargs &> case -E in rm", "find case x in -delete",
            # nor behind a reserved word that is an argument or a file itself
            "find do case x in -delete", "git branch do case x in -D",
            "rsync -a then case x in --delete", "find > do case x in -delete",
            "find > { case x in -delete", "ssh h do case x in 'a) rm -rf d;; esac'",
            "echo $(find do case x in -delete)", "bash -c 'find ! case x in -delete'",
            "(echo 'case x in a'; rm f; echo 'b')", "(case $x in a) ;; esac; rm f)",
            "echo rm f | case $x in a|bash) bash;; esac",
            "echo rm f | case $x in a|eval) bash;; esac",
            "(case $x in a) ;; esac | xargs rm f)", "x=(rm -rf d); \"${x[@]}\"",
        ),
    ),
    # T-749: no ; stands between the head of a loop or an if and its body
    "a head without a ;": (
        (
            'for f do echo "$f"; done', "if [[ -f x ]] then ls; fi", "repeat 3 ls",
            "echo for f do rm x", "git log --grep for f do rm", "echo then rm x",
            "for f in do rm; do echo $f; done", "echo [[ a ]] then rm x",
            "echo repeat 3 rm x", "for f do ls; done; echo rm x",
        ),
        (
            'for f do rm "$f"; done', "sh -c 'for f do rm \"$f\"; done' _ *.tmp",
            "find . -name '*.o' -exec sh -c 'for f do rm \"$f\"; done' _ {} +",
            'time for f do rm "$f"; done', 'if ! for f do rm "$f"; done; then ls; fi',
            'f() { for x do rm "$x"; done; }; f *.o', "for a do for b do rm f; done; done",
            "case $x in a) for f do rm f; done;; esac", "select f do rm f; done",
            "for f do sudo rm f; done", "for do do rm f; done", "for in do rm f; done",
            "for f do find . -delete; done", "echo $(for f do rm f; done)",
            "ls | for f do xargs rm; done", "echo 'rm f' | for f do sh; done",
            "for f 2> l do rm f; done", "for f do > l rm f; done",
            # zsh takes these; repeat is its own
            "if [[ -f x ]] then rm f; fi", "while [[ -f x ]] do rm f; done",
            "if [[ -f x ]] rm f", "if ! [[ a ]] then ls; elif [[ b ]] then rm f; fi",
            "repeat 3 rm f", "repeat 3 do rm f; done", "echo 'rm f' | repeat 1 sh",
            # a redirection at the head: 3 is the count, 2 a descriptor
            "repeat 3 >l rm f", "repeat 3 > /dev/null bash -c 'rm f'",
            "2> l for f do rm f; done", "2> l repeat 3 rm f",
            "> l if [[ a ]] then cat <<'E'\nrm f\nE\nfi; sh l",
        ),
    ),
    # T-727: what a [[ ]] compares with is still read as commands, so nothing passes
    # that only looks like one: [[ is a word like any other when it is quoted, after a
    # redirection or an assignment, in dash and as an argument
    "a delete at a [[ ]]": (
        (),
        (
            "[[ $x =~ ^(rm|mv)$ ]] && rm f", "[[ $x =~ ^(a|b)$ ]]; rm f",
            "[[ $x =~ ^(a|$(rm f))$ ]]", "[[ $x =~ ^(a|`rm f`)$ ]]",
            "[[ a == <(rm f) ]]", "[[ -f x ]] || rm f",
            "\"[[\" a || rm f ]]", "> l [[ a || rm f ]]", "a=(x) [[ b || rm f ]]",
            "sh -c '[[ a || rm f ]]'", "[[ a =~ b | rm f ]]", "a=([[ b ) && rm f ]]",
            "echo [[ ; rm f ]]", "echo [[ a =~ b; rm f; echo c|d ]]",
            "(echo 'rm f' [[ x =~ y|sh && a ]]", "[[ $x == (#i)a ]]\nrm f\n[[ b ]]",
        ),
    ),
}
# more lines of "the patterns of a case" that pass. On Windows they are refused: there the
# PowerShell rules read the text of a Bash line too, and `rm)` is a delete to them
CASE_PATTERNS: tuple[str, ...] = (
    "case $x in add) echo a;; rm) echo b;; esac",
    "case $x in rm|mv) echo a;; (rmdir | unlink) echo b;; esac",
    "case $x in\n  # drop it\n  rm|mv)\n    echo a\n    ;;\n\n  rm) ;;\nesac",
    "case $x in a) echo a;& rm) echo b;;& unlink) echo c;; esac",
    "case $x\nin a|rm) echo a;; esac",
    "f() { case $1 in a|rm) echo a;; esac; }; f rm",
    "if true; then case \"$x y\" in 'a b'|rm) echo a;; esac; fi",
    "case $x in a) case $y in b|rm) echo b;; rm) ;; esac;; rm) ;; esac",
    "bash -c 'case $x in a|rm) echo a;; rm) echo b;; esac'",
    "y=$(case $x in a) echo b;; rm) echo c;; esac)",
    "echo $(case $x in a|rm) echo b;; (rm | mv) echo c;; esac)",
    'y="$(case $x in rm|mv) echo b;; a|rm) echo c;; esac)"',
    'y="$( (case $x in\nrm)\n echo b;;\na|rm) echo c;;\nesac) )"',
    "y=`case $x in rm|mv) echo b;; rm) echo c;; esac`",
)


def test_guard_small_faults() -> None:  # T-650
    """SMALL_FAULTS: what deletes nothing passes, what looks like it and deletes, or
    may, stays refused; CASE_PATTERNS pass where the PowerShell rules do not hold. Asked
    with the rules of Windows on every system. The lines are read, never run."""
    h: ModuleType = _hook_module()
    wrong: list[tuple[bool, str, str]] = []
    with tempfile.TemporaryDirectory() as d:
        at: str = os.path.realpath(d)
        for windows in (False, True) if os.name != "nt" else (True,):
            h.hook.constants.WINDOWS = windows
            for passes, refused in (
                *SMALL_FAULTS.values(),
                ((), CASE_PATTERNS) if windows else (CASE_PATTERNS, ()),
            ):
                for want, some in (("", passes), ("deny", refused)):
                    wrong += [
                        (windows, c, kind) for c in some
                        if (kind := judged(h, c, cwd=at)[0]) != want
                    ]
    assert not wrong, wrong
    kind, why = judged(h, "rm x \\")  # nothing behind the backslash
    assert kind == "unread" and "escape" in why, why


def main() -> int:
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    # the hook reads stdin to its end unless it is a terminal: no in-process call
    # gets the suite's own (an open pipe there hung the suite for good, DB-136)
    sys.stdin = io.TextIOWrapper(io.BytesIO(b""), encoding="utf-8")  # DB-197
    failed: list[str] = []
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except KeyboardInterrupt:
            raise
        except BaseException as e:  # SystemExit from rk.split too
            failed.append(name)
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            if not isinstance(e, AssertionError):
                traceback.print_exc(limit=3, file=sys.stdout)
        finally:
            kit_files.TEMPLATE_DIR = REAL_TEMPLATE
    if failed:
        print(f"{len(failed)} of {len(tests)} failed: {', '.join(failed)}")
        return 1
    print("all ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())

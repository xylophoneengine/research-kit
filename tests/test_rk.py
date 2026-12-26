#!/usr/bin/env python3
"""Tests for rk.py. Run: python3 -I test_rk.py (prints PASS/FAIL per test)."""

from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable
from collections.abc import Iterator
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import TextIO

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import test_stand_in as stand  # noqa: E402

RK_PY: Path = stand.SCRIPTS / "rk.py"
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
    """The files of scripts/<package>/, as "ledger/core/model.py". A test that looks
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


def test_merge_and_drops() -> None:
    tpl: str = "<!-- research-kit: 2 -->\nrule A v2\nrule B\n## Project appendix\nX\n"
    rep: str = "<!-- research-kit: 1 -->\nrule A v1\nPROJ: local\nrule B\n"
    rep += "## Project appendix\nmine\n"
    out: str = kit_files.merge(tpl, rep)
    assert out.endswith("## Project appendix\nmine\n"), out
    assert "rule A v2" in out and "PROJ: local" not in out, out
    assert kit_files.dropped_lines(tpl, rep) == [
        "<!-- research-kit: 1 -->",
        "rule A v1",
        "PROJ: local",
    ], kit_files.dropped_lines(tpl, rep)
    assert kit_files.stamp(tpl) == "2" and kit_files.stamp("x") == "none"
    assert kit_files.split("no heading\n", "kind:paper") == ("no heading\n", "")
    assert kit_files.is_legacy("<!-- paper-playbook: 1 -->\n")
    assert not kit_files.is_legacy(
        "<!-- paper-playbook: 1 -->\n<!-- research-kit: 2 -->\n"
    )


def test_fields_and_kinds_block() -> None:
    app: str = "## Project appendix\nMode:    light\nxMode: no\n"
    assert kit_files.get_field(app, "Mode") == "light"
    app = kit_files.set_field(app, "Mode", "full")
    assert "Mode: full\n" in app and "xMode: no" in app, app
    app = kit_files.set_field(app, "Git policy", "user commits")
    assert kit_files.get_field(app, "Git policy") == "user commits"
    assert kit_files.get_field(app, "Legacy stages") is None
    assert kit_files.kinds_block(["thesis", "paper"]) == (
        "<!-- rk:kinds -->\n"
        "- Kind `paper`: read `pm/kinds/paper.md` at session start and after "
        "every compact.\n"
        "- Kind `thesis`: read `pm/kinds/thesis.md` at session start and after "
        "every compact.\n"
        "<!-- /rk:kinds -->"
    )
    # Inline mention of the marker in prose is not the block.
    prose: str = "See the `<!-- rk:kinds -->` block.\n"
    app2: str = kit_files.set_kinds(prose, ["paper"])
    assert app2.startswith(prose) and kit_files.active_kinds(app2) == ["paper"], app2


def test_init_full() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        code, out = run(kit_setup.cmd_init, repo, ["software"], "full", "user")
        assert code == 0, out
        text: str = (repo / "AGENTS.md").read_text()
        assert re.match(r"<!-- research-kit: \S+ -->", text), text[:80]
        app: str = appendix(repo)
        assert "Mode: full" in app and "Git policy: user commits" in app, app
        assert kit_files.kinds_block(["software"]) in app, app
        assert app.count("- Kind `software`") == 1, app
        assert kit_files.active_kinds(app) == ["software"]
        assert (repo / "pm/kinds/software.md").is_file()
        for sub in [*kit_setup.PM_DIRS, "stages"]:
            assert (repo / "pm" / sub).is_dir(), sub
        assert (repo / "pm/logs/team").is_dir() and not (repo / "pm/waste").exists()
        for f in ("README.md", "ledger.jsonl"):
            assert (repo / "pm" / f).is_file(), f
        assert (repo / "pm/ledger.jsonl").read_bytes() == b""
        for f in ("DECISIONS.md", "DEFERRED.md"):
            assert not (repo / "pm" / f).exists(), f
        readme: str = (repo / "pm/README.md").read_text()
        assert "## Stages" not in readme, readme
        assert "## Open handoffs" not in readme, readme


def test_init_writes_goals_skeleton() -> None:
    """DB-239: AGENTS.md start step 2 reads pm/living/GOALS.md, so init makes it;
    sync --write fills a missing one and never overwrites an existing one."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        code, out = run(kit_setup.cmd_init, repo, ["software"], "light", "user")
        assert code == 0, out
        goals: Path = repo / "pm/living/GOALS.md"
        text: str = goals.read_text()
        for h in ("## Goal", "## Scope", "## Claims or targets"):
            assert h in text, (h, text)
        assert "never copied into stages" in text, text
        goals.write_text("# Goals\n\nmine\n")
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        assert code == 0 and "up to date" in out, out
        assert goals.read_text() == "# Goals\n\nmine\n"
        goals.unlink()
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        assert code == 0 and "create pm/living/GOALS.md" in out, out
        assert "## Goal" in goals.read_text()


def test_init_light_has_no_stages() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        code, out = run(kit_setup.cmd_init, repo, ["paper"], "light", "orchestrator")
        assert code == 0, out
        assert not (repo / "pm/stages").exists()
        app: str = appendix(repo)
        assert kit_files.get_field(app, "Mode") == "light"
        assert kit_files.get_field(app, "Git policy") == "orchestrator commits"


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


def test_sync_pm_tracked_refused_on_integrator_appendix() -> None:  # DB-113 F2
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        code, out = run(kit_setup.cmd_init, repo, ["software"], "full", "integrator",
                        "local")
        assert code == 0, out
        before: dict[str, bytes | None] = snapshot(repo)
        code, out = run(kit_sync.cmd_sync, repo, True, False, "tracked")
        # DB-113 F2: the policy is the appendix's, the user typed no --git
        assert code == 1 and out.endswith(
            kit_setup.INTEGRATOR_APPENDIX_REFUSAL + "\n"
        ), out
        assert "--git integrator" not in out and "Git policy: integrator" in out, out
        assert snapshot(repo) == before  # nothing written
        # a `Git policy:` line above the appendix heading is not the appendix's
        agents: Path = repo / "AGENTS.md"
        text: str = agents.read_text()
        agents.write_text(
            text.replace(
                "Git policy: integrator commits", "Git policy: user commits"
            ).replace(
                kit_files.APPENDIX,
                f"Git policy: integrator commits\n{kit_files.APPENDIX}",
                1,
            )
        )
        code, out = run(kit_sync.cmd_sync, repo, False, False, "tracked")
        assert "needs a local-only pm/" not in out, out
        agents.write_text(text)
        # leaving integrator in the same call is allowed
        code, out = run(kit_sync.cmd_sync, repo, True, False, "tracked", "user")
        assert code == 0, out
        assert kit_files.get_field(appendix(repo), "Git policy") == "user commits"


def test_init_refuses_existing() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        before: dict[str, bytes | None] = snapshot(repo)
        code, out = run(kit_setup.cmd_init, repo, ["software"], "light", "user")
        assert code == 1, out
        assert snapshot(repo) == before


def test_init_rejects_unknown_kind() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        code, out = run(kit_setup.cmd_init, repo, ["poetry"], "full", "user")
        assert code == 1, out
        assert snapshot(repo) == {}, snapshot(repo)


def test_gitignore_block_idempotent() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        gi: Path = repo / ".gitignore"
        gi.write_text("node_modules/")  # no trailing newline on purpose

        def check() -> None:
            text: str = gi.read_text()
            assert "node_modules/\n" in text, text
            assert text.count(kit_files.GI_START) == 1, text
            assert text.count(kit_files.GI_END) == 1, text
            assert "pm/waste/" in text and "_dry/" in text, text
            assert "pm/STATUS.md" in text, text
            # D-206: the viewer's two stores are never in git
            assert "pm/viewer-notes.jsonl\n" in text and "pm/inbox.jsonl\n" in text, text

        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        check()
        assert kit_files.ensure_gitignore(repo) is False
        check()
        for _ in range(2):
            assert run(kit_setup.cmd_add_kind, repo, "software")[0] == 0
            check()
            assert run(kit_sync.cmd_sync, repo, True, False)[0] == 0
            check()


def test_gitignore_keeps_team_reports_tracked() -> None:
    """The real template block ignores pm/waste/ but never the report folders."""
    exe: str | None = shutil.which("git")
    assert exe is not None, "git not found"
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d)
        kit_files.TEMPLATE_DIR = REAL_TEMPLATE
        (repo / ".gitignore").write_text(kit_files.gitignore_text(""))
        genv: dict[str, str] = {
            **os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"
        }
        subprocess.run([exe, "-C", d, "init", "-q"], env=genv, check=True)

        def ignored(rel: str) -> bool:
            r: subprocess.CompletedProcess[bytes] = subprocess.run(
                [exe, "-C", d, "check-ignore", "-q", rel], env=genv, capture_output=True
            )
            assert r.returncode in (0, 1), r
            return r.returncode == 0

        assert ignored("pm/waste/team/x/sr1-r1.md")
        for rel in ("pm/viewer-notes.jsonl", "pm/inbox.jsonl"):  # D-206
            assert ignored(rel), rel
        for rel in ("pm/logs/team/2026-11-14-1916/sr1-r1.md",
                    "pm/stages/03b-paper-scan/notes/team/sr1-r1.md"):
            assert not ignored(rel), rel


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
        code, out = run(kit_setup.cmd_add_kind, repo, "experiment")
        assert code == 0, out
        app: str = appendix(repo)
        assert kit_files.kinds_block(["paper", "experiment"]) in app, app
        assert kit_files.active_kinds(app) == ["paper", "experiment"]
        assert (repo / "pm/kinds/experiment.md").is_file()


def test_add_kind_active_is_noop() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        before: bytes = (repo / "AGENTS.md").read_bytes()
        code, out = run(kit_setup.cmd_add_kind, repo, "paper")
        assert code == 0, out
        assert (repo / "AGENTS.md").read_bytes() == before


def test_add_kind_unknown() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        before: dict[str, bytes | None] = snapshot(repo)
        code, out = run(kit_setup.cmd_add_kind, repo, "poetry")
        assert code == 1, out
        assert all(k in out for k in kit_files.KINDS), out
        assert snapshot(repo) == before


def test_upgrade() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "light", "user")[0] == 0
        code, out = run(kit_setup.cmd_upgrade, repo)
        assert code == 0, out
        assert kit_files.get_field(appendix(repo), "Mode") == "full"
        assert (repo / "pm/stages").is_dir()
        code, out = run(kit_setup.cmd_upgrade, repo)
        assert code == 0 and "already full" in out, out


# ---- Task 4: sync + legacy migration ------------------------------------------


def test_sync_up_to_date() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert (
            run(kit_setup.cmd_init, repo, ["software", "paper"], "full", "user")[0] == 0
        )
        code, out = run(kit_sync.cmd_sync, repo, False, False)
        assert code == 0 and "up to date" in out, out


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
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        assert code == 2, out
        assert kfile.read_text() == edited
        code, out = run(kit_sync.cmd_sync, repo, True, True)
        assert code == 0, out
        assert (
            kfile.read_text()
            == (kit_files.TEMPLATE_DIR / "kinds/software.md").read_text()
        )


def test_migrate_legacy_moves_nothing() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        legacy: str = (
            "<!-- paper-playbook: 2026-11-12d -->\n# old\nold rule\n"
            "## Project appendix\nmine\n"
        )
        (repo / "AGENTS.md").write_text(legacy)
        (repo / "WASTE").mkdir()
        (repo / "WASTE/x").write_text("x\n")
        (repo / "paper/stages/01").mkdir(parents=True)
        (repo / "paper/stages/01/README.md").write_text("stage 01\n")
        assert kit_files.is_legacy(legacy)
        assert run(kit_setup.cmd_add_kind, repo, "software")[0] == 1
        assert run(kit_setup.cmd_upgrade, repo)[0] == 1
        before: dict[str, bytes | None] = snapshot(repo)

        code, out = run(kit_sync.cmd_sync, repo, False, False)
        assert code == 0 and "DROPPED" in out and "old rule" in out, out
        assert snapshot(repo) == before, "dry run wrote something"
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        assert code == 2, out
        assert snapshot(repo) == before, "refused write wrote something"

        code, out = run(kit_sync.cmd_sync, repo, True, True)
        assert code == 0, out
        after: dict[str, bytes | None] = snapshot(repo)
        for k, v in before.items():  # nothing moved or changed except AGENTS.md
            if k != "AGENTS.md":
                assert after.get(k, b"<gone>") == v, k
        text: str = (repo / "AGENTS.md").read_text()
        assert not kit_files.is_legacy(text) and "old rule" not in text, text
        app: str = appendix(repo)
        assert "mine" in app, app
        assert kit_files.get_field(app, "Legacy stages") == "paper/stages/", app
        assert kit_files.get_field(app, "Legacy waste") == "WASTE/", app
        assert kit_files.get_field(app, "Mode") == "full", app
        assert kit_files.get_field(app, "Git policy") == "user commits", app
        assert kit_files.active_kinds(app) == ["paper"], app
        assert (repo / "pm/kinds/paper.md").is_file()
        assert (repo / "pm/stages").is_dir()
        assert (repo / "pm/ledger.jsonl").is_file()
        assert "up to date" in run(kit_sync.cmd_sync, repo, False, False)[1]


def _legacy_repo(root: Path, appendix_text: str, claude: str | None = None) -> Path:
    repo: Path = setup(root)
    (repo / "AGENTS.md").write_text(
        "<!-- paper-playbook: 1 -->\n# old\nold rule\n## Project appendix\n"
        + appendix_text
    )
    if claude is not None:
        (repo / "CLAUDE.md").write_bytes(claude.encode())
    return repo


def test_sync_dropped_line_printed_in_full() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _legacy_repo(Path(d), "mine\n")
        tail: str = "repo-specific tail " + "x" * 600 + " END"
        text: str = (repo / "AGENTS.md").read_text()
        (repo / "AGENTS.md").write_text(text.replace("old rule", "old rule " + tail))
        out: str = run(kit_sync.cmd_sync, repo, False, False)[1]
        assert f"  AGENTS.md | old rule {tail}\n" in out, out


def test_migrate_one_blank_line_before_appended_block() -> None:
    for app in ("mine\n", "mine", "mine\n\n", "mine\n\n\n\n"):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = _legacy_repo(Path(d), app)
            assert run(kit_sync.cmd_sync, repo, True, True)[0] == 0
            got: str = appendix(repo)
            assert got.startswith("## Project appendix\nmine\n\nMode: full\n"), got
            assert "\n\n\n" not in got, repr(got)
            assert "up to date" in run(kit_sync.cmd_sync, repo, False, False)[1]


def test_migrate_appendix_with_fields_gets_no_blank() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _legacy_repo(Path(d), "Mode: light\nGit policy: x\nmine\n")
        assert run(kit_sync.cmd_sync, repo, True, True)[0] == 0
        got: str = appendix(repo)
        assert got.startswith(
            "## Project appendix\nMode: full\nGit policy: user commits\nmine\n"
        ), got


def test_migrate_claude_md_pointer() -> None:
    claude: str = (
        "Read paper/README.md first.\n"
        "See docs/paper/README.md and xpaper/README.md and paper/README.mdx.\n"
        "Also `paper/README.md`.\n"
    )
    want: str = claude.replace("Read paper/", "Read pm/").replace("`paper/", "`pm/")
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _legacy_repo(Path(d), "mine\n", claude)
        before: dict[str, bytes | None] = snapshot(repo)
        code, out = run(kit_sync.cmd_sync, repo, False, False)
        assert code == 0 and "pointer paper/README.md -> pm/README.md" in out, out
        assert snapshot(repo) == before, "dry run wrote something"
        assert run(kit_sync.cmd_sync, repo, True, True)[0] == 0
        got: bytes = (repo / "CLAUDE.md").read_bytes()
        assert got.decode().startswith(want), got
        # the research-kit block is appended after the untouched text
        assert b"research-kit:compact" in got
        assert "up to date" in run(kit_sync.cmd_sync, repo, False, False)[1]


def test_pointer_dot_slash_yes_dot_dot_slash_no() -> None:
    old: str = "a ./paper/README.md b ../paper/README.md c x./paper/README.md\n"
    want: str = "a ./pm/README.md b ../paper/README.md c x./paper/README.md\n"
    assert kit_sync.repoint_paper_readme(old) == want, kit_sync.repoint_paper_readme(
        old
    )


def test_claude_md_pointer_only_for_legacy() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        text: str = (repo / "CLAUDE.md").read_text() + "see paper/README.md\n"
        (repo / "CLAUDE.md").write_text(text)
        code, out = run(kit_sync.cmd_sync, repo, True, True)
        assert code == 0 and "up to date" in out, out
        assert (repo / "CLAUDE.md").read_text() == text


def test_help_usage_lists_ledger_commands() -> None:
    r: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-I", str(RK_PY), "--help"], capture_output=True, text=True
    )
    usage: str = r.stdout.split("\n\n", 1)[0]
    positional: str = r.stdout.split("positional arguments:", 1)[1]
    positional = positional.split("options:", 1)[0]
    cmds: tuple[str, ...] = (
        "sync", "add", "import", "list", "stage-close", "stage-open",
        "stage-rename", "brief-check", "shelve",
    )
    for cmd in cmds:
        assert re.search(rf"[{{,]{cmd}[,}}]", usage), usage
        assert re.search(rf"[{{,]{cmd}[,}}]", positional), positional
    assert "  rk shelve ID [ID ...] --note TEXT" in r.stdout, r.stdout  # reference


def test_help_usage_lists_staged_and_land() -> None:  # spec-staged-status, D-50/51
    r: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-I", str(RK_PY), "--help"], capture_output=True, text=True
    )
    usage: str = r.stdout.split("\n\n", 1)[0]
    for cmd in ("staged", "land"):
        assert re.search(rf"[{{,]{cmd}[,}}]", usage), usage
    assert "  rk staged ID [ID ...] --note TEXT --desc TEXT [--ref PATH]..." in (
        r.stdout
    )  # DB-89: --desc
    for flag in ("--desc", "--branch", "--commit", "--file"):
        assert flag in r.stdout, flag
    assert "  rk land --note TEXT [--ref PATH]... [--stage S] [ID ...]" in r.stdout


# ---- Tasks 5-8: real template content (other teammates deliver it) -----------


def test_template_core() -> None:
    text: str = (REAL_TEMPLATE / "AGENTS.md").read_text()
    n: int = len(text.splitlines())
    assert n <= 300, f"core template has {n} lines (> 300)"
    # what rk itself looks for in the file
    for mark in ("\n## Project appendix", "<!-- rk:kinds -->", "\nMode:", "\nGit policy:"):
        assert mark in text, mark
    for gone in (
        "DECISIONS.md",
        "DEFERRED.md",
        "NEXT_STEPS",
        "TASKS.md",
        "FETCH_FAILED",
        "Open handoffs",
        "open-handoffs",
    ):
        assert gone not in text, gone
    assert "paper-playbook" not in text, "core template mentions paper-playbook"


def _cells(row: str) -> list[str]:
    return [c.strip().strip("*` ").strip() for c in row.strip().strip("|").split("|")]


def _stage_table_problems(text: str) -> list[str]:
    """Each data row of a table whose header has a 'Stage' cell needs Done when."""
    problems: list[str] = []
    tables: list[list[str]] = []
    cur: list[str] = []
    for ln in [*text.splitlines(), ""]:
        if ln.lstrip().startswith("|"):
            cur.append(ln)
        elif cur:
            tables.append(cur)
            cur = []
    for rows in tables:
        header: list[str] = [c.lower() for c in _cells(rows[0])]
        if not any("stage" in c for c in header):
            continue
        col: int | None = header.index("done when") if "done when" in header else None
        for row in rows[1:]:
            if re.fullmatch(r"\s*\|?[\s:|-]+\|?\s*", row):
                continue  # separator row
            cells: list[str] = _cells(row)
            ok: bool = "done when" in row.lower() or (
                col is not None and col < len(cells) and bool(cells[col])
            )
            if not ok:
                problems.append(f"stage row without Done when: {row.strip()[:60]}")
    return problems


def test_kind_files() -> None:
    problems: list[str] = []
    for k in kit_files.KINDS:
        path: Path = REAL_TEMPLATE / "kinds" / f"{k}.md"
        if not path.is_file():
            problems.append(f"{k}: missing {path.name}")
            continue
        text: str = path.read_text()
        lines: list[str] = text.splitlines()
        if not lines or not re.fullmatch(
            rf"<!-- research-kit-kind {re.escape(k)}: \S+ -->", lines[0]
        ):
            problems.append(f"{k}: line 1 is not the research-kit-kind stamp")
        cap: int = 200 if k == "paper" else 150
        if len(lines) > cap:
            problems.append(f"{k}: {len(lines)} lines (> {cap})")
        if "paper-playbook" in text:
            problems.append(f"{k}: mentions paper-playbook")
        if "|" not in text and "Done when" not in text:
            problems.append(f"{k}: no stage table / Done when (placeholder?)")
        problems += [f"{k}: {p}" for p in _stage_table_problems(text)]
    assert not problems, "\n    ".join(["kind file problems:", *problems])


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


def test_sync_flags_write_the_parts_of_the_new_value() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _parts_repo(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        code, out = run(kit_sync.cmd_sync, repo, True, False, "local", "integrator")
        assert code == 0 and "DROPPED" not in out, out
        assert _generic(repo) == _fake_lines("integrator", "full", "local")
        code, out = run(kit_sync.cmd_sync, repo, True, False, "tracked", "orchestrator")
        assert code == 0 and "DROPPED" not in out, out
        assert _generic(repo) == _fake_lines("orchestrator", "full", "tracked")


def test_unknown_value_writes_every_part_of_the_axis() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _parts_repo(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        assert "note:" not in run(kit_sync.cmd_sync, repo, False, False)[1]
        _edit(repo, "Git policy: user commits", "Git policy: we all commit")
        assert _behind(repo) == ["AGENTS.md does not fit git=? (written for user)"]
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        note: str = ("note: rk does not know the appendix line `Git policy: we all "
                     "commit`, so the rules of every git policy are written")
        assert code == 0 and out.count(note) == 1 and "DROPPED" not in out, out
        got: list[str] = _generic(repo)
        assert got[1] == "<!-- rk:written-for git=all mode=full pm=tracked -->", got
        for rule in ("user rule", "worktree rule", "ledger rule", "stage rule"):
            assert rule in got, rule
        assert "no stages" not in got and _behind(repo) == []
        out = run(kit_sync.cmd_sync, repo, False, False)[1]
        assert note in out and "up to date" in out, out
        _edit(repo, "Mode: full\n", "")
        out = run(kit_sync.cmd_sync, repo, True, False)[1]
        assert "has no `Mode:` line, so the rules of every mode are written" in out, out
        assert "no stages" in _generic(repo) and "stage rule" in _generic(repo)


def test_dropped_lists_own_lines_not_other_parts() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _parts_repo(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "orchestrator")[0] == 0
        _edit(repo, "ledger rule\n", "ledger rule\nmy own rule\n")
        _edit(repo, "Git policy: orchestrator", "Git policy: user")
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        assert code == 2 and "DROPPED: 1 line(s)" in out, out
        assert "  AGENTS.md | my own rule\n" in out, out


def test_upgrade_writes_the_full_mode_rules() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _parts_repo(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "light", "user")[0] == 0
        code, out = run(kit_setup.cmd_upgrade, repo)
        assert code == 0 and "sync" not in out, out
        assert _generic(repo) == _fake_lines("user", "full", "tracked")
        assert _behind(repo) == []


def test_upgrade_leaves_an_edited_or_older_file_to_sync() -> None:
    for old, new in (("rule A\n", "rule A\nmy own rule\n"), ("T1 -->", "T0 -->")):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = _parts_repo(Path(d))
            assert run(kit_setup.cmd_init, repo, ["paper"], "light", "user")[0] == 0
            _edit(repo, old, new)
            before: list[str] = _generic(repo)
            code, out = run(kit_setup.cmd_upgrade, repo)
            assert code == 0 and "run sync" in out, out
            assert kit_files.get_field(appendix(repo), "Mode") == "full"
            assert (repo / "pm/stages").is_dir() and _generic(repo) == before
            assert _behind(repo) == ["AGENTS.md does not fit mode=full (written for "
                                     "light)"]


def test_upgrade_refuses_integrator_with_a_tracked_pm() -> None:
    """As init and sync do: rk writes no file for that setup."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _parts_repo(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "light", "user")[0] == 0
        _edit(repo, "Git policy: user commits", "Git policy: integrator commits")
        before: bytes = (repo / "AGENTS.md").read_bytes()
        code, out = run(kit_setup.cmd_upgrade, repo)
        assert code == 1 and kit_setup.INTEGRATOR_APPENDIX_REFUSAL in out, out
        assert f"sync {repo}" in out, out  # the flags the text names are sync's
        assert (repo / "AGENTS.md").read_bytes() == before
        assert not (repo / "pm/stages").exists()


def test_mode_line_with_a_remark_counts_for_upgrade_and_sync() -> None:
    line: str = "Mode: full (since May)"
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _parts_repo(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "light", "user")[0] == 0
        _edit(repo, "Mode: light", line)
        assert run(kit_sync.cmd_sync, repo, True, False)[0] == 0
        assert (repo / "pm/stages").is_dir()
        code, out = run(kit_setup.cmd_upgrade, repo)
        assert code == 0 and "already full" in out, out
        assert line in appendix(repo)


def test_init_without_git_says_what_is_lost() -> None:
    line: str = "no git repo: pm/ is not tracked, no worktrees, no tracing of the files"
    for pm in ("tracked", "local"):
        with tempfile.TemporaryDirectory() as d:
            root: Path = Path(d)
            (root / "a").mkdir()
            out: str = runk(
                kit_setup.cmd_init, setup(root / "a"), ["paper"], "light", "user", pm=pm
            )[1]
            assert out.count(line) == 1, out
            (root / "b").mkdir()
            repo: Path = _git_repo(root / "b")
            sub: Path = repo / "sub"
            sub.mkdir()
            for at in (repo, sub):  # a subfolder of a repo is in it
                out = runk(kit_setup.cmd_init, at, ["paper"], "light", "user", pm=pm)[1]
                assert line not in out, out


# the numbered headings of a written AGENTS.md
SECTIONS_FULL: list[str] = (
    "0 1 2 3 3.1 3.2 3.3 4 4.1 4.2 4.4 5 5.1 5.2 5.3 5.4 6 7 8").split()
SECTIONS_LIGHT: list[str] = "0 1 2 3 4 4.1 4.2 4.4 5 5.1 5.2 5.3 5.4 6 7 8 9".split()


def test_core_template_variants() -> None:
    """The shipped template: each of the 12 variants fits the cap, carries its own
    rules, no marker, and no rule another part of the same file forbids."""
    raw: str = (REAL_TEMPLATE / "AGENTS.md").read_text()
    sizes: dict[tuple[str, str, str], int] = {}
    for git, mode, pm in VARIANTS:
        v: tuple[str, str, str] = (git, mode, pm)
        text: str = kit_files.render_core(raw, {"git": git, "mode": mode, "pm": pm})
        sizes[v] = len(text.encode("utf-8"))
        assert "rk:when" not in text and "\n\n\n" not in text, v
        assert text.splitlines()[1] == (
            f"<!-- rk:written-for git={git} mode={mode} pm={pm} -->"), v
        assert [f"\n- `{p} commits`: " in text for p in  # `user commits` is the default
                ("user", "orchestrator", "integrator")] == [
            git == p for p in ("user", "orchestrator", "integrator")], v
        numbers: list[str] = re.findall(r"^##+ ([0-9.]+[0-9]|[0-9])", text, re.M)
        assert numbers == (SECTIONS_FULL if mode == "full" else SECTIONS_LIGHT), v
        only: dict[str, bool] = {  # a few words of a rule: the setups that have it
            "Nobody pushes": True,
            "Never commit secrets": True,
            "Never delete a file": True,
            "`GIT_DIR`": True,
            "one task branch": git != "user",
            "Only the lead merges": git != "user",
            "there is no task branch": git == "user",
            "name `pm/ledger.jsonl`": git == "user" and pm == "tracked",
            "`git add pm/ledger.jsonl`": git == "orchestrator" and pm == "tracked",
            "`Integrator:`": git == "integrator",
            "force-added": pm == "local",
            "committed with the work": pm == "tracked",
            "### 3.3 ": mode == "full",
            "| `stage` |": mode == "full",
            "## 9. Light mode": mode == "light",
        }
        wrong: list[str] = [s for s, has in only.items() if (s in text) != has]
        assert not wrong, (v, wrong)
    assert max(sizes.values()) <= 24_576, sizes


def _block(repo: Path) -> str:
    return (repo / "CLAUDE.md").read_text()


def _init(repo: Path) -> None:
    code, out = run(kit_setup.cmd_init, repo, ["software"], "light", "user")
    assert code == 0, out


def test_compact_block_created_on_init() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        _init(repo)
        body: str = (kit_files.TEMPLATE_DIR / "compact-instructions.md").read_text()
        want: str = f"{kit_files.CB_START}\n{body}{kit_files.CB_END}\n"
        assert _block(repo) == want, _block(repo)


def test_compact_block_idempotent() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        _init(repo)
        for _ in range(2):
            code, out = run(kit_sync.cmd_sync, repo, True, False)
            assert code == 0 and "up to date" in out, out
        assert _block(repo).count(kit_files.CB_START) == 1, _block(repo)
        assert _block(repo).count(kit_files.CB_END) == 1, _block(repo)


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
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        assert code == 0, out
        text: str = _block(repo)
        assert text.startswith(above) and text.endswith(below), text
        assert "OLD TEXT" not in text and "Keep verbatim" in text, text
        assert text.count(kit_files.CB_START) == 1, text


def test_compact_block_appended_when_missing_markers() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        _init(repo)
        (repo / "CLAUDE.md").write_text("user line\n")
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        assert code == 0, out
        text: str = _block(repo)
        assert text.startswith(f"user line\n\n{kit_files.CB_START}\n"), text
        assert (
            text.endswith(f"{kit_files.CB_END}\n")
            and text.count(kit_files.CB_START) == 1
        ), text


def test_sync_dry_run_does_not_write_compact() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        _init(repo)
        (repo / "CLAUDE.md").write_text("user line\n")
        before: dict[str, bytes | None] = snapshot(repo)
        code, out = run(kit_sync.cmd_sync, repo, False, False)
        assert code == 0 and "Compact Instructions" in out, out
        assert "DROPPED" not in out and "dry run" in out, out
        assert snapshot(repo) == before


@contextlib.contextmanager
def _harness(name: str) -> Iterator[None]:
    """RK_HARNESS = `name` inside the block, claude-code (the module's) after it."""
    os.environ["RK_HARNESS"] = name
    try:
        yield
    finally:
        os.environ["RK_HARNESS"] = "claude-code"


def test_init_writes_claude_md_only_under_claude_code() -> None:  # DB-234
    for harness, want in (("claude-code", True), ("codex", False), ("none", False),
                          ("opencode", False)):
        with tempfile.TemporaryDirectory() as d, _harness(harness):
            repo: Path = setup(Path(d))
            code, out = run(kit_setup.cmd_init, repo, ["software"], "light", "user")
            assert code == 0 and (repo / "CLAUDE.md").exists() is want, (harness, out)
            assert ("CLAUDE.md Compact Instructions block" in out) is want, out


def test_sync_adds_claude_md_when_claude_code_arrives() -> None:  # DB-234, C9
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        with _harness("codex"):
            _init(repo)
            code, out = run(kit_sync.cmd_sync, repo, True, False)
            assert code == 0 and "Compact Instructions" not in out, out
            assert not (repo / "CLAUDE.md").exists()
        run(kit_sync.cmd_sync, repo, True, False)  # claude-code
        assert "Compact Instructions" in (repo / "CLAUDE.md").read_text()


def test_sync_repoints_an_existing_claude_md_under_any_harness() -> None:  # T6 m1
    with tempfile.TemporaryDirectory() as d, _harness("codex"):
        repo: Path = _legacy_repo(Path(d), "mine\n", "Read paper/README.md first.\n")
        code, out = run(kit_sync.cmd_sync, repo, True, True)
        assert code == 0 and "pointer paper/README.md -> pm/README.md" in out, out
        got: str = (repo / "CLAUDE.md").read_text()
        assert got == "Read pm/README.md first.\n", got  # no compact block off Claude
    with tempfile.TemporaryDirectory() as d, _harness("codex"):
        repo = _legacy_repo(Path(d), "mine\n")
        assert run(kit_sync.cmd_sync, repo, True, True)[0] == 0
        assert not (repo / "CLAUDE.md").exists()  # never created outside claude-code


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


def test_diff_whitespace_only_change() -> None:
    """DB-96: a change that splitlines hides (final newline, CRLF) is not blank."""
    note: str = "whitespace-only change"
    assert kit_files.diff("a\nb\n", "a\nb", "f").count(note) == 1
    assert kit_files.diff("a\r\nb\r\n", "a\nb\n", "f").count(note) == 1
    assert note not in kit_files.diff(
        "a\nb\n", "a\nc\n", "f"
    )  # a real diff stays as is
    with tempfile.TemporaryDirectory() as d:  # the global-rules dry run shows it
        setup(Path(d))
        f: Path = Path(d) / "home" / "CLAUDE.md"
        assert run(kit_sync.cmd_global_rules, f, True)[0] == 0
        f.write_text(f.read_text().rstrip("\n"))  # no final newline on disk
        code, out = run(kit_sync.cmd_global_rules, f, False)
        assert code == 0 and note in out and "dry run" in out, out


def test_sync_unstamped_agents_without_appendix() -> None:
    """DB-98: an AGENTS.md with no stamp and no appendix heading is an error that
    names the file, the heading and the way out; nothing is written."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["software"], "full", "user")[0] == 0
        (repo / "AGENTS.md").write_text("# my old rules\nrule X\n")
        before: dict[str, bytes | None] = snapshot(Path(d))
        for write in (False, True):
            code, out = run(kit_sync.cmd_sync, repo, write, False)
            assert code == 1 and out.startswith("error: "), out
            assert str(repo / "AGENTS.md") in out and kit_files.APPENDIX in out, out
            assert "by hand" in out, out
            assert snapshot(Path(d)) == before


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
        assert r.stdout == " M pm/ledger.jsonl\n", r.stdout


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
# the block of the first build: same markers, unanchored lines
LEGACY_BLOCK: str = (
    f"{START_LOCAL}\npm/\nAGENTS.md\nCLAUDE.md\n_dry/\n# <<< research-kit\n"
)
OLD_BLOCK: str = f"{START_LOCAL}\nOLD\n# <<< research-kit\n"
TRACKED_BLOCK: str = "# >>> research-kit\npm/waste/\n# <<< research-kit\n"
CONFIG_LOCAL: str = '{\n  "pm": "local"\n}\n'
CONFIG_TRACKED: str = '{\n  "pm": "tracked"\n}\n'
NO_GIT: str = "no git repo: exclude block not written"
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


def _fake_git(root: Path) -> tuple[Path, str]:
    """A git on PATH that only touches a marker: (marker, PATH value)."""
    fake: Path = root / "fakebin"
    fake.mkdir()
    marker: Path = root / "git-called"
    stand.stand_in(fake / "git", f"#!/bin/sh\ntouch '{marker}'\n")
    return marker, f"{fake}{os.pathsep}{os.environ['PATH']}"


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


def _created_line(out: str) -> str:
    return next(ln for ln in out.splitlines() if ln.startswith("created pm/"))


def _config_but_trail(repo: Path) -> str:
    """The text of pm/config.json without the key `trail_since`, which every install
    of the commit hook in a git repo leaves there (T-498)."""
    text: str = (repo / "pm/config.json").read_text()
    cfg: dict[str, object] = json.loads(text)
    assert text == json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", text
    assert isinstance(cfg.pop("trail_since"), str), text
    return json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"


# R2: a folder that is not local and in no git repo runs no git command (a guard:
# green before the build, must stay green; in a repo the commit hook asks git, T-498)
def test_local_r2_no_git_without_pm() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = setup(root)
        marker, path = _fake_git(root)
        with _path(path):
            assert run(kit_setup.cmd_init, repo, ["paper"], "light", "user")[0] == 0
            assert run(kit_sync.cmd_sync, repo, False, False)[0] == 0
            assert run(kit_sync.cmd_sync, repo, True, False)[0] == 0
            assert run(kit_setup.cmd_add_kind, repo, "software")[0] == 0
            assert run(kit_setup.cmd_upgrade, repo)[0] == 0
            (repo / "pm/config.json").write_text(CONFIG_TRACKED)  # declared
            assert run(kit_sync.cmd_sync, repo, True, False)[0] == 0
            assert run(kit_setup.cmd_add_kind, repo, "thesis")[0] == 0
        assert not marker.exists(), "rk ran git in a tracked repo"


# R2, design D1: `--pm tracked` on a repo that is not local runs no git command
# and writes no pm/config.json
def test_local_r2_pm_tracked_runs_no_git() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = setup(root)
        marker, path = _fake_git(root)
        with _path(path):
            code, out = runk(
                kit_setup.cmd_init, repo, ["paper"], "light", "user", pm="tracked"
            )
            assert code == 0, out
            for write in (False, True):
                code, out = runk(kit_sync.cmd_sync, repo, write, False, pm="tracked")
                assert code == 0, out
        assert not marker.exists(), "rk ran git for --pm tracked"
        assert not (repo / "pm/config.json").exists()


# I6: the CLI flag `--pm {local,tracked}` on init and sync
def test_local_cli_pm_flag() -> None:
    def cli(*argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-I", str(RK_PY), *argv], capture_output=True, text=True
        )

    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d) / "repo"
        repo.mkdir()
        for sub in ("init", "sync"):
            assert "--pm {local,tracked}" in cli(sub, "--help").stdout, sub
        init: list[str] = ["init", str(repo), "--kinds", "paper", "--mode", "light"]
        bad: subprocess.CompletedProcess[str] = cli(*init, "--pm", "bogus")
        assert bad.returncode == 2 and list(repo.iterdir()) == [], bad
        r: subprocess.CompletedProcess[str] = cli(*init, "--pm", "local")
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert (repo / "pm/config.json").read_text() == CONFIG_LOCAL
        assert NO_GIT in r.stdout, r.stdout  # a temp dir is no git repo
        r = cli("sync", str(repo), "--pm", "tracked")
        assert r.returncode == 0 and "== pm/config.json ==" in r.stdout, r.stdout
        assert (repo / "pm/config.json").read_text() == CONFIG_LOCAL  # dry run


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


# R8, I5i: a local repo's init, sync, add-kind and upgrade neither create nor
# change .gitignore and .gitattributes
def test_local_never_touches_gitignore_files() -> None:
    for present in (False, True):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = _git_repo(Path(d))
            gi: Path = repo / ".gitignore"
            ga: Path = repo / ".gitattributes"
            if present:
                gi.write_bytes(b"keep-me/")  # no newline at the end on purpose
                ga.write_bytes(b"*.png binary")
            steps: list[tuple[str, Callable[[], tuple[int, str]]]] = [
                ("init", lambda: runk(
                    kit_setup.cmd_init, repo, ["paper"], "light", "user", pm="local")),
                ("add-kind", lambda: run(kit_setup.cmd_add_kind, repo, "software")),
                ("upgrade", lambda: run(kit_setup.cmd_upgrade, repo)),
                ("sync", lambda: run(kit_sync.cmd_sync, repo, True, False)),
            ]  # fmt: skip
            for name, step in steps:
                code, out = step()
                assert code == 0, (name, out)
                if name == "init":
                    line: str = _created_line(out)
                    assert "pm/config.json" in line, line
                    assert ".gitignore" not in line, line
                    assert ".gitattributes" not in line, line
                if present:
                    assert gi.read_bytes() == b"keep-me/", (name, gi.read_bytes())
                    assert ga.read_bytes() == b"*.png binary", name
                else:
                    assert not gi.exists() and not ga.exists(), name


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
        line: str = _created_line(out)
        assert "pm/config.json" in line and ".git/info/exclude" in line, line
        assert ".gitignore" not in line and ".gitattributes" not in line, line
        assert _g(repo, "status", "--porcelain") == "", "something is not excluded"
        _g(repo, "check-ignore", "-q", "pm/ledger.jsonl")  # rc 0: ignored


# R9: text outside the markers stays byte-equal; a 0.2.5 tracked block in the
# exclude file (start line `# >>> research-kit`) is never matched by the block
def test_local_exclude_block_keeps_text_outside() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        (root / "a").mkdir()
        repo: Path = _git_repo(root / "a")  # appended after other text
        above: str = f"# mine\nmy/\n{TRACKED_BLOCK}\nmid/\n"
        _excl(repo).write_text(above)
        code, out = runk(
            kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local"
        )
        assert code == 0, out
        text: str = _excl(repo).read_text()
        assert text.startswith(above) and text.endswith(BLOCK), text
        assert text.count(START_LOCAL) == 1, text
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


# R9, I5e: sync --write refreshes the block in place; a second run changes
# nothing (same bytes); one block after every run
def test_local_exclude_block_twice_same_bytes() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _git_repo(Path(d))
        assert (
            runk(kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local")[0]
            == 0
        )
        done: bytes = _excl(repo).read_bytes()
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        assert code == 0 and "up to date" in out, out
        assert _excl(repo).read_bytes() == done
        _excl(repo).write_text(_excl(repo).read_text().replace(BLOCK, OLD_BLOCK))
        for want in ("wrote .git/info/exclude", "up to date"):  # refresh, then none
            code, out = run(kit_sync.cmd_sync, repo, True, False)
            assert code == 0 and want in out, (want, out)
            assert ("wrote " in out) == (want != "up to date"), out
            assert _excl(repo).read_bytes() == done, _excl(repo).read_text()
            assert _excl(repo).read_text().count(START_LOCAL) == 1


def _ignored(top: Path, rel: str) -> bool:
    """Does git (run at `top`, the git top level) ignore the path `rel`?"""
    exe: str | None = shutil.which("git")
    assert exe is not None, "git not found"
    r: subprocess.CompletedProcess[bytes] = subprocess.run(
        [exe, "-C", str(top), "check-ignore", "-q", "--no-index", rel],
        env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1",
             "GIT_CONFIG_GLOBAL": "/dev/null"},
        capture_output=True,
    )  # fmt: skip
    assert r.returncode in (0, 1), r
    return r.returncode == 0


# R9 (a), D-77, addendum v2: top-level repo: the block is anchored; `_dry/` at
# any depth is ignored
def test_local_exclude_block_anchored_top_level() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _git_repo(Path(d))
        assert (
            runk(kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local")[0]
            == 0
        )
        assert _excl(repo).read_text().endswith(BLOCK), _excl(repo).read_text()
        assert "/pm/\n/AGENTS.md\n/CLAUDE.md\n/**/_dry/\n" in BLOCK
        for rel in ("pm/f", "AGENTS.md", "CLAUDE.md", "_dry/f", "x/_dry/f"):
            assert _ignored(repo, rel), rel
        for rel in ("x/pm/f", "x/CLAUDE.md", "x/AGENTS.md", "template/pm/f"):
            assert not _ignored(repo, rel), rel


# R9 (b), D-77: repo folder `sub/` of a git repo: the lines carry `/sub/`
def test_local_exclude_block_anchored_in_subfolder() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        kit_files.TEMPLATE_DIR = fake_template(root)
        top: Path = root / "top"
        sub: Path = top / "sub"
        sub.mkdir(parents=True)
        _g(top, "init", "-q")
        assert (
            runk(kit_setup.cmd_init, sub, ["paper"], "full", "user", pm="local")[0] == 0
        )
        assert _excl(top).read_text().endswith(block("sub/")), _excl(top).read_text()
        assert _excl(top).read_text().count(START_LOCAL) == 1
        lines: str = "/sub/pm/\n/sub/AGENTS.md\n/sub/CLAUDE.md\n/sub/**/_dry/\n"
        assert lines in block("sub/")  # the helper itself
        for rel in ("sub/pm/f", "sub/AGENTS.md", "sub/CLAUDE.md", "sub/_dry/f",
                    "sub/x/_dry/f"):
            assert _ignored(top, rel), rel
        for rel in ("pm/f", "sub/x/pm/f", "_dry/f", "AGENTS.md", "sub/x/CLAUDE.md"):
            assert not _ignored(top, rel), rel
        assert _g(top, "status", "--porcelain") == "", "not excluded in sub/"
        before: bytes = _excl(top).read_bytes()  # sync --write: the same bytes
        code, out = run(kit_sync.cmd_sync, sub, True, False)
        assert code == 0 and _excl(top).read_bytes() == before, out


# R9 (c), addendum v2: a file with the first build's unanchored block ends with
# exactly one anchored block, the text outside the markers byte-equal (init and
# sync --write)
def test_local_exclude_block_unanchored_rewritten() -> None:
    above: str = "# mine\nmy/\n\n"
    below: str = "\nbelow/\nno-newline-at-end"
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        (root / "a").mkdir()
        repo: Path = _git_repo(root / "a")
        _excl(repo).write_text(above + LEGACY_BLOCK + below)
        assert (
            runk(kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local")[0]
            == 0
        )
        assert _excl(repo).read_text() == above + BLOCK + below, _excl(repo).read_text()
        (root / "b").mkdir()
        repo = _git_repo(root / "b")
        assert (
            runk(kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local")[0]
            == 0
        )
        _excl(repo).write_text(above + LEGACY_BLOCK + below)
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        assert code == 0 and "wrote .git/info/exclude" in out, out
        text: str = _excl(repo).read_text()
        assert text == above + BLOCK + below, text
        assert text.count(START_LOCAL) == 1 and "\n_dry/\n" not in text, text


# R9, I5e: in a linked worktree the file written is the main checkout's
# .git/info/exclude (pattern test_gitignore_keeps_team_reports_tracked: real git)
def test_local_worktree_writes_main_exclude() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        main: Path = _git_repo(root)
        (main / "README.md").write_text("x\n")
        _g(main, "add", "README.md")
        _g(main, "commit", "-q", "-m", "c")
        wt: Path = root / "wt"
        _g(main, "worktree", "add", "-q", "-b", "wtb", str(wt))
        assert (wt / ".git").is_file()
        code, out = runk(kit_setup.cmd_init, wt, ["paper"], "full", "user", pm="local")
        assert code == 0, out
        text: str = _excl(main).read_text()
        assert text.endswith(BLOCK) and text.count(START_LOCAL) == 1, text
        assert ".git/info/exclude" in _created_line(out), out
        assert _g(wt, "status", "--porcelain") == "", "not excluded in the worktree"
        _excl(main).write_text(text.replace(BLOCK, OLD_BLOCK))
        code, out = run(kit_sync.cmd_sync, wt, True, False)  # file outside repo_dir
        assert code == 0, out
        assert "wrote .git/info/exclude" in out, out
        assert _excl(main).read_text() == text, _excl(main).read_text()


# R10, I5i: no git binary / not a git repo: no exclude file, the line, the
# config written, exit 0
def test_local_init_without_git() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        (root / "plain").mkdir()
        repo: Path = setup(root / "plain")  # not a git repo
        code, out = runk(
            kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local"
        )
        assert code == 0 and NO_GIT in out, out
        assert (repo / "pm/config.json").read_text() == CONFIG_LOCAL
        assert not (repo / ".git").exists()
        (root / "nobin").mkdir()
        (root / "bin").mkdir()
        repo = _git_repo(root / "bin")  # a repo, but git cannot run
        old: str = _excl_text(repo)
        with _path(str(root / "nobin")):
            code, out = runk(
                kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local"
            )
        assert code == 0 and NO_GIT in out, out
        assert (repo / "pm/config.json").read_text() == CONFIG_LOCAL
        assert _excl_text(repo) == old, "the exclude file was written"
        line: str = _created_line(out)
        assert "pm/config.json" in line and ".git/info/exclude" not in line, line
        assert ".gitignore" not in line and ".gitattributes" not in line, line


# R10, I5e: the same for sync --write
def test_local_sync_write_without_git() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        (root / "plain").mkdir()
        repo: Path = setup(root / "plain")
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        code, out = runk(kit_sync.cmd_sync, repo, True, False, pm="local")
        assert code == 0 and NO_GIT in out and "wrote pm/config.json" in out, out
        assert (repo / "pm/config.json").read_text() == CONFIG_LOCAL
        assert not (repo / ".git").exists()
        (root / "nobin").mkdir()
        (root / "bin").mkdir()
        repo = _git_repo(root / "bin")
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        old: str = _excl_text(repo)
        with _path(str(root / "nobin")):
            code, out = runk(kit_sync.cmd_sync, repo, True, False, pm="local")
        assert code == 0 and NO_GIT in out and "wrote pm/config.json" in out, out
        assert _config_but_trail(repo) == CONFIG_LOCAL  # the init above had git
        assert _excl_text(repo) == old, "the exclude file was written"


# R11, I5d: sync without --write writes nothing, names the config and the
# exclude file, never `== .gitignore ==` or `== .gitattributes ==`
def test_local_sync_dry_run() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _git_repo(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        old: str = "# >>> research-kit\nOLD\n# <<< research-kit\n"
        (repo / ".gitignore").write_text(old)
        (repo / ".gitattributes").write_text(old)  # tracked: both headings
        assert "== .gitignore ==" in run(kit_sync.cmd_sync, repo, False, False)[1]
        before: dict[str, bytes | None] = _tree(repo)
        excl: bytes = _excl(repo).read_bytes()
        code, out = runk(kit_sync.cmd_sync, repo, False, False, pm="local")
        assert code == 0, out
        assert any(ln.startswith("== pm/config.json ==") for ln in out.splitlines())
        want: str = "== .git/info/exclude == research-kit block added/refreshed"
        assert want in out, out
        assert "== .gitignore ==" not in out, out
        assert "== .gitattributes ==" not in out, out
        assert "dry run" in out, out
        assert _tree(repo) == before and _config_but_trail(repo) == CONFIG_TRACKED
        assert _excl(repo).read_bytes() == excl, "a dry run wrote the exclude file"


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


def _multi_repo(root: Path, *rels: str) -> tuple[Path, list[Path]]:
    """One git repo `root/top` and the kit folders `rels` in it (top-level folder
    = "" -> the repo root itself); (repo, folders)."""
    kit_files.TEMPLATE_DIR = fake_template(root)
    top: Path = root / "top"
    dirs: list[Path] = [top / rel for rel in rels]
    for folder in dirs:
        folder.mkdir(parents=True, exist_ok=True)
    _g(top, "init", "-q")
    return top, dirs


def _init_local(folder: Path) -> None:
    code, out = runk(kit_setup.cmd_init, folder, ["paper"], "full", "user", pm="local")
    assert code == 0, out


def _block_text(text: str, start: str) -> str:
    """The block that starts with the exact line `start` ('' when none)."""
    m: re.Match[str] | None = re.search(
        rf"^{re.escape(start)}$.*?^{re.escape(kit_files.GI_END)}$\n?", text, re.M | re.S
    )
    return m.group(0) if m else ""


# D-78 (crit1 N1): one block per kit folder: two kit folders of one git repo
def test_local_two_kit_folders_two_blocks() -> None:
    with tempfile.TemporaryDirectory() as d:
        top, (inner, two) = _multi_repo(Path(d), "inner", "sub/two")
        _init_local(inner)
        _init_local(two)
        text: str = _excl(top).read_text()
        assert block("inner/") in text and block("sub/two/") in text, text
        assert f"{START_LOCAL} inner/\n" in text, text
        assert f"{START_LOCAL} sub/two/\n" in text, text
        assert text.count(kit_files.GI_END) == 2 and text.count(START_LOCAL) == 2, text
        listed: list[str] = _g(top, "status", "--porcelain").splitlines()
        for under in ("inner/pm", "inner/AGENTS.md", "sub/two/pm"):
            assert not [ln for ln in listed if under in ln], (under, listed)
        assert _ignored(top, "inner/pm/f") and _ignored(top, "sub/two/AGENTS.md")
        assert not _ignored(top, "pm/f") and not _ignored(top, "sub/pm/f")


# D-78: a kit at the git root and a kit in sub/: the root block keeps today's
# start line, the sub block carries its prefix; either init order
def test_local_root_kit_and_sub_kit_two_blocks() -> None:
    for first_root in (True, False):
        with tempfile.TemporaryDirectory() as d:
            top, (root_kit, sub) = _multi_repo(Path(d), "", "sub")
            for folder in ((root_kit, sub) if first_root else (sub, root_kit)):
                _init_local(folder)
            text: str = _excl(top).read_text()
            assert START_LOCAL in text.splitlines(), (first_root, text)  # root
            assert f"{START_LOCAL} sub/" in text.splitlines(), (first_root, text)
            assert block() in text and block("sub/") in text, (first_root, text)
            assert text.count(kit_files.GI_END) == 2, (first_root, text)
            assert _g(top, "status", "--porcelain") == "", first_root


# D-78: a rerun (sync --pm local --write) in one folder neither duplicates its
# block nor touches the other folder's block (byte-equal, also a changed one)
def test_local_rerun_leaves_other_block() -> None:
    with tempfile.TemporaryDirectory() as d:
        top, (inner, two) = _multi_repo(Path(d), "inner", "sub/two")
        _init_local(inner)
        _init_local(two)
        done: bytes = _excl(top).read_bytes()
        code, out = runk(kit_sync.cmd_sync, inner, True, False, pm="local")
        assert code == 0 and _excl(top).read_bytes() == done, out
        s_inner: str = f"{START_LOCAL} inner/"
        s_two: str = f"{START_LOCAL} sub/two/"
        text: str = done.decode()
        stale: str = text.replace(
            _block_text(text, s_inner), f"{s_inner}\nOLD\n{kit_files.GI_END}\n"
        ).replace(_block_text(text, s_two), f"{s_two}\nOLD\n{kit_files.GI_END}\n")
        _excl(top).write_text(stale)
        code, out = runk(kit_sync.cmd_sync, inner, True, False, pm="local")
        assert code == 0 and "wrote .git/info/exclude" in out, out
        now: str = _excl(top).read_text()
        assert _block_text(now, s_inner) == block("inner/"), now  # refreshed
        assert _block_text(now, s_two) == f"{s_two}\nOLD\n{kit_files.GI_END}\n", now
        assert now.count(s_inner) == 1 and now.count(s_two) == 1, now
        assert now.count(kit_files.GI_END) == 2, now


# D-78: switch back to tracked in one folder (today: config tracked, the 0.2.5
# blocks, the exclude file byte-equal, the note): the other block is untouched
def test_local_switch_back_leaves_other_block() -> None:
    with tempfile.TemporaryDirectory() as d:
        top, (inner, two) = _multi_repo(Path(d), "inner", "sub/two")
        _init_local(inner)
        _init_local(two)
        done: bytes = _excl(top).read_bytes()
        code, out = runk(kit_sync.cmd_sync, two, True, False, pm="tracked")
        assert code == 0 and NOTE_EXCLUDE in out, out
        assert _config_but_trail(two) == CONFIG_TRACKED
        assert _config_but_trail(inner) == CONFIG_LOCAL
        assert _excl(top).read_bytes() == done, "the exclude file was changed"
        mine: str = _block_text(done.decode(), f"{START_LOCAL} inner/")
        assert mine == block("inner/"), done.decode()  # inner's block exists


# R14, I1: a rewrite of pm/config.json keeps every other key and its value
def test_local_config_rewrite_keeps_other_keys() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        cfg: Path = repo / "pm/config.json"
        for text in (
            '{"x": 1, "pm": "tracked"}', '{"x": 1}', '{"pm": "tracked", "y": [1, 2]}'
        ):
            cfg.write_text(text)
            want: str = json.dumps({**json.loads(text), "pm": "local"}, indent=2)
            code, out = runk(kit_sync.cmd_sync, repo, True, False, pm="local")
            assert code == 0, (text, out)
            assert cfg.read_text() == want + "\n", (text, cfg.read_text())
        cfg.write_text('{"x": 1, "pm": "local"}')  # back to tracked, x kept
        code, out = runk(kit_sync.cmd_sync, repo, True, False, pm="tracked")
        assert code == 0, out
        want = json.dumps({"x": 1, "pm": "tracked"}, indent=2) + "\n"
        assert cfg.read_text() == want, cfg.read_text()


# I5g, Q2: sync in a local repo finds a research-kit block in .gitignore or
# .gitattributes: prints the note (dry run and write), removes nothing, and a
# note alone is no write
def test_local_sync_notes_existing_blocks() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _git_repo(Path(d))
        assert (
            runk(kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local")[0]
            == 0
        )
        gi: Path = repo / ".gitignore"
        ga: Path = repo / ".gitattributes"
        gi.write_text("mine/\n")
        ga.write_text("*.png binary\n")
        code, out = run(kit_sync.cmd_sync, repo, False, False)
        assert code == 0 and "holds a research-kit block" not in out, out
        gi.write_text(kit_files.gitignore_text("mine/\n"))
        ga.write_text(
            f"{kit_files.GI_START}\npm/ledger.jsonl merge=union\n{kit_files.GI_END}\n"
        )
        _g(repo, "add", ".gitignore", ".gitattributes")  # R25 (T-82): git tracks both
        before: dict[str, bytes | None] = _tree(repo)
        excl: bytes = _excl(repo).read_bytes()
        for write in (False, True):
            code, out = run(kit_sync.cmd_sync, repo, write, False)
            assert code == 0, out
            for f in (".gitignore", ".gitattributes"):
                note: str = f"note: {f} holds a research-kit block; remove it by hand"
                assert note in out, (write, out)
            assert "wrote " not in out, out
            assert "== .gitignore ==" not in out, out
            assert _tree(repo) == before, write
            assert _excl(repo).read_bytes() == excl, write


# crit1 m3, m4: a bad `pm` value from Python is refused, writing nothing; a
# non-ASCII value of another key is written as it is
def test_local_pm_value_checked_and_utf8_kept() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "light", "user")[0] == 0
        before: dict[str, bytes | None] = _tree(repo)
        assert runk(kit_sync.cmd_sync, repo, True, False, pm="bogus")[0] == 1
        assert (
            runk(kit_setup.cmd_init, repo, ["paper"], "light", "user", pm="bogus")[0]
            == 1
        )
        assert _tree(repo) == before
        cfg: Path = repo / "pm/config.json"
        cfg.write_text('{"name": "Zoë", "pm": "tracked"}', encoding="utf-8")
        assert runk(kit_sync.cmd_sync, repo, True, False, pm="local")[0] == 0
        assert "Zoë" in cfg.read_text(encoding="utf-8")


# Q1 (D-69): add-kind and upgrade in a local repo refresh the exclude block
def test_local_add_kind_upgrade_refresh_exclude() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _git_repo(Path(d))
        assert (
            runk(kit_setup.cmd_init, repo, ["paper"], "light", "user", pm="local")[0]
            == 0
        )
        for fn, args in (
            (kit_setup.cmd_add_kind, "software"),
            (kit_setup.cmd_upgrade, None),
        ):
            _excl(repo).write_text(OLD_BLOCK)
            code, out = run(fn, repo, *([args] if args else []))
            assert code == 0, out
            assert _excl(repo).read_text() == BLOCK, (fn.__name__, _excl(repo))
            assert not (repo / ".gitignore").exists(), fn.__name__


# ---- debt batch (S-4, design-debt-batch R1, R2, R7, R10, R22 to R25; T-82) ----
# Red first, except R1, R2 and R7 (jr1 writes those texts in parallel).

REPO_ROOT: Path = stand.REPO  # the repo that holds README.md
PLUGIN_ROOT: Path = stand.PLUGIN  # 0.3.3 W1 (D-457)


def test_shipped_add_examples_carry_desc() -> None:
    """DB-106 (D-162): every example `rk add <type> "<title>" ...` or
    `rk supersede ...` in the shipped rule texts shows --desc."""
    # W5: the skill texts moved into the guides (the skills are stubs)
    files: list[Path] = [
        *REAL_TEMPLATE.glob("*.md"), *REAL_TEMPLATE.glob("kinds/*.md"),
        *sorted((REAL_TEMPLATE.parent / "guides").glob("*.md")),
    ]
    call: re.Pattern[str] = re.compile(
        r"`[^`\n]*\brk(?:\.py\")? (?:add (?:task|decision|debt|deferred|fetch|handoff"
        r"|stage) \"?[<\w]|supersede )[^`\n]*`"
    )
    # crit3 m2: its rows too; the command reference left README.md for this page
    readme: Path = REPO_ROOT / "guide" / "ledger-and-viewer.md"
    # T-502: an event takes no --desc (D-641); a row may go on after a backslash
    row: re.Pattern[str] = re.compile(
        r"^rk (?:add (?!event )\S+ \S+|supersede )(?:.*\\\n)*.*$", re.M
    )
    guides: list[Path] = sorted(REPO_ROOT.glob("guide/*.md"))  # every guide page
    found: list[tuple[str, str]] = [
        (f.name, m.group(0))
        for f in [*files, REPO_ROOT / "README.md", *guides]
        for m in call.finditer(f.read_text())
    ] + [(readme.name, m.group(0)) for m in row.finditer(readme.read_text())]
    assert any(s.startswith("rk add stage ") for _, s in found)  # the rows are seen
    bad: list[str] = [
        f"{name}: {s[:70]}"
        for name, s in found
        if "--desc" not in s and "--imported" not in s
    ]
    assert not bad, bad
    # T-502 (D-636): a copied decision line is refused without these two
    bare: list[str] = [
        f"{name}: {s[:70]}"
        for name, s in found
        if re.search(r"add decision|supersede ", s)
        and not ("--then" in s and "--because" in s)
    ]
    assert not bare, bare
    # copied without the quotes, `--then nothing:already so` is refused
    unquoted: list[str] = [
        f.name for f in [*files, REPO_ROOT / "README.md", *guides]
        if "--then <what" in f.read_text(encoding="utf-8")
    ]  # fmt: skip
    assert not unquoted, unquoted


def _shown_commands(text: str) -> list[str]:
    """What a page prints as code, each on one line: its `spans`, also one that goes
    on in the next line, and the lines of its fenced blocks (a backslash joins two)."""
    out: list[str] = []
    for k, part in enumerate(re.split(r"^\s*```.*$", text, flags=re.M)):
        if k % 2:
            out += part.replace("\\\n", " ").splitlines()
        else:  # paragraph by paragraph: a stray backtick spoils one, not the page
            for para in re.split(r"\n\s*\n", part):
                out += re.findall(r"`([^`]+)`", para)
    return [" ".join(s.split()) for s in out]


def test_shipped_stage_commands_carry_their_options() -> None:
    """T-523: a printed line that opens or closes a stage shows the options rk refuses
    it without (T-508). `rk stage-open` or `add stage --open`, without a stage or a
    title, only names the command."""
    files: list[Path] = [
        *REAL_TEMPLATE.rglob("*.md"),
        *(REAL_TEMPLATE.parent / "guides").glob("*.md"),
        *REPO_ROOT.glob("guide/*.md"), REPO_ROOT / "README.md",
        *(PLUGIN_ROOT / "skills").rglob("*.md"),
    ]  # fmt: skip
    shown: list[tuple[str, str]] = [
        (f"{f.parent.name}/{f.name}", s)
        for f in sorted(files)
        for s in _shown_commands(f.read_text(encoding="utf-8"))
    ]
    # `stage-close S-n` without rk: the ledger guide on a stage that is closed already
    needs: dict[str, tuple[str, ...]] = {
        r"\bstage-open S-|\badd stage [^-].*--open\b": (
            "--why ", "--why-by ", "--from "
        ),
        r"\brk stage-close S-": ("--sign-off ",),
    }  # fmt: skip
    for form, options in needs.items():
        found: list[tuple[str, str]] = [x for x in shown if re.search(form, x[1])]
        assert found, f"no text shows {form}"
        bad: list[str] = [
            f"{name}: {s[:70]}" for name, s in found if any(o not in s for o in options)
        ]
        assert not bad, bad


def test_event_is_the_entry_type_not_a_ledger_line() -> None:
    """D-641: "event" names the entry type; a line of ledger.jsonl is a "line"."""
    texts: list[Path] = [
        REAL_TEMPLATE / "AGENTS.md",
        *sorted((REAL_TEMPLATE.parent / "guides").glob("*.md")),
        *sorted(REPO_ROOT.glob("guide/*.md")),
    ]
    old: re.Pattern[str] = re.compile(
        r"ledger\s+event|new events|newest events|recent events|entries' events"
        r"|an event also stores"
    )
    bad: list[str] = [f"{f.name}: {m.group(0)}" for f in texts
                      for m in old.finditer(f.read_text(encoding="utf-8"))]
    assert not bad, bad


# (T-105, DB-70) the stamps are read from line 1, not named by a date
def test_template_stamps() -> None:
    """The core and the software kind have the stamp form, and the kind's stamp is not
    newer than the core's (a kind file moves only when it changes)."""
    form: str = r"(\d{4}-\d{2}-\d{2}[a-z]) -->"
    first: list[str] = [
        (REAL_TEMPLATE / f).read_text(encoding="utf-8").splitlines()[0]
        for f in ("AGENTS.md", "kinds/software.md")
    ]
    core: re.Match[str] | None = re.fullmatch(rf"<!-- research-kit: {form}", first[0])
    kind: re.Match[str] | None = re.fullmatch(
        rf"<!-- research-kit-kind software: {form}", first[1]
    )
    assert core is not None and kind is not None, first
    assert kind.group(1) <= core.group(1), first


# arch1-r6 R19: the flag-by-flag reference is not in the template, so every command it
# names must be one `rk --help` lists, and every guide one that `rk guide` prints
def test_template_names_only_what_exists() -> None:
    text: str = (REAL_TEMPLATE / "AGENTS.md").read_text(encoding="utf-8")
    m: re.Match[str] | None = re.search(r"\{([a-z,-]+)\}", _rk_cli("--help").stdout)
    assert m is not None
    named: set[str] = set(re.findall(r"`rk ([a-z][a-z-]*)", text))
    assert named and not named - set(m.group(1).split(",")), sorted(named)
    # the table of section 2 names the topics alone, in its last column
    rows: list[str] = re.findall(r"(?m)^\| .* \|(.*)\|$", text)
    topics: set[str] = {x for r in rows for x in re.findall(r"`([a-z][a-z-]*)`", r)}
    topics |= set(re.findall(r"`rk guide ([a-z][a-z-]*)", text))
    files: set[str] = {p.stem for p in (REAL_TEMPLATE.parent / "guides").glob("*.md")}
    assert len(topics) > 8 and not topics - files, sorted(topics - files)


# R10 (I6): `rk sync <worktree>` where the worktree has no pm/ (a local-only repo's
# linked worktree) reads the main checkout's config: local, no `.gitignore` block
def test_sync_in_worktree_without_pm_is_local() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        main: Path = _git_repo(root)
        assert (
            runk(kit_setup.cmd_init, main, ["paper"], "full", "user", pm="local")[0]
            == 0
        )
        wt: Path = root / "wt"  # the ledger's linked worktree: a .git file, no pm/
        (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
        wt.mkdir()
        (wt / ".git").write_text(f"gitdir: {main.resolve()}/.git/worktrees/wt\n")
        (wt / "AGENTS.md").write_text((main / "AGENTS.md").read_text())  # tracked
        before: dict[str, bytes | None] = _tree(wt)
        code, out = run(kit_sync.cmd_sync, wt, False, False)
        assert code == 0, out
        assert "== .gitignore ==" not in out, out
        assert "== .gitattributes ==" not in out, out
        assert _tree(wt) == before, "a dry run wrote something"


# R22 (I7): `--pm tracked` given on the command line wins over a pm/config.json
# that says local; `--pm local` keeps it; without the flag the file decides
def test_init_pm_flag_wins_over_config() -> None:
    def fresh(name: str, root: Path) -> Path:
        (root / name).mkdir()
        repo: Path = setup(root / name)
        (repo / "pm").mkdir()
        (repo / "pm/config.json").write_text(CONFIG_LOCAL)
        return repo

    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = fresh("flag-tracked", root)
        code, out = runk(
            kit_setup.cmd_init, repo, ["paper"], "light", "user", pm="tracked"
        )
        assert code == 0, out
        got: str = (repo / "pm/config.json").read_text()
        assert got == CONFIG_TRACKED, (got, out)
        assert (repo / ".gitignore").read_text() == kit_files.gitignore_text(""), out
        assert (repo / ".gitattributes").exists(), out
        repo = fresh("flag-local", root)
        code, out = runk(
            kit_setup.cmd_init, repo, ["paper"], "light", "user", pm="local"
        )
        assert code == 0, out
        assert (repo / "pm/config.json").read_text() == CONFIG_LOCAL
        assert not (repo / ".gitignore").exists()
        repo = fresh("no-flag", root)
        code, out = run(kit_setup.cmd_init, repo, ["paper"], "light", "user")
        assert code == 0, out
        assert (repo / "pm/config.json").read_text() == CONFIG_LOCAL  # file decides
        for name in (".gitignore", ".gitattributes"):
            assert not (repo / name).exists(), name


# R22: the same on the command line (real template); the flag has no default
def test_init_cli_pm_flag_wins_over_config() -> None:
    def cli(repo: Path, *flag: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-I", str(RK_PY), "init", str(repo), "--kinds", "paper",
             "--mode", "light", *flag],
            capture_output=True, text=True,
        )  # fmt: skip

    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        for name, flag, want in (
            ("tracked", ("--pm", "tracked"), CONFIG_TRACKED),
            ("local", ("--pm", "local"), CONFIG_LOCAL),
            ("none", (), CONFIG_LOCAL),
        ):
            repo: Path = root / name
            (repo / "pm").mkdir(parents=True)
            (repo / "pm/config.json").write_text(CONFIG_LOCAL)
            r: subprocess.CompletedProcess[str] = cli(repo, *flag)
            assert r.returncode == 0, (name, r.stdout, r.stderr)
            assert (repo / "pm/config.json").read_text() == want, (name, r.stdout)
            assert (repo / ".gitignore").exists() == (name == "tracked"), name
        assert "--pm {local,tracked}" in subprocess.run(
            [sys.executable, "-I", str(RK_PY), "init", "--help"],
            capture_output=True, text=True,
        ).stdout


# R23: pm/config.json and git's exclude file are read and written as UTF-8 under
# any locale: LC_ALL=C with the interpreter's UTF-8 mode off (-X utf8=0)
def test_local_utf8_under_c_locale() -> None:
    env: dict[str, str] = {**os.environ, "LC_ALL": "C", "LANG": "C"}
    env.pop("LC_CTYPE", None)
    base: list[str] = [sys.executable, "-I", "-X", "utf8=0"]
    probe: subprocess.CompletedProcess[str] = subprocess.run(
        [*base, "-c", "import locale; print(locale.getpreferredencoding(False))"],
        env=env, capture_output=True, text=True,
    )
    if "UTF" in probe.stdout.upper():
        return  # the locale cannot be forced to a non-UTF-8 encoding here
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d) / "repo"  # the real template: the subprocess uses it
        repo.mkdir()
        kit_files.TEMPLATE_DIR = REAL_TEMPLATE
        _g(repo, "init", "-q")
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        cfg: Path = repo / "pm/config.json"
        cfg.write_bytes('{"pm": "tracked", "note": "café"}\n'.encode("utf-8"))
        with _excl(repo).open("ab") as fh:
            fh.write("# café\n".encode("utf-8"))
        old: bytes = _excl(repo).read_bytes()
        r: subprocess.CompletedProcess[str] = subprocess.run(
            [*base, str(RK_PY), "sync", str(repo), "--pm", "local", "--write"],
            env=env, capture_output=True, text=True,
        )
        assert r.returncode == 0, (r.stdout, r.stderr[-400:])
        got: dict[str, object] = json.loads(cfg.read_bytes().decode("utf-8"))
        assert got.pop("trail_since", None), got  # the hook's install (T-498)
        assert got == {"pm": "local", "note": "café"}, got
        new: bytes = _excl(repo).read_bytes()
        assert new.startswith(old) and new.endswith(BLOCK.encode("utf-8")), new
        r = subprocess.run(
            [*base, str(RK_PY), "doctor", "--repo", str(repo)],
            env=env, capture_output=True, text=True,
        )
        assert r.stdout.startswith("pm: local only"), (r.stdout, r.stderr[-400:])


def test_a_character_the_output_cannot_show_ends_no_command() -> None:  # T-929
    """rk add had written its entry before the print failed, so it was run twice. The
    code of the character stands for it, a "?" would be taken for the text. On Windows,
    and for a hook, rk always writes UTF-8, which can show the character."""
    code: str = "utf-8" if stand.WINDOWS else "latin-1"
    shown: str = "\U0001f600" if stand.WINDOWS else r"\U0001f600"
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d) / "repo"
        (repo / "pm").mkdir(parents=True)
        (repo / "pm/ledger.jsonl").write_text("")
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


# R24 (real git): `\`, `*`, `?` and `[` of the kit folder's prefix are escaped in
# the block's lines; the start marker keeps the raw prefix
def test_local_exclude_block_escapes_prefix() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        names: tuple[str, ...] = ("a[b]*", "c?d", "e\\f")
        escaped: tuple[str, ...] = ("a\\[b\\]\\*", "c\\?d", "e\\\\f")
        rows: tuple[tuple[str, bool], ...] = (
            ("a[b]*/pm/f", True), ("ab/pm/f", False), ("a[b]*/x/_dry/f", True),
            ("c?d/pm/f", True), ("cxd/pm/f", False),
            ("e\\f/pm/f", True), ("ef/pm/f", False),
        )
        if stand.WINDOWS:
            print("left out: * ? and \\ in a prefix: no Windows file name holds them")
            names, escaped = ("a[b]",), ("a\\[b\\]",)
            rows = (("a[b]/pm/f", True), ("ab/pm/f", False), ("a[b]/x/_dry/f", True))
        top, dirs = _multi_repo(root, *names)
        for folder in dirs:
            _init_local(folder)
        text: str = _excl(top).read_text()
        for name, esc in zip(names, escaped):
            assert f"{START_LOCAL} {name}/\n" in text, (name, text)  # raw prefix
            assert f"/{esc}/pm/\n" in text and f"/{esc}/**/_dry/\n" in text, text
        for rel, want in rows:
            assert _ignored(top, rel) == want, (rel, want, text)
        assert _g(top, "status", "--porcelain") == "", "not excluded"


# R25: in a local repo, sync notes a research-kit block of .gitignore or
# .gitattributes only when git tracks the file
def test_local_sync_note_only_for_tracked_files() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = _git_repo(Path(d))
        assert (
            runk(kit_setup.cmd_init, repo, ["paper"], "full", "user", pm="local")[0]
            == 0
        )
        gi: Path = repo / ".gitignore"
        ga: Path = repo / ".gitattributes"
        gi.write_text(kit_files.gitignore_text("mine/\n"))
        ga.write_text(
            f"{kit_files.GI_START}\npm/ledger.jsonl merge=union\n{kit_files.GI_END}\n"
        )
        for write in (False, True):  # untracked: the user's own, no note
            code, out = run(kit_sync.cmd_sync, repo, write, False)
            assert code == 0 and "holds a research-kit block" not in out, out
        _g(repo, "add", ".gitignore")  # only one of the two is tracked
        code, out = run(kit_sync.cmd_sync, repo, False, False)
        assert code == 0, out
        assert "note: .gitignore holds a research-kit block; remove it by hand" in out
        assert "note: .gitattributes holds" not in out, out
        _g(repo, "add", ".gitattributes")
        code, out = run(kit_sync.cmd_sync, repo, False, False)
        assert "note: .gitattributes holds a research-kit block; remove it" in out, out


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


def test_windows_text_io_and_stdio() -> None:
    """Simulated Windows: files are written UTF-8 with \\n; a cp1252 pipe on
    stdin/stdout becomes UTF-8 (a title with an arrow would not encode) and gets \\n;
    off Windows the streams keep their encoding."""
    led: ModuleType = rk.ledger.constants
    with tempfile.TemporaryDirectory() as d:
        f: Path = Path(d) / "x.md"
        kit_files.write(f, "a\nü →\n")
        assert f.read_bytes() == "a\nü →\n".encode("utf-8"), f.read_bytes()
        assert kit_files.read(f) == "a\nü →\n"
    saved: tuple[TextIO, TextIO, TextIO] = (sys.stdin, sys.stdout, sys.stderr)
    old: bool = led.WINDOWS
    try:
        for windows in (True, False):
            led.WINDOWS = windows
            out: io.BytesIO = io.BytesIO()
            sys.stdout = io.TextIOWrapper(out, encoding="cp1252", newline="\r\n")
            sys.stdin = io.TextIOWrapper(
                io.BytesIO("T-1 →\r\n".encode() + b"\xe9"), "cp1252"
            )
            sys.stderr = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
            rk._fit_stdio()
            if windows:  # the last byte, no UTF-8, stays one that brief-check refuses
                assert sys.stdin.read() == "T-1 →\n\udce9"
                print("T-1 → ü")
                sys.stdout.flush()
                assert out.getvalue() == "T-1 → ü\n".encode("utf-8"), out.getvalue()
            else:
                assert sys.stdout.encoding == "cp1252" == sys.stdin.encoding
    finally:
        led.WINDOWS = old
        sys.stdin, sys.stdout, sys.stderr = saved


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
        assert b"\r" not in (repo / "pm" / "ledger.jsonl").read_bytes()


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


def is_delete(h: ModuleType, cmd: str, powershell: bool = False) -> bool:
    """The delete guard refuses `cmd` as a delete."""
    return judged(h, cmd, powershell)[0] == "deny"


def test_teammate_guard_passes_a_plain_sleep() -> None:  # DB-276
    """`sleep` with one plain number passes the teammate-line guard (no decision);
    any other form of it, or a line with a write around it, is still refused."""
    h: ModuleType = _hook_module()
    with tempfile.TemporaryDirectory() as d:
        repo: str = os.path.realpath(d)
        for ok in ("sleep 5", "sleep 0.5", "sleep 30 | tail -1"):
            assert h.hook.guard.team.why(ok, repo, repo) == "", ok
        for bad in ("sleep", "sleep 5s", "sleep 1 2", "sleep -1", "sleep .5",
                    "sleep 1e3", "sleep $x", "sleep 5 > out.txt", "sleep 5; rm a",
                    "sleep $(cat n)", "sleep infinity"):
            assert h.hook.guard.team.why(bad, repo, repo), bad


def test_hook_windows_bash_rules() -> None:
    """Simulated Windows (the hook's Python runs natively there): a Bash command with
    py -3, cmd /c del or Remove-Item is denied; on macOS/Linux the same text is judged
    as by the bash version (not denied)."""
    h: ModuleType = _hook_module()
    cases: list[str] = [
        'py -3 -c "import shutil; shutil.rmtree(1)"', "cmd //c del x",
        'pwsh -c "Remove-Item x"', "Remove-Item x",
        # crit1 N2: a heredoc into powershell / cmd is code they run
        "powershell -Command - <<'EOF'\nRemove-Item x\nEOF",
        "cmd <<'EOF'\ndel /q x\nEOF",
    ]
    for windows in (True, False):
        h.hook.constants.WINDOWS = windows
        got: list[bool] = [is_delete(h, c) for c in cases]
        assert got == [windows] * len(cases), (windows, got)
    # D-270 (R9 withdrawn, DB-100 m2 open): on Windows a heredoc body is read with
    # bash quoting whoever reads it, so a PowerShell body bash cannot read is unread
    # (the lead is asked, an agent denied): a ceiling
    h.hook.constants.WINDOWS = True
    assert is_delete(
        h, "cat <<'EOF' | pwsh -Command -\nRemove-Item x\nEOF"
    )
    # keep-asserts (T-267 rounds 1 and 2): a body a shell may run denies, as at 6db75ea
    comment: str = "echo \\<#\nrm -rf y\n#>"
    tick: str = 'echo "a`rm -rf x`b"'
    quote: str = 'echo \\"; rm -rf x; echo \\"'
    shell_first: list[tuple[str, str, str]] = [
        ("bash <<'EOF' | pwsh -Command -", comment, ""),
        ("cat <<'EOF' | bash | pwsh -Command -", comment, ""),
        ("cat <<'EOF' | sh | powershell -Command Get-Date", comment, ""),
        ("bash <<'EOF' | pwsh -Command -", tick, ""),
        ("cat <<'EOF' | bash | pwsh -Command -", tick, ""),
        ("cat <<'EOF' | sh | powershell -Command -", tick, ""),
        ("bash <<'EOF' | pwsh -Command -", quote, ""),
        ("sh <<'EOF' | powershell -c \"$input\"", quote, ""),
        ("cat <<'EOF' | bash | pwsh -Command -", quote, ""),
        # round 2: crit1 N2, blind6 B1, arch1 B4
        ("cat <<'EOF' | tee x.sh | pwsh -Command -", comment, "\nbash x.sh"),
        ("cat <<'EOF' > x.sh | pwsh -Command -", comment, "\nbash x.sh"),
        ("cat <<'EOF' | pwsh -c '$input | bash'", tick, ""),
        ("cat <<'EOF' | tee >(bash) | pwsh -Command -", tick, ""),
        ("pwsh -Command bash <<'EOF'", tick, ""),
        ("cat <<'EOF' | pwsh -Command bash", tick, ""),
        ("tee x.sh <<'EOF' | pwsh -Command -", quote, "\nbash x.sh"),
        ("cat <<'EOF' | tee x.sh | pwsh -Command -", quote, ""),
        ("cat <<'EOF' | tee x.sh | pwsh -Command -", quote, "\nbash x.sh"),
        ("cat <<'EOF' > x.sh | pwsh -Command -", quote, "\nbash x.sh"),
        ("cat <<'EOF' | tee >(bash) | pwsh -Command -", quote, ""),
        ("cat <<'EOF' | pwsh -Command - | bash", quote, ""),
    ]
    missed: list[tuple[str, tuple[str, str]]] = [
        (c, judged(h, c)) for c in (
            f"{head}\n{body}\nEOF{tail}" for head, body, tail in shell_first
        ) if not is_delete(h, c)
    ]
    assert not missed, missed
    # crit1's fourth probe: a body with a stray quote; since T-419 (D-551) the guard
    # reads it with the quote closed, finds the rm and denies (6db75ea: unread, the
    # lead asked; bf9fd89 read it as PowerShell and passed it)
    unread: str = "bash <<'EOF' | pwsh -Command -\necho \"x`rm -rf y`\"\"\nEOF"
    assert judged(h, unread)[0] == "deny", (
        judged(h, unread)
    )
    ps_cases: list[str] = [
        "powershell -Command - <<'EOF'\nWrite-Host \"a`\"b\"\nEOF",
        "cat <<'EOF' | pwsh -Command -\nWrite-Host \"a`\"b\"\nEOF",
    ]
    for windows in (True, False):
        h.hook.constants.WINDOWS = windows
        kinds: list[str] = [judged(h, c)[0] for c in ps_cases]
        assert kinds == ["unread" if windows else ""] * len(ps_cases), (windows, kinds)
    h.hook.constants.WINDOWS = False
    assert is_delete(h, "rm -rf x") and not is_delete(
        h, "ls -la"
    )
    assert h.hook.base.guarded_file("C:\\proj\\pat\\r\\PM\\Ledger.JSONL") == "ledger"
    assert h.hook.base.guarded_file("C:/r\\pm\\stages\\03b/LEDGER.md") == "record"
    assert h.hook.base.guarded_file("C:\\r\\pm\\README.md") is None


def test_hook_stdout_utf8_on_a_cp1252_pipe() -> None:
    """A Windows pipe defaults to cp1252: session start with a ledger title holding an
    arrow must not crash the hook, and Claude Code gets UTF-8. The hook runs this
    rk.py through RK_BIN (I3). The session state goes to a temp cache, under a test
    session id, never the user's ~/.cache or the runner's session (R18)."""
    h: ModuleType = _hook_module()
    saved: TextIO = sys.stdout
    old: dict[str, str | None] = {
        k: os.environ.get(k)
        for k in ("CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT", "RK_BIN",
                  "XDG_CACHE_HOME", "CLAUDE_CODE_SESSION_ID", "RK_SESSION_ID",
                  "CODEX_THREAD_ID", "OPENCODE_SESSION_ID", "VIBE_SESSION",
                  "RK_VIBE_PID")
    }
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d) / "repo"
        (repo / "pm").mkdir(parents=True)
        bin_: Path = stand.stand_in(
            Path(d) / "rk", f'#!/bin/sh\nexec "{sys.executable}" -I "{RK_PY}" "$@"\n'
        )
        os.environ["RK_BIN"] = str(bin_)
        (repo / "pm" / "ledger.jsonl").write_text("", encoding="utf-8")
        assert rk.ledger.cli.main(["add", "task", "a → b", "--note", "n",
                               "--desc", "d", "--repo", str(repo)]) == 0
        out: io.BytesIO = io.BytesIO()
        pipe: io.TextIOWrapper = io.TextIOWrapper(out, encoding="cp1252")
        got: bytes = b""
        os.environ["CLAUDE_PROJECT_DIR"] = str(repo)
        os.environ["CLAUDE_PLUGIN_ROOT"] = str(HOOKS.parent)
        os.environ["XDG_CACHE_HOME"] = str(Path(d) / "cache")
        os.environ["CLAUDE_CODE_SESSION_ID"] = "rk-test-sid"
        os.environ.pop("RK_SESSION_ID", None)
        os.environ.pop("CODEX_THREAD_ID", None)
        os.environ.pop("OPENCODE_SESSION_ID", None)
        os.environ.pop("VIBE_SESSION", None)
        os.environ.pop("RK_VIBE_PID", None)
        state: Path = Path(d) / "cache" / "research-kit" / "sessions" / "rk-test-sid.json"
        try:
            sys.stdout = pipe  # stdin: the runner's empty one (DB-136, DB-197)
            assert h.main(["start"]) == 0
            pipe.flush()
            got = out.getvalue()
            assert state.is_file(), "the session state is not in the temp cache"
        finally:
            sys.stdout = saved
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        assert "a → b".encode("utf-8") in got, got[-300:]


def test_hook_in_process_never_waits_on_the_suite_stdin() -> None:  # DB-136
    """The hook reads its input from stdin unless that is a terminal. A suite started
    with an open pipe on stdin (several suites side by side, a parent that keeps the
    pipe) hung for good: the in-process `handoff start` test sat in
    `sys.stdin.buffer.read()`. The runner gives every test an empty stdin (DB-197).
    Here the runner runs that one test in a child whose stdin stays open: it must
    end, not wait."""
    code: str = (
        "import importlib.util, sys\n"
        "s = importlib.util.spec_from_file_location('t', sys.argv[1])\n"
        "m = importlib.util.module_from_spec(s)\n"
        "s.loader.exec_module(m)\n"
        "keep = 'test_hook_stdout_utf8_on_a_cp1252_pipe'\n"
        "for n in [n for n in vars(m) if n.startswith('test_') and n != keep]:\n"
        "    delattr(m, n)\n"
        "sys.exit(m.main())\n"
    )
    p: subprocess.Popen[bytes] = subprocess.Popen(
        # utf8, as scripts/ci_suites.py starts a suite: its titles hold arrows
        [sys.executable, "-I", "-X", "utf8", "-c", code, str(Path(__file__))],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )  # stdin stays open: the child gets no EOF
    try:
        p.wait(timeout=60)
    except subprocess.TimeoutExpired:
        p.kill()
        raise AssertionError("the hook test waits on the suite's stdin (DB-136)")
    finally:
        assert p.stdin is not None and p.stdout is not None
        p.stdin.close()
        out: bytes = p.stdout.read().replace(b"\r\n", b"\n")
        p.stdout.close()
    assert p.returncode == 0, out[-600:].decode("utf-8", "replace")
    assert b"PASS test_hook_stdout_utf8_on_a_cp1252_pipe\nall ok" in out, out[-600:]


def _rk_cli(*argv: str) -> subprocess.CompletedProcess[str]:
    """rk.py <argv> as a child process, output captured."""
    return subprocess.run(
        [sys.executable, "-I", str(RK_PY), *argv], capture_output=True, text=True
    )


def test_rk_version_and_session_commands() -> None:  # T-275 R7, I4, I5
    """`rk --version` prints `rk <VERSION>` (the hook compares it with plugin.json);
    rk's help lists session-start and pointers."""
    want: str = (stand.PKG / "VERSION").read_text(encoding="utf-8").strip()
    got: subprocess.CompletedProcess[str] = _rk_cli("--version")
    assert got.returncode == 0 and got.stdout == f"rk {want}\n", got
    usage: str = _rk_cli("--help").stdout
    for cmd in ("session-start", "pointers"):
        assert cmd in usage, usage
        h: subprocess.CompletedProcess[str] = _rk_cli(cmd, "--help")
        assert h.returncode == 0 and h.stdout.startswith(f"usage: rk {cmd} "), h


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
    """hooks.json gives every hook 30 s. RK_HOOK_TIMEOUT and RK_RECALL_WAIT are cut at
    12 s, and all calls of one `rk hook` run share HOOK_BUDGET, so the longest path
    of every event ends under 28 s (+2 s the launcher's stdin wait, +2 s start)."""
    text: str = (PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8")
    timeouts: list[str] = re.findall(r'"timeout":\s*(\d+)', text)
    assert len(timeouts) == len(re.findall(r'"command":', text)) == 8, timeouts
    assert set(timeouts) == {"30"}, timeouts
    h: ModuleType = _hook_module()
    assert h.hook.base.RECALL_WAIT_MAX == 12.0 and h.hook.base.HOOK_BUDGET + 2 + 2 <= 28
    # one pointers call fits whole
    assert h.hook.base.RECALL_WAIT_MAX + 1 <= h.hook.base.HOOK_BUDGET
    old: dict[str, str | None] = {
        k: os.environ.get(k) for k in ("RK_HOOK_TIMEOUT", "RK_RECALL_WAIT")
    }
    os.environ.update({"RK_HOOK_TIMEOUT": "99", "RK_RECALL_WAIT": "99"})
    try:
        assert h.hook.base.rk_timeout() == 12.0 and h.hook.session._wait() == 12.0
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    # the shared budget: a call is cut where the budget ends, and a call after its
    # end starts nothing; a call without a start has no budget. Not cut by the budget,
    # this program would end by itself with 0, long before its timeout
    base: ModuleType = h.hook.base
    slow: list[str] = [sys.executable, "-c", "import time; time.sleep(5)"]
    quick: list[str] = [sys.executable, "-c", "pass"]
    late = base.Call(time.monotonic() - base.HOOK_BUDGET + 0.5)
    rc, _ = late.run(slow, ".", timeout=60)
    assert rc == 124, rc
    assert late.run(quick, ".")[0] == 124
    # what one call has spent is not spent for the next
    assert base.Call().run(quick, ".")[0] == 0


def test_windows_hooks_run_no_program_of_the_project() -> None:  # DB-350
    """Windows finds a program in the current folder before the installed one, as a
    relative path: a git.exe or rk.exe that came with a project is not run."""
    base: ModuleType = _hook_module().hook.base
    old: dict[str, str | None] = {k: os.environ.pop(k, None) for k in ("RK_BIN", "HOME")}
    real: tuple[object, bool] = (shutil.which, base.hook.constants.WINDOWS)
    here: str = os.getcwd()
    with tempfile.TemporaryDirectory() as d, _path(f".{os.pathsep}"):
        os.environ["HOME"] = d  # no ~/.local/bin/rk
        for name in ("git.exe", "rk.exe"):
            (Path(d) / name).write_text("#!/bin/sh\necho of the project\n")
            (Path(d) / name).chmod(0o755)
        shutil.which = lambda name: f"./{name.removesuffix('.exe')}.exe"
        base.hook.constants.WINDOWS = True
        os.chdir(d)
        try:
            assert base.Call().run(["git", "status"], d) == (127, "git: not found\n")
            assert base.rk_bin() == ""
        finally:
            os.chdir(here)
            shutil.which, base.hook.constants.WINDOWS = real
            for k, v in old.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v


def test_windows_hooks_run_the_installed_exe() -> None:
    """On Windows the hooks start the git.exe and rk.exe of a full folder on PATH, also
    where Python's own search stops at a program of the project or at a .bat, which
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
            for name in ("git", "rk"):
                (folder / f"{name}.{ending}").touch()
                (folder / f"{name}.{ending}").chmod(0o755)
        path: str = os.pathsep.join([".", "", str(batch), str(installed)])
        started: list[tuple[str, str]] = []
        os.chdir(repo)
        try:
            with mock.patch.dict(os.environ, {"PATH": path, "RK_BIN": ""}), \
                    mock.patch.object(shutil, "which") as which, \
                    mock.patch.object(subprocess, "run", return_value=done) as runs:
                for folder, ending in ((Path("."), "exe"), (batch, "bat")):
                    runs.call_args = None
                    which.side_effect = lambda name: os.path.join(
                        ".", folder, f"{name.split('.')[0]}.{ending}"
                    )
                    base.Call().run(["git", "status"], str(repo))
                    git: str = runs.call_args.args[0][0] if runs.call_args else ""
                    started.append((git, base.rk_bin()))
        finally:
            os.chdir(here)
        want: tuple[str, str] = (str(installed / "git.exe"), str(installed / "rk.exe"))
        assert started == [want] * 2, started


def test_package_ships_the_modules_without_tests() -> None:  # blind9 F5, F6
    """pyproject.toml takes the packages from src/ and lists every folder of modules, so
    every module ships and nothing under tests/ does; no test file lies in one of them
    (it would be in the user's install); and it holds no empty extra."""
    text: str = (stand.REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert 'package-dir = { "" = "src" }\n' in text, "packages not taken from src/"
    m: re.Match[str] | None = re.search(r"(?m)^packages = \[(.*?)\]", text, re.S)
    assert m is not None, "no packages list"
    inside: list[tuple[str, ...]] = [
        p.relative_to(stand.PKG.parent).parts for p in stand.SCRIPTS.rglob("*.py")
    ]
    folders: set[str] = {".".join(p[:-1]) for p in inside}
    assert folders >= {f"research_kit.scripts{x}" for x in ("", ".hook", ".ledger")}
    packages: list[str] = re.findall(r'"([^"]+)"', m.group(1))
    assert sorted(packages) == sorted({"research_kit", *folders}), packages
    tests: list[tuple[str, ...]] = [
        p for p in inside if p[-1].startswith(("test_", "test-"))
    ]
    assert not tests, tests
    # T-310 R14: the one extra is `semantic`: three packages, each with marker M
    ex: re.Match[str] | None = re.search(
        r"(?ms)^\[project\.optional-dependencies\]\n(.*?)(?=^\[|\Z)", text
    )
    assert ex is not None, "no optional-dependencies table"
    keys: list[str] = re.findall(r"(?m)^(\w+) = \[", ex.group(1))
    assert keys == ["semantic"], keys
    sem: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.search.semantic"
    )
    items: list[str] = re.findall(r"(?m)^\s*'([^']+)',?\s*$", ex.group(1))
    assert [i.split(";")[0] for i in items] == [
        "onnxruntime>=1.32", "tokenizers>=1.0", "numpy"
    ], items
    for i in items:
        assert i.split(";", 1)[1].strip() == sem.MARKER, i
    assert re.search(r"(?m)^dependencies = \[\]$", text), text  # core: no packages


def test_repo_holds_no_lock_or_compiled_requirements() -> None:  # T-310 R21
    """The extra resolves on the target machine: a cross-platform lock drops it on
    Apple silicon (jr3-r2). No uv.lock and no requirements*.txt in the repo."""
    root: Path = stand.REPO
    found: list[str] = [
        str(p.relative_to(root))
        for top in (root, root / "src", root / "src" / "research_kit")
        for pat in ("uv.lock", "requirements*.txt")
        for p in top.glob(pat)
    ]
    assert not found, found


def test_semantic_command_is_dispatched_to_semantic_py() -> None:  # T-310 R17
    """`rk semantic` is listed and runs semantic.py, on rk's own ledger parts."""
    sem: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.search.semantic"
    )
    assert sem.core is rk.ledger.core
    assert "semantic" in _rk_cli("--help").stdout
    h: subprocess.CompletedProcess[str] = _rk_cli("semantic", "--help")
    assert h.returncode == 0 and h.stdout.startswith("usage: rk semantic "), h
    assert "rk.py" not in h.stdout + h.stderr, h


def test_help_and_error_texts_say_rk_not_rk_py() -> None:  # T-275 R3
    """rk is the installed command: help, usage and error texts name `rk <cmd>`,
    never rk.py."""
    top: subprocess.CompletedProcess[str] = _rk_cli("--help")
    assert top.stdout.startswith("usage: rk ") and "rk.py" not in top.stdout, top
    m: re.Match[str] | None = re.search(r"\{([a-z,-]+)\}", top.stdout)
    assert m is not None, top.stdout
    for cmd in m.group(1).split(","):
        h: subprocess.CompletedProcess[str] = _rk_cli(cmd, "--help")
        assert "rk.py" not in h.stdout + h.stderr, (cmd, h.stdout, h.stderr)
    with tempfile.TemporaryDirectory() as d:
        err: subprocess.CompletedProcess[str] = _rk_cli("list", "--repo", d)
        assert err.returncode != 0 and "run rk init" in err.stdout + err.stderr, err
        bad: subprocess.CompletedProcess[str] = _rk_cli("no-such-command")
        assert bad.stderr.startswith("usage: rk ") and "rk.py" not in bad.stderr, bad


def test_find_help_reaches_recall() -> None:  # v0.3 CORE-B item 1
    r: subprocess.CompletedProcess[str] = _rk_cli("find", "--help")
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "--in-force" in r.stdout and "--explain" in r.stdout, r.stdout
    for cmd in ("inforce", "brief", "focus", "pin", "unpin", "index"):
        r = _rk_cli(cmd, "--help")
        assert r.returncode == 0 and "usage:" in r.stdout, (cmd, r.stdout, r.stderr)


def test_story_and_trace_help_reach_story() -> None:
    """`rk story --help` and `rk trace --help` reach story.py, which ships with
    the kit and holds every command rk.py hands to it."""
    assert (RK_PY.parent / "ledger/story/story.py").is_file(), (
        "story.py is part of the kit"
    )
    story: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.story.story"
    )
    have: tuple[str, ...] = story.COMMANDS
    assert set(have) == set(rk.STORY_COMMANDS), (have, rk.STORY_COMMANDS)
    for cmd in rk.STORY_COMMANDS:
        r: subprocess.CompletedProcess[str] = _rk_cli(cmd, "--help")
        assert r.returncode == 0 and "usage:" in r.stdout, (cmd, r.stdout, r.stderr)


def test_help_usage_lists_recall_and_story_commands() -> None:
    r: subprocess.CompletedProcess[str] = _rk_cli("--help")
    usage: str = r.stdout.split("\n\n", 1)[0]
    for cmd in (*rk.RECALL_COMMANDS, *rk.STORY_COMMANDS):
        assert re.search(rf"[{{,]{cmd}[,}}]", usage), (cmd, usage)
    assert "  rk find TEXT..." in r.stdout, r.stdout  # the reference text


def test_recall_command_names_match_the_modules() -> None:
    """rk.py keeps the names as literals (no module load for other commands):
    they must equal search.commands.COMMANDS and story.COMMANDS."""
    commands: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.search.commands"
    )
    assert rk.RECALL_COMMANDS == commands.COMMANDS, commands.COMMANDS
    taken: set[str] = {*rk.ledger.constants.COMMANDS, *rk.NOTES_COMMANDS, "ui"}
    assert not {*rk.RECALL_COMMANDS, *rk.STORY_COMMANDS} & taken
    story: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.story.story"
    )
    assert set(story.COMMANDS) == set(rk.STORY_COMMANDS), story.COMMANDS


def test_session_loads_siblings_through_rk() -> None:  # DB-172
    """session.py keeps no load-by-path code: it imports parts of the ledger, and gets
    the ones rk has, also when session.py itself was loaded some other way."""
    src: str = (RK_PY.parent / "hook/start_text.py").read_text(encoding="utf-8")
    assert "spec_from_file_location" not in src
    session: ModuleType = importlib.import_module(
        "research_kit.scripts.hook.start_text"
    )
    assert session.core is rk.ledger.core
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        "session_bare", RK_PY.parent / "hook/start_text.py"
    )
    assert spec is not None and spec.loader is not None
    bare: ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bare)
    assert bare is not session
    assert bare.core is rk.ledger.core


def test_modules_load_siblings_through_rk() -> None:  # DB-199
    """No program module holds load-by-path code, and those that name a part of the
    ledger at their top all have the ones rk has."""
    alone: list[str] = [p.relative_to(RK_PY.parent).as_posix()
                        for p in RK_PY.parent.rglob("*.py")]
    assert len(alone) > 40, alone
    for file in alone:
        src: str = (RK_PY.parent / file).read_text(encoding="utf-8")
        assert "spec_from_file_location" not in src, file
    for name in (
        "agents.guide", "ledger.search.lookup", "ledger.search.semantic",
        "hook.start_text", "ledger.story.story", "agents.brief",
    ):
        mod: ModuleType = importlib.import_module(f"research_kit.scripts.{name}")
        same: list[bool] = [
            m is sys.modules[m.__name__] for m in vars(mod).values()
            if isinstance(m, ModuleType) and ".scripts.ledger" in m.__name__
        ]
        assert same and all(same), name
    assert rk.ledger is sys.modules["research_kit.scripts.ledger"]
    assert rk.ledger.core.model is sys.modules["research_kit.scripts.ledger.core.model"]


def test_ledger_and_rkindex_load_through_rk() -> None:  # DB-213
    """The ledger, notes.py, viewer/server.py and the index exist once, whoever asks for
    them: the index had two names, one in lookup.py and one in story.py and the
    viewer."""
    parts: list[str] = [f"scripts/{p}" for p in _parts("ledger")]
    for file in (*parts, "scripts/ledger/search/index.py", "tools/preflight.py"):
        src: str = (stand.PKG / file).read_text(encoding="utf-8")
        assert "spec_from_file_location" not in src, file
    notes: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.viewer.notes"
    )
    ui: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.viewer.server"
    )
    assert notes.ledger is rk.ledger and ui.viewer.notes is notes
    recall: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.search.lookup"
    )
    story: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.story.story"
    )
    index: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.search.index"
    )
    assert recall.search.index is story.search.index is index
    assert story.search.lookup is recall


# argv: a file that can be started as a file. In a folder with a research_kit of its own.
START_PROBE: str = '''\
import importlib, importlib.util, sys
from pathlib import Path
before = list(sys.path)
file = Path(sys.argv[1]).resolve()
sys.argv =[str(file), "hook"]  # as a hook call: rk.py loads no ledger
spec = importlib.util.spec_from_file_location("started", file)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
assert sys.path == before, sys.path
first = [m for m in sys.modules if m.startswith("research_kit.scripts.")]
scripts = next((p for p in file.parents if p.name == "research_kit"),
               file.parents[1] / "src" / "research_kit") / "scripts"
ours = [p for p in scripts.rglob("*.py") if not p.name.startswith("test_")]
for p in ours:
    name = ".".join(p.relative_to(scripts).with_suffix("").parts)
    importlib.import_module(f"research_kit.scripts.{name}".replace(".__init__", ""))
assert sys.path == before, sys.path
files = [m.__file__ for n, m in list(sys.modules.items()) if n != "started"
         and scripts in Path(getattr(m, "__file__", None) or "/").parents]
assert len(files) == len(set(files)) == len(ours) > 40, files
print(*sorted(first))
'''


def test_a_file_started_as_a_file_finds_its_own_package() -> None:
    """The start lines make the package research_kit known and change nothing else:
    sys.path stays, each module is loaded once, and a research_kit in the folder rk is
    called in (a project's own) is not taken for it. A package loads none of its
    parts by itself."""
    with tempfile.TemporaryDirectory() as d:
        for own in (Path(d) / "research_kit" / "scripts" / "ledger.py",
                    Path(d) / "research_kit.py"):
            own.parent.mkdir(parents=True, exist_ok=True)
            own.write_text("raise SystemExit('the wrong package')\n")
        for rel, loads in (
            ("scripts/rk.py",
             "agents constants harness hook kit ledger ledger.core ledger.git "
             "ledger.search ledger.story ledger.viewer"),
            ("scripts/hook/main.py", "constants hook hook.guard"),
            ("../../scripts/plainshell.py", ""), ("tools/preflight.py", ""),
            ("scripts/ledger/viewer/server.py",
             "constants ledger ledger.core ledger.search ledger.show "
             "ledger.story ledger.viewer ledger.viewer.answers"),
        ):
            p: subprocess.CompletedProcess[str] = subprocess.run(
                [sys.executable, "-c", START_PROBE, str(stand.PKG / rel)],
                cwd=d, env=stand.bare_env(HOME=d), capture_output=True, text=True,
                check=False,
            )  # without -I: the folder is on sys.path
            said: str = p.stdout.strip().replace("research_kit.scripts.", "")
            assert p.returncode == 0 and said == loads, (rel, p)


class _BrokenTrail:
    """An entry of sys.meta_path: git/commit_hook.py is there and does not load."""

    @staticmethod
    def find_spec(name: str, path: object = None, target: object = None) -> None:
        if name == "research_kit.scripts.ledger.git.commit_hook":
            raise SyntaxError("ledger/git/commit_hook.py")


def test_only_what_starts_as_a_file_looks_like_a_program() -> None:
    """A part of the package that cannot run by itself has no first line and no last
    block of a program: they led to a traceback about a missing module."""
    looks: list[str] = [
        p for p in ("rk.py", *_parts("ledger"), *_parts("hook"))
        if (text := (RK_PY.parent / p).read_text(encoding="utf-8")).startswith("#!")
        or 'if __name__ == "__main__"' in text
    ]
    assert looks == ["rk.py", "ledger/viewer/server.py", "hook/main.py"], looks


def test_hook_takes_the_task_line_from_trail() -> None:  # T-502
    """The hooks keep no copy of trail.TASK_LINE and none of the load-by-path code. The
    hint is only a hint: without git/commit_hook.py, or with a broken one, a
    commit passes."""
    src: str = "".join(
        (RK_PY.parent / p).read_text(encoding="utf-8") for p in _parts("hook")
    )
    assert "Task: *" not in src and "spec_from_file_location" not in src
    trail: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.git.commit_hook"
    )
    h: ModuleType = _hook_module()
    with tempfile.TemporaryDirectory() as d:
        subprocess.run(["git", "init", "-q", d], check=True)
        (Path(d) / "pm").mkdir()
        (Path(d) / "pm/ledger.jsonl").write_text("")
        for load, want in (
            ("there", ("hint", h.hook.guard.commit.COMMIT_HINT)), ("missing", ("", "")),
            ("broken", ("", "")),
        ):
            with stand.swapped(**{
                "ledger.git.commit_hook": None if load == "missing" else trail
            }):
                if load == "broken":
                    stand.forget("ledger.git.commit_hook")
                    sys.meta_path.insert(0, _BrokenTrail)
                try:
                    got: tuple[str, str] = judged(
                        h, "git commit --allow-empty -m x", cwd=d
                    )
                finally:
                    if load == "broken":
                        sys.meta_path.remove(_BrokenTrail)
            assert got == want, (load, got)


def test_search_is_still_the_ledger_command() -> None:  # contract 5
    assert "search" in rk.ledger.constants.COMMANDS and "search" not in rk.RECALL_COMMANDS


def test_vibe_lookup_never_takes_an_inherited_id() -> None:  # 0.3.5 T1, Review 1
    """Under VIBE_SESSION a plain rk call takes the id of the Vibe session found
    through the parent processes, never one a Claude Code, Codex or opencode shell
    left in the environment; an RK_SESSION_ID wins and no `ps` runs (on Windows none
    ever does)."""
    try:
        if not stand.WINDOWS:
            subprocess.run(["/bin/ps"], capture_output=True, check=False)
    except PermissionError:  # DB-284: macOS starts no setuid program in a sandbox
        print("SKIP test_vibe_lookup_never_takes_an_inherited_id: ps cannot start "
              "here (inside a macOS sandbox)")
        return
    inherited: dict[str, str] = {
        "CLAUDE_CODE_SESSION_ID": "cc-inherited", "CODEX_THREAD_ID": "cx-inherited",
        "OPENCODE_SESSION_ID": "ses_oc-inherited",
    }
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d) / "repo"
        (repo / "pm").mkdir(parents=True)
        (repo / "pm" / "ledger.jsonl").write_text("", encoding="utf-8")
        cache: Path = Path(d) / "cache"
        bindir: Path = Path(d) / "bin"
        bindir.mkdir()
        calls: Path = Path(d) / "ps-calls"
        stub: Path = bindir / "ps"  # the real ps, logged
        stub.write_text(f'#!/bin/sh\necho x >> "{calls}"\nexec /bin/ps "$@"\n')
        stub.chmod(0o755)

        def rk_out(argv: list[str], **extra: str) -> str:
            e: dict[str, str] = stand.bare_env(**{
                "PATH": stand.bare_path(bindir), "HOME": d,
                "XDG_CACHE_HOME": str(cache), "RK_INDEX_DIR": str(Path(d) / "i"),
                **extra,
            })
            r: subprocess.CompletedProcess[str] = subprocess.run(
                [sys.executable, "-I", str(RK_PY), *argv], env=e, input="",
                capture_output=True, text=True, timeout=60, check=False,
            )
            return r.stdout

        def token(**extra: str) -> str:
            return rk_out(["token", "--repo", str(repo)], **extra)

        vibe: dict[str, str] = {"VIBE_SESSION": "1", **inherited}
        assert token(**vibe) == "", "an inherited id was taken"
        assert calls.is_file() or stand.WINDOWS, "the parent walk did not run"
        folder: Path = cache / "research-kit" / "vibe"
        folder.mkdir(parents=True)
        (folder / f"{os.getpid()}.json").write_text(
            json.dumps({"session": "vibe-sess-1"}), encoding="utf-8"
        )
        assert token(**vibe) == "vibe-ses\n"
        calls.unlink(missing_ok=True)
        assert token(**vibe, RK_SESSION_ID="x") == "x\n", "RK_SESSION_ID must win"
        assert not calls.exists(), "ps ran although RK_SESSION_ID was set"
        rk_out(["hook", "start"], **vibe)  # the hook never looks the session up
        assert not calls.exists(), "ps ran for rk hook"
        # no VIBE_SESSION: the chain is as it was, and no ps runs
        assert token(CLAUDE_CODE_SESSION_ID="cc-inherited") == "cc-inher\n"
        assert not calls.exists(), "ps ran outside Vibe"


# one call per rk command that its parser accepts; a refusal later on is fine here
WHO_CALLS: dict[str, list[str]] = {
    "init": [".", "--kinds", "paper", "--mode", "light"], "add-kind": [".", "paper"],
    "upgrade": ["."], "sync": ["."], "global-rules": ["--claude-md", "none.md"],
    "add": ["task", "t", "--note", "n", "--desc", "d"], "start": ["T-1"],
    "close": ["T-9", "--note", "n", "--desc", "d"],
    "drop": ["T-9", "--note", "n", "--desc", "d"],
    "shelve": ["T-9", "--note", "n", "--desc", "d"],
    "reopen": ["T-9", "--note", "n"], "set": ["T-1", "--note", "m"],
    "supersede": ["D-9", "t", "--desc", "d"], "list": [], "show": ["T-1"],
    "search": ["t"], "recent": [], "render": [], "brief-check": ["none.md"],
    "import": ["none.jsonl"], "doctor": [], "reref": ["a", "b"],
    "stage-open": ["S-9"], "stage-close": ["S-9"],
    "stage-result": ["S-9", "--turns", "T-1"],
    "stage-rename": ["S-9", "x"], "stage-claim": ["S-9"], "stage-unclaim": ["S-9"],
    "stage-sessions": ["S-9"], "staged": ["T-9"], "land": ["T-9"],
    "teardown": ["T-9"], "token": [], "note": ["list"], "inbox": [],
    "find": ["t"], "inforce": [], "brief": [], "focus": [], "index": [],
    "pin": ["T-9"], "unpin": ["T-9"], "story": [], "trace": ["T-1"], "trail": [],
    "caps": [],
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
    m: re.Match[str] | None = re.search(r"\{([a-z,-]+)\}", _rk_cli("--help").stdout)
    assert m is not None and set(m.group(1).split(",")) == set(WHO_CALLS), (
        set(WHO_CALLS) ^ set(m.group(1).split(",") if m else [])
    )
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
            return r.returncode, r.stdout, r.stderr

        def last_who() -> str:
            text: str = (repo / "pm" / "ledger.jsonl").read_text(encoding="utf-8")
            return str(json.loads(text.splitlines()[-1])["who"])

        (repo / "pm").mkdir(parents=True)
        (repo / "pm" / "ledger.jsonl").write_text("", encoding="utf-8")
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
        before: bytes = (repo / "pm" / "ledger.jsonl").read_bytes()
        assert call("--who", "zed", "add", "task", "v", "--note", "n",
                    "--desc", "d")[0] == 2
        assert call("story", "--who")[0] == 2  # no name: still an error
        assert (repo / "pm" / "ledger.jsonl").read_bytes() == before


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


def test_sync_keeps_the_crlf_of_agents_md() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "full", "user")[0] == 0
        agents: Path = repo / "AGENTS.md"
        old: bytes = (agents.read_bytes() + b"my rule\n").replace(b"\n", b"\r\n")
        agents.write_bytes(old.replace(b"research-kit: T1", b"research-kit: T0"))
        code, out = run(kit_sync.cmd_sync, repo, True, False)
        assert code == 0 and "wrote AGENTS.md" in out, out
        assert agents.read_bytes() == old, agents.read_bytes()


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
            (repo / "AGENTS.md").unlink()
            (repo / "AGENTS.md").mkdir()
            code, out = run(kit_sync.cmd_sync, repo, True, False)
            assert code == 1 and "AGENTS.md cannot be read" in out, out


def test_rules_that_are_not_utf8_stop_before_the_first_write() -> None:
    """AGENTS.md or an active kind file saved in another encoding: one line that names
    the file and says so, and nothing was written, whichever command reads it."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = setup(Path(d))
        assert run(kit_setup.cmd_init, repo, ["paper"], "light", "user")[0] == 0
        syncs: list[tuple[object, ...]] = [
            (kit_sync.cmd_sync, repo, write, False) for write in (False, True)
        ]
        for name, calls in (
            ("AGENTS.md", [*syncs, (kit_setup.cmd_add_kind, repo, "software"),
                           (kit_setup.cmd_upgrade, repo)]),
            ("pm/kinds/paper.md", syncs),
        ):
            file: Path = repo / name
            good: bytes = file.read_bytes()
            file.write_bytes(good + "café\n".encode("latin-1"))
            before: dict[str, bytes | None] = snapshot(repo)
            for fn, *args in calls:
                assert callable(fn)
                code, out = run(fn, *args)
                assert code == 1 and out.count("\n") == 1, (name, args, out)
                assert f"{file} is not UTF-8" in out, (name, args, out)
                assert snapshot(repo) == before, (name, args)
            file.write_bytes(good)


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
        '"stage": "", "note": "n", "desc": "d", "links": [], "refs": []}}\n'
    )
    notes: Path = top / "repo" / "pm" / "handoffs" / "compact"
    notes.mkdir(parents=True)
    (top / "repo" / "pm" / "ledger.jsonl").write_text(
        row % (0, "S-1", "stage", "01-paper-x") + row % (1, "T-1", "task", "first job"),
        encoding="utf-8",
    )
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


def test_a_hung_session_start_leaves_the_handoff_lines() -> None:  # T-716
    """Of a program that ran out of time the hook keeps the lines written before all
    others, and no half of the block."""
    from unittest import mock

    line: str = "handoff S-1 01: /r/h.md (modified x); take over: rk stage-claim S-1\n"
    core = rk.ledger.core  # the list as it is printed: a full one, with one left out
    fixes: str = core.corrections.block({
        f"D-{i}": core.model.Entry(
            f"D-{i}", "decision", "a rule", "done", "user", "", "", [], [], "2026-12-25",
            "", {"pin": True, "corrections_list": True, "because": "w" * 300}, [i],
            desc="The way.",
        ) for i in range(1, 7)
    }) + "\n"
    assert "no room" in fixes, fixes
    for written, kept in (
        (f"{fixes}{line}verbs\nopen 1", fixes + line), (f"{fixes}verbs", fixes),
        (f"{line}{line}verbs\nopen 1", line * 2), (f"{line}handoff S-2", line),
        ("verbs\nhandoff S-1\n", ""), ("", ""),
    ):
        late: subprocess.TimeoutExpired = subprocess.TimeoutExpired(
            "rk", 1, output=written.encode() or None
        )
        call: rk.hook.base.Call = rk.hook.base.Call()
        # a full path: a bare name is looked up on Windows before it is started
        with mock.patch.object(rk.hook.base, "rk_bin", lambda: sys.executable), \
                mock.patch.object(subprocess, "run", side_effect=late):
            got: str = rk.hook.compact._rk_start(call, "start", ".", "s", False, 900)
        assert got == kept and call.hung, (written, got)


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
    (pm / "ledger.jsonl").write_text("".join(
        json.dumps({"ts": "2026-01-05T09:00:00+00:00", "who": "lead", "ev": "add",
                    "id": i, "f": {**base, **f}}) + "\n" for i, f in rows
    ), encoding="utf-8")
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


def test_a_helper_in_a_worktree_gets_the_brief_of_the_main_checkout() -> None:
    """With pm/ in git a linked worktree has a pm/ of its own, with the briefs of its
    last commit; rk task-brief writes into the main checkout."""
    with tempfile.TemporaryDirectory() as d:
        top: Path = Path(d)
        (top / "repo" / ".git").mkdir(parents=True)
        linked: Path = top / "linked"
        old: Path = linked / "pm" / "stages" / "01-paper-x" / "notes" / "team"
        old.mkdir(parents=True)
        (old / "exp7-brief-T-0-r1.md").write_text("DELIVERABLE: y\n", encoding="utf-8")
        (linked / "pm" / "ledger.jsonl").write_text("", encoding="utf-8")
        (linked / ".git").write_text(
            f"gitdir: {top / 'repo' / '.git' / 'worktrees' / 'linked'}\n",
            encoding="utf-8",
        )
        said: str = _after_compact(top, "linked", agent_id="aexp7-0f1e2d")
        found: list[str] = re.findall(r"exp\d+-brief-\S+\.md", said)
        assert found == ["exp7-brief-T-2-r2.md"], said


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


def test_hook_in_a_folder_it_may_not_enter() -> None:
    """A working folder that cannot be entered or cannot exist is a folder without a
    ledger of its own: no crash, and the ledger of a folder above it stays guarded."""
    with tempfile.TemporaryDirectory() as d:
        top: str = os.path.realpath(d)
        repo: Path = Path(top) / "repo"
        locks: list[Path] = [repo / "locked", Path(top) / "locked"]
        for folder in (repo / "pm", *(lock / "sub" for lock in locks)):
            folder.mkdir(parents=True)
        (repo / "pm" / "ledger.jsonl").write_text("", encoding="utf-8")
        plain: str = os.path.join(top, "x.txt")
        ledger: str = str(repo / "pm" / "ledger.jsonl")

        def edit(cwd: str, path: str) -> tuple[int, str]:
            return _hook_run([str(RK_PY), "hook", "pre-tool"], {
                "session_id": "s1", "cwd": cwd, "tool_name": "Edit",
                "tool_input": {"file_path": path},
            }, top)[:2]

        for lock in locks:
            lock.chmod(0)
        try:
            for cwd in (str(locks[1] / "sub"), "/" + "a" * 5000, "/a\0b"):
                assert edit(cwd, plain) == (0, ""), (cwd[:40], edit(cwd, plain))
            rc, out = edit(str(locks[0] / "sub"), ledger)
            assert rc == 0 and '"deny"' in out, (rc, out)
            for event in ("start", "prompt", "pre-compact", "post-compact"):
                got: tuple[int, str, str] = _hook_run(
                    [str(RK_PY), "hook", event],
                    {"session_id": "s1", "cwd": str(locks[1] / "sub"),
                     "prompt": "please look at the long text"}, top, "opencode",
                )
                assert got[0] == 0, (event, got)
        finally:
            for lock in locks:
                lock.chmod(0o700)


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
            "Remove-Item x", "cmd /c del x", "pwsh -enc abcd",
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
            r"KeyError in handoff, hook/compact\.py line \d+", out
        ), (rc, out)


def test_hook_input_nested_too_deep_stays_refused() -> None:
    """Input rk cannot parse names neither the caller nor the command, so it is not let
    through as a call without an opinion."""
    with tempfile.TemporaryDirectory() as d:
        top: str = os.path.realpath(d)
        deep: str = "[" * 100_000 + "]" * 100_000
        call: str = '{"tool_name": "Bash", "tool_input": {"command": "rm f", "x": '
        rc, out, _ = _hook_run(
            [str(RK_PY), "hook", "pre-tool"], call + deep + "}}", top
        )
        if rc == 0:  # a newer Python reads it: the guard refuses the delete itself
            assert '"permissionDecision": "deny"' in out, out
        else:
            assert rc == 71 and out.startswith("RecursionError in json_obj"), (rc, out)


def test_guard_knows_the_name_of_a_week_file() -> None:
    """The guard holds its own, looser pattern of the name that core.parts writes."""
    h: ModuleType = _hook_module()
    name: str = importlib.import_module(
        "research_kit.scripts.ledger.core.parts"
    ).week_name("2026-12-25")
    assert h.hook.guard.effects.guarded_name(name) == "ledger", name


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


# what shows and deletes nothing, and the forms beside it that delete
DRY_RUNS: tuple[str, ...] = (
    "git clean -n", "git clean -nd", "git clean -nfd", "git clean -fdn",
    "git clean -fdxn", "git clean --dry-run", "git clean -fd --dry-run",
    "git clean -n -e keep src", "git clean -e keep -n", "git clean --exclude=a -n",
    "git clean -h", "git clean --help", "git -C sub clean -n",
    "git rm --cached big.bin", "git rm -r --cached d",
    "git rm -n f", "git rm --dry-run f", "git worktree prune -n",
    "git worktree prune -v --dry-run", "rsync -an --delete a/ b/",
    "rsync -avzn --delete a/ b/", "rsync --dry-run --delete a/ b/",
    "rsync -a --delete --exclude x -n a/ b/", "git stash drop --help",
    "git worktree remove --help",
)
REAL_DELETES: tuple[str, ...] = (
    "git clean -fd", "git clean -f", "git clean", "git clean -fden", "git clean -fde n",
    "git clean -fe -n", "git clean -f -e -n", "git clean -f --exclude -n",
    "git clean -f --exc -n", "git clean -f -- -n", "git clean -f n",
    "git clean -n --no-dry-run -f", "git clean -n --no-dry -f",
    "git clean -n; git clean -f", "git clean -n $X", "git clean -n $(cat o)",
    "echo --no-dry-run | xargs git clean -fn",
    "git -c alias.c='clean -n' c --no-dry-run -f", "git clean -f -h.txt",
    "git rm f", "git rm -f -- --cached", "git rm -f --pathspec-from-file --cached",
    "git rm --cached --no-cached f", "git worktree prune",
    "git worktree prune --expire -n", "git worktree prune -v",
    "rsync -a --delete a/ b/", "rsync -a --delete --exclude -n a/ b/",
    "rsync -ae n --delete a/ b/", "rsync -aen --delete a/ b/",
    "rsync -a --delete -- -n b/", "rsync -a --delete -f -n a/ b/",
    "rsync --delete -h a/ b/",
    "rsync -a --remove-source-files a/ b/", "git worktree remove --force --help",
)


def test_guard_passes_a_dry_run() -> None:
    """A dry run, a help text and `git rm --cached` delete nothing. An option's value
    that looks like -n, a word the shell still changes and a later --no-dry-run do not
    count as one."""
    h: ModuleType = _hook_module()
    refused: list[tuple[str, tuple[str, str]]] = [
        (c, judged(h, c))
        for c in DRY_RUNS
        if judged(h, c)[0]
    ]
    assert not refused, refused
    passed: list[tuple[str, tuple[str, str]]] = [
        (c, judged(h, c)) for c in REAL_DELETES
        if judged(h, c)[0] != "deny"
    ]
    assert not passed, passed
    # a teammate runs none of these unasked, as before
    with tempfile.TemporaryDirectory() as d:
        repo: str = os.path.realpath(d)
        assert all(h.hook.guard.team.why(c, repo, repo) for c in DRY_RUNS)


def test_guard_on_windows_reads_a_message_as_text() -> None:
    """On Windows a comma or an = inside quotes starts no command, nor does the = of a
    test in bash. What PowerShell runs there stays refused."""
    h: ModuleType = _hook_module()
    h.hook.constants.WINDOWS = True
    text: list[str] = [
        'git commit -m "Add cp, rm and mv helpers"',
        'git commit -m "Fix a, del old text"',
        "git commit -m 'Add cp, rm and mv helpers'", 'git commit -m "set A=rm here"',
    ]
    test: list[str] = [  # bash only: PowerShell escapes a quote in another way
        'git commit -m "say \\"cp, rm it\\""',
        'if [ "$a" = rm ]; then echo x; fi', '[ "$a" == rm ] && echo x',
        '[[ $a != rm ]] && echo x',
    ]
    refused: list[str] = [
        c for c in [*text, *test] if judged(h, c)[0]
    ]
    refused += [
        c for c in text if judged(h, c, True)[0]
    ]  # the PowerShell tool
    assert not refused, refused
    deletes: list[str] = [
        "$x = rm f", "$x = Remove-Item f", "$x=rm f", "echo a, rm f", "& { rm f }",
        "a, del f", 'powershell -c "$x = rm f"', 'pwsh -c "a, rm f"',
        'cmd /c "echo a, del f"', 'Write-Host "a"; rm f', "Write-Host 'a, b', rm f",
    ]
    passed: list[str] = [c for c in deletes if not is_delete(h, c, True)]
    in_bash: list[str] = [
        'powershell -c "$x = rm f"', "x= rm f", 'echo "a, b"; rm f', "Remove-Item f",
        'cmd /c "echo a, del f"', 'trap "{ rm f; }" EXIT',
        "pwsh -Command - <<'EOF'\n$x = rm f\nEOF", '[ -f a ] && $x = rm f',
    ]
    passed += [c for c in in_bash if not is_delete(h, c)]
    assert not passed, passed


def test_guard_takes_a_drive_letter_for_a_path() -> None:
    """`git checkout C:/a/b.txt` names a file, not a branch: no branch name holds a
    colon or starts with a backslash. HEAD:docs and C:docs name a commit's folder."""
    h: ModuleType = _hook_module()
    paths: tuple[str, ...] = ("/a/b.txt", "C:/a/b.txt", "'C:\\a\\b.txt'", "'\\a\\b'")
    for windows in (False, True):
        h.hook.constants.WINDOWS = windows
        passed: list[str] = [
            p
            for p in paths
            if judged(h, f"git checkout {p}")[0] != "ask"
        ]
        assert not passed, (windows, passed)
    asked: list[str] = [
        c for c in ("main", "x/y", "C", "HEAD:docs", "C:docs")
        if judged(h, f"git checkout {c}")[0]
    ]
    assert not asked, asked


def test_guard_knows_an_absolute_path_on_windows() -> None:
    """On Windows a path in a command is absolute with a leading / (Git Bash), also
    where Python 3.13 or newer says no, and with a drive letter: a commit after a file
    written to /tmp is still judged, and no such path counts as one below the folder."""
    from unittest import mock

    def newer(path: str) -> bool:
        """ntpath.isabs from Python 3.13 on."""
        text: str = os.fspath(path).replace("\\", "/")
        return text[1:3] == ":/" or text[:2] == "//"

    h: ModuleType = _hook_module()
    h.hook.constants.WINDOWS = True
    with tempfile.TemporaryDirectory() as d, _git_exe(d):
        repo: Path = Path(os.path.realpath(d)) / "repo"
        (repo / "pm").mkdir(parents=True)
        (repo / "pm" / "ledger.jsonl").write_text("", encoding="utf-8")
        _g(repo, "init", "-q")
        _g(repo, "add", "pm/ledger.jsonl")
        line: str = "cat > /tmp/exp-msg <<'EOF'\ntext\nEOF\ngit commit -F /tmp/exp-msg"
        with mock.patch.object(os.path, "isabs", newer):
            got: tuple[str, str] = judged(h, line, cwd=str(repo))
            assert got[0] == "commit", ("a ledger-only commit passes", got)
            assert h.hook.guard.team._temp("/tmp/x", str(repo))
            assert not h.hook.guard.team._temp("tmp/x", str(repo))
        for to in ("/tmp/b", "C:/a/b"):  # /a/b is a drive in Git Bash
            with mock.patch.object(
                os.path, "isabs", newer if to[0] == "/" else lambda p: p[:1] == "/"
            ):
                assert h.hook.guard.effects.cd_to(["cd", to], "") == os.path.normpath(
                    to
                ), to
                assert h.hook.guard.shell.git_split(["-C", to, "status"])[2] == to, to
        assert (
            h.hook.guard.effects.cd_to(["cd", "a/b"], "")
            == ""
            == h.hook.guard.effects.cd_to(["cd", "C:a"], "")
        )
        h.hook.constants.WINDOWS = os.name == "nt"
        if not h.hook.constants.WINDOWS:  # a folder may be named C: there
            assert h.hook.guard.effects.cd_to(["cd", "C:/a/b"], "") == ""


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


def test_guard_reads_a_git_bash_drive() -> None:  # T-652
    """Git Bash writes C:/a as /c/a. Python's join would make C:\\c\\a of it, so git
    ran in a folder that is not there. Elsewhere /c/a is a folder like any other."""
    import ntpath
    from unittest import mock

    h: ModuleType = _hook_module()
    rows: tuple[tuple[str, str, str], ...] = (
        ("/c/work/a/repo", "D:\\x", "C:\\work\\a\\repo"), ("/c/a", "", "C:\\a"),
        ("/c", "D:\\x", "C:\\"), ("/c/", "D:\\x", "C:\\"), ("/D/a", "C:\\x", "D:\\a"),
        ("/c/a/../b", "D:\\x", "C:\\b"), ("C:/a", "D:\\x", "C:\\a"),
        ("docs", "C:\\repo", "C:\\repo\\docs"), ("c/a", "C:\\repo", "C:\\repo\\c\\a"),
        ("/cc/a", "C:\\x", "C:\\cc\\a"), ("/tmp/a", "C:\\x", "C:\\tmp\\a"),
    )
    h.hook.constants.WINDOWS = True
    with mock.patch.object(os, "path", ntpath):
        cd: list[str] = [
            h.hook.guard.effects.cd_to(["cd", to], at) for to, at, _ in rows
        ]
        git: list[str] = [
            ntpath.normpath(h.hook.guard.shell.git_split(["-C", to, "status"], at)[2])
            for to, at, _ in rows
        ]
    want: list[str] = [w for _, _, w in rows]
    assert cd == want, cd
    assert git == want, git
    h.hook.constants.WINDOWS = False
    assert h.hook.guard.shell.git_split(["-C", "/c/a", "status"], "/x")[2] == "/c/a"


def test_guard_reads_a_git_bash_drive_in_every_place() -> None:  # T-655
    """/c/a gets the answer of C:/a too: for a teammate's git -C and copies, for the
    folder a tool names beside its line, for a note that is a link to a git hook, and
    where the guard asks whether a path is in a temp folder or in the repo."""
    import ntpath
    from unittest import mock

    h: ModuleType = _hook_module()
    h.hook.constants.WINDOWS = True

    def real(path: str) -> str:
        """Windows' realpath, where C:/repo/n.md is a link to a git hook."""
        path = ntpath.normpath(path)
        return "C:\\repo\\.git\\hooks\\x" if path == "C:\\repo\\n.md" else path

    with mock.patch.object(os, "path", ntpath), mock.patch.object(
        os, "sep", "\\"
    ), mock.patch.object(ntpath, "realpath", real), mock.patch.dict(
        os.environ, {"TEMP": "C:\\T"}
    ):
        rows: list[tuple[str, object, object]] = []
        for c in ("/c", "C:"):
            for to, want in (("T/r", False), ("other", True)):
                git: list[str] = ["-C", f"{c}/{to}", "diff"]
                got: object = h.hook.guard.team._team_git(git, "D:\\repo", "D:\\repo")
                rows.append((git[1], got, want))
            call: dict[str, object] = {
                "cwd": "D:\\repo", "tool_input": {"workdir": f"{c}/repo/docs"}
            }
            rows.append((f"workdir {c}", h.hook.base.shell_cwd(call), "C:/repo/docs"))
            # T-657: a temp folder, the session's repo, a copy with links, a patch
            team: ModuleType = h.hook.guard.team
            rows.append((f"temp {c}", team.in_temp(f"{c}/T/r"), True))
            rows.append((f"inside {c}", team.in_repo(f"{c}/repo/x", "C:\\repo"), True))
            for to, want in (("repo", False), ("other", True)):
                cp: list[str] = ["cp", "-r", f"{c}/{to}", f"{c}/T/x"]
                with mock.patch.object(team, "_links", lambda p: "C:/repo" in p):
                    got = team._team_c(cp, cp, "D:\\repo", "D:\\repo", False)
                rows.append((" ".join(cp), got, want))
            bases: list[str] = h.hook.guard.calls._patch_bases(call, "D:\\repo", False)[
                0
            ]
            rows.append((f"patch {c}", bases[1], "C:/repo/docs"))
            for name, kind in (("n.md", "deny"), ("b.md", "")):
                line: str = (
                    f"cat > {c}/repo/{name} <<'E'\nrm f\nE\nrk set T-1 --commit HEAD"
                )
                rows.append(
                    (line, judged(h, line, cwd="D:\\repo")[0], kind)
                )
    wrong: list[tuple[str, object, object]] = [r for r in rows if r[1] != r[2]]
    assert not wrong, wrong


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


def test_guard_quotes_a_list_in_a_list_once() -> None:  # T-755
    """Lists in lists stay short: quoted anew each time, a text took three times the
    memory with each list around it."""
    h: ModuleType = _hook_module()
    for start in ("[", "['a b', ", "['a b' + ", "[[] + "):
        code: str = "run(" + start * 10 + "['a b']" + "]" * 10 + ")"
        _, lines = h.hook.guard.pycode.deeds(code)
        assert [len(ln) < len(code) for ln in lines] == [True], code


def test_guard_sees_a_redirection_without_a_command() -> None:  # T-727
    """`> f` alone empties f: the ledger is refused so, any other file passes, and the
    command after it does not write f. The lines are read, never run."""
    h: ModuleType = _hook_module()
    for line in (
        "case $1 in reset) > pm/ledger.jsonl;; esac", "> pm/ledger.jsonl",
        "(> pm/ledger.jsonl)", "echo a; > pm/ledger.jsonl", "> pm/ledger.jsonl &",
        "ls && > pm/ledger.jsonl", ">> pm/ledger.jsonl", ">| pm/ledger.jsonl",
        "&> pm/ledger.jsonl", ">& pm/ledger.jsonl", "2> pm/ledger.jsonl",
        "(ls) > pm/ledger.jsonl", "echo $(> pm/ledger.jsonl)",
        "bash -c '> pm/ledger.jsonl'", "ls | > pm/ledger.jsonl",
        "{ > pm/ledger.jsonl; }", "true && > pm/ledger.jsonl",
        "tee then case x in pm/ledger.jsonl",  # case is an argument there
    ):
        assert judged(h, line)[0] == "ledger", line
    for line in (
        "> /tmp/x", "> out.txt; ls", "case $1 in a) > out.txt;; esac", "ls; 2>&1",
        "< pm/ledger.jsonl", "ls; < pm/ledger.jsonl", "> /dev/null",
        "> notes.md; cat > b.md <<'E'\nrm f\nE",
    ):
        assert judged(h, line)[0] == "", line
    assert judged(h, "> f; rm g")[0] == judged(h, "> f && rm g")[0] == "deny"
    for toks, words in (
        ([(True, ">"), (False, "f"), (True, ";"), (False, "ls")], [[], ["ls"]]),
        ([(True, ">&"), (False, "1"), (True, ";"), (False, "ls")], [["ls"]]),
        ([(True, "<"), (False, "f")], []),
    ):
        got: list[list[str]] = [
            c.words for pipe in h.hook.guard.shell.pipelines(toks, []) for c in pipe
        ]
        assert got == words, toks
    with tempfile.TemporaryDirectory() as d:  # a teammate's line
        repo: str = os.path.realpath(d)
        for bad in ("> out.txt", "ls; > out.txt", "> /tmp/x; cp a /tmp/b",
                    "cp a /tmp/b; > /tmp/x", "cp a /tmp/b; ! > /tmp/x",
                    "if > /tmp/x; then cp a /tmp/b; fi"):
            assert h.hook.guard.team.why(bad, repo, repo), bad
        for good in ("> /tmp/x; ls", "for f do cat $f; done",
                     "for f in a b; do cat $f; done > /tmp/l; cp /tmp/l /tmp/m",
                     "if true; then ls; fi > /tmp/l; cp /tmp/l /tmp/m"):
            assert h.hook.guard.team.why(good, repo, repo) == "", good


def test_guard_takes_an_odd_digit_for_no_heredoc() -> None:
    """The guard marks the body of heredoc n with a private character and n. A target
    of that character and a superscript two, a digit that int() refuses, is a file as
    any other. The words are read, never run."""
    h: ModuleType = _hook_module()
    mark: str = h.hook.guard.lexer.DOC
    for op, writes in (("<", False), (">", True)):
        toks: list[tuple[bool, str]] = [
            (False, "cat"), (True, op), (False, f"{mark}\u00b2")
        ]
        (pipe,) = h.hook.guard.shell.pipelines(toks, ["the body"])
        assert (pipe[0].bodies, pipe[0].writes) == ([], writes), op


def test_guard_reads_perl_options() -> None:  # T-650
    """The rest of a word after perl's -M, -I or -e is a value: -Mstrict writes no
    file. An -i in any other place still does."""
    h: ModuleType = _hook_module()
    for args in ("-Mstrict -ne 'print'", "-MList::Util -lne 1", "-Ilib -ne 1",
                 "-ne 'print if /x/'"):
        assert judged(h, f"perl {args} pm/ledger.jsonl")[0] == "", (
            args
        )
    for args in ("-Mstrict -i -pe 1", "-pi -e 1", "-pi.bak -Mstrict -e 1", "-wpi -e 1",
                 "-Mstrict -wpie 1", "-0777 -i -pe 1", "'-w -i' -pe 1", "'-p -i' -e 1",
                 "-0-i -pe 1"):
        assert (
            judged(h, f"perl {args} pm/ledger.jsonl")[0] == "ledger"
        ), args


def test_guard_too_long_to_read() -> None:  # T-650
    """A command over MAX_CMD: words of a text (a clean run, remove it) are no delete.
    It is still not passed, and a delete word still refuses it."""
    h: ModuleType = _hook_module()
    big: str = "x" * (h.hook.constants.MAX_CMD + 1)
    text: str = f"cat > d.json <<'EOF'\n{{\"a clean run, remove, prune\": \"{big}\"}}\nEOF"
    got: tuple[str, str] = judged(h, text)
    assert got[0] == "unread" and "(too long to read, use the Write tool)" in got[1], got
    for c in (
        "rm f", "rimraf x", "rsync -a --delete a/ b/", "git clean -fd",
        "git -C d clean -fdx", "git worktree prune", "git worktree remove --force w",
        "find . -delete", "python3 -c 'import os; os.remove(1)'",
        "python3 -c 'from os import remove; remove(1)'",
        "python3 -c 'import shutil; shutil.rmtree(1)'", "tar --remove-files -cf a d",
    ):
        assert is_delete(h, f"{c}; echo {big}"), c


def test_guard_keeps_a_file_named_as_the_ledger() -> None:  # T-650
    """A copy onto <any folder>/pm/ledger.jsonl is refused, also into a new folder: a
    link or an earlier copy on the line may make that folder the repo's own pm."""
    h: ModuleType = _hook_module()
    for c in (
        "cp pm/ledger.jsonl /tmp/new/pm/", "mv a/ledger.jsonl /tmp/new/pm/",
        "cp -t pm a/ledger.jsonl /tmp/new/pm/", "rsync pm/ledger.jsonl host:proj/pm/",
        "cp -R /tmp/l/pm /tmp/new/ && cp a/ledger.jsonl /tmp/new/pm/",
        "mv /tmp/new/pm y; ln -s $PWD/pm /tmp/new/pm; cp a/ledger.jsonl /tmp/new/pm/",
    ):
        assert judged(h, c)[0] == "ledger", c


def test_handoff_search_ends_in_time() -> None:  # T-650
    """Without pm/ the search for a handoff file walks the project: it ends after
    WALK_TIME, with what it has found."""
    from unittest import mock

    h: ModuleType = _hook_module()
    s: ModuleType = h.hook.session
    hook_compact: ModuleType = h.hook.compact
    pat: re.Pattern[str] = re.compile(r"handoff-(\w+)\.md")
    clock: list[float] = [0.0]
    seen: list[str] = []

    def walk(root: str) -> Iterator[tuple[str, list[str], list[str]]]:
        """A project of 1,000 folders that takes 0.1 s for each."""
        for k in range(1000):
            clock[0] += 0.1
            seen.append(root)
            yield root, [], ["handoff-a.md"] if k == 0 else []

    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "handoff-a.md").write_text("", encoding="utf-8")
        with mock.patch.object(s.os, "walk", walk), mock.patch.object(
            s.time, "monotonic", lambda: clock[0]
        ):
            found: list[tuple[str, str, float]] = hook_compact._files(d, pat)
    assert [t for _, t, _ in found] == ["a"], found
    assert len(seen) < 50, f"{len(seen)} folders, 0.1 s each"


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

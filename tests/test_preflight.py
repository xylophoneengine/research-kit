"""Self-check for preflight.zotero_running across platforms (T-198, GitHub #1)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

REPO: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src" / "research_kit" / "tools"))
import preflight  # noqa: E402

TASK: str = "zotero.exe                   4242 Console    1    310,000 K\n"


def done(rc: int, out: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], rc, out, "")


GOOD: dict[str, str] = {
    "ZOTERO_API_KEY": "", "ZOTERO_LOCAL": "true", "ZOTERO_SEARCH_BACKEND": "sqlite",
}


class Config(unittest.TestCase):
    """The whole run on made-up config files; no request leaves the test."""

    def verdict(
        self, server: dict[str, object] | None, protocol: str = "webdav",
        **env: str,
    ) -> tuple[int, str]:
        """(exit code, output) with `server` as Claude Code's zotero server (None:
        its config has none) and the desktop's file sync `protocol`."""
        with tempfile.TemporaryDirectory() as d:
            home: Path = Path(d)
            prof: Path = home / ".zotero/zotero/x.default"
            prof.mkdir(parents=True)
            (prof / "prefs.js").write_text(
                f'user_pref("extensions.zotero.sync.storage.protocol", "{protocol}");\n'
            )
            cfg: Path = home / ".config/zotero-mcp"
            cfg.mkdir(parents=True)
            (cfg / "config.json").write_text(
                '{"local_api": {"granted": true, "key": "k"}}'
            )
            if server is not None:
                (home / ".claude.json").write_text(
                    json.dumps({"mcpServers": {"zotero": server}})
                )
            out: io.StringIO = io.StringIO()
            with mock.patch.object(preflight, "HOME", home), \
                    mock.patch.object(preflight.Path, "cwd", return_value=home), \
                    mock.patch.object(preflight, "zotero_running", return_value=True), \
                    mock.patch.object(preflight, "get", return_value=(200, b"[]")), \
                    mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(sys, "argv", ["preflight.py"]), \
                    contextlib.redirect_stdout(out):
                return preflight.main(), out.getvalue()

    def line(self, text: str, name: str) -> str:
        return next(x for x in text.splitlines() if x.split()[1:2] == [name])

    def test_files_to_zotero_org_fail_in_every_tool(self) -> None:
        for server2 in (None, {"env": GOOD}):  # files that would go to zotero.org
            rc, out = self.verdict(server2, "zotero", RK_HARNESS="codex")
            self.assertEqual(rc, 1, out)
            self.assertTrue(self.line(out, "sync-target").startswith("FAIL"), out)


# every module of rk is loaded where Path.home() raises, then the viewer's files are used
HOMELESS: str = """\
import importlib, pathlib, sys

def no_home(*_):
    raise RuntimeError("Could not determine home directory.")

pathlib.Path.home = classmethod(no_home)
src = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(src))
for part in ("scripts", "tools"):
    for f in sorted((src / "research_kit" / part).rglob("*.py")):
        name = ".".join(f.relative_to(src).with_suffix("").parts)
        importlib.import_module(name.replace(".__init__", ""))
from research_kit.scripts.ledger import trace
from research_kit.scripts.ledger.viewer import running
assert running.write_in_state_dir("x", "y") is None
assert running._read_states(prune=True) == []
assert trace.visits.Visits(running.STATE_DIR, src).since() == ""
"""


class NoHome(unittest.TestCase):
    """Windows names no home folder when USERPROFILE is not set."""

    def test_rk_loads_without_a_home(self) -> None:
        """In a child, as this process has loaded the modules already."""
        p: subprocess.CompletedProcess[str] = subprocess.run(
            [sys.executable, "-I", "-c", HOMELESS, str(REPO / "src")],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(p.returncode, 0, p.stderr)


if __name__ == "__main__":
    unittest.main()

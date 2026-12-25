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

NO_TASKS: str = "INFO: No tasks are running which match the specified criteria.\n"
TASK: str = "zotero.exe                   4242 Console    1    310,000 K\n"


def done(rc: int, out: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], rc, out, "")


class ZoteroRunning(unittest.TestCase):
    def test_windows_uses_tasklist(self) -> None:
        with mock.patch.object(preflight.sys, "platform", "win32"):
            for out, want in ((TASK, True), (NO_TASKS, False)):
                with mock.patch.object(
                    preflight.subprocess, "run", return_value=done(0, out)
                ) as run:
                    self.assertIs(preflight.zotero_running(), want)
                    self.assertEqual(run.call_args.args[0][0], "tasklist")

    def test_posix_uses_pgrep(self) -> None:
        with mock.patch.object(preflight.sys, "platform", "darwin"):
            for rc, want in ((0, True), (1, False)):
                with mock.patch.object(
                    preflight.subprocess, "run", return_value=done(rc)
                ) as run:
                    self.assertIs(preflight.zotero_running(), want)
                    self.assertEqual(run.call_args.args[0][0], "pgrep")

    def test_missing_tool_is_none(self) -> None:
        with mock.patch.object(
            preflight.subprocess, "run", side_effect=FileNotFoundError
        ):
            self.assertIsNone(preflight.zotero_running())


GOOD: dict[str, str] = {
    "ZOTERO_API_KEY": "", "ZOTERO_LOCAL": "true", "ZOTERO_SEARCH_BACKEND": "sqlite",
}


class LocalApi(unittest.TestCase):
    def test_a_proxy_is_not_asked_for_the_local_zotero(self) -> None:
        class Ok(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                pass

        server: HTTPServer = HTTPServer(("127.0.0.1", 0), Ok)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url: str = f"http://127.0.0.1:{server.server_address[1]}/api"
            dead: str = "http://127.0.0.1:9"  # a proxy that answers nobody
            # The rest stays: without SystemRoot Windows cannot start OpenSSL.
            proxies: dict[str, str] = {"http_proxy": dead, "no_proxy": ""}
            with mock.patch.dict(os.environ, proxies), \
                    mock.patch.object(preflight, "LOCAL_API", url):
                self.assertEqual(preflight.get(f"{url}/items")[0], 200)
        finally:
            server.shutdown()
            server.server_close()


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

    def test_no_claude_code_config_is_a_warning(self) -> None:
        """Codex, opencode and Vibe keep the server in a config of their own: the
        shell cannot see it, so the MCP step decides, and the output says so."""
        for env in ({"RK_HARNESS": "codex"}, {"RK_HARNESS": "codex",
                                              "ZOTERO_API_KEY": "secret"}):
            rc, out = self.verdict(None, **env)
            row: str = self.line(out, "mcp-config")
            self.assertTrue(row.startswith("WARN"), out)
            self.assertIn("MCP step", row)
            self.assertIn("no write before", row)
            self.assertEqual(  # an exported key is named, never shown
                "the shell exports ZOTERO_API_KEY: a server that does not mask it "
                "is hybrid" in row, "ZOTERO_API_KEY" in env, row)
            # a teammate's brief gets the verdict line alone: it must say so itself
            self.assertIn(
                "VERDICT: OK (shell side, MCP mode and web key unchecked)", out
            )
            self.assertEqual(rc, 0)
            self.assertNotIn("secret", out)
            # the storage rule: local mode without web credentials, else stop
            for rule in ("'**Mode:** local'", "'Web API credentials: not set'", "STOP"):
                self.assertIn(rule, out)

    def test_a_wrong_setting_fails_only_under_claude_code(self) -> None:
        """The file is Claude Code's: for another tool its lines are warnings that say
        so, and the verdict still names what stays unchecked."""
        bad: list[tuple[dict[str, object], dict[str, str], str]] = [
            ({"env": {**GOOD, "ZOTERO_API_KEY": "secret"}}, {}, "mcp-key-mask"),
            ({"env": {**GOOD, "ZOTERO_LOCAL": "false"}}, {}, "mcp-local"),
            ({"env": {"ZOTERO_LOCAL": "true"}}, {"ZOTERO_API_KEY": "secret"},
             "mcp-key-mask"),
        ]
        for server, env, name in bad:
            rc, out = self.verdict(server, RK_HARNESS="claude-code", **env)
            self.assertEqual(rc, 1, out)
            self.assertTrue(self.line(out, name).startswith("FAIL"), out)
            self.assertIn("VERDICT: ASK_USER", out)
            self.assertNotIn("secret", out)
            for tool in ("codex", "vibe"):
                rc, out = self.verdict(server, RK_HARNESS=tool, **env)
                self.assertEqual(rc, 0, out)
                row: str = self.line(out, name)
                self.assertTrue(row.startswith("WARN"), out)
                self.assertIn("Claude Code's config, not this tool's", row)
                self.assertNotIn("FAIL", out)
                self.assertIn(
                    "VERDICT: OK (shell side, MCP mode and web key unchecked)", out)
                self.assertNotIn("secret", out)

    def test_files_to_zotero_org_fail_in_every_tool(self) -> None:
        for server2 in (None, {"env": GOOD}):  # files that would go to zotero.org
            rc, out = self.verdict(server2, "zotero", RK_HARNESS="codex")
            self.assertEqual(rc, 1, out)
            self.assertTrue(self.line(out, "sync-target").startswith("FAIL"), out)

    def test_right_config_passes(self) -> None:
        rc, out = self.verdict({"env": GOOD}, RK_HARNESS="claude-code")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("WARN", out)
        self.assertNotIn("FAIL", out)
        self.assertIn("VERDICT: OK (shell side). ", out)

    def test_claude_codes_config_says_nothing_about_another_tool(self) -> None:
        """Right settings in Claude Code's file: the tool in use has its own server,
        so its mode and web key stay unchecked, in the row and in the verdict."""
        for tool in ("codex", "opencode", "vibe", "none"):
            rc, out = self.verdict(
                {"env": GOOD}, RK_HARNESS=tool, ZOTERO_API_KEY="secret")
            self.assertEqual(rc, 0, out)
            row: str = self.line(out, "mcp-config")
            self.assertTrue(row.startswith("WARN"), out)
            self.assertNotIn("no zotero server", row)  # there is one
            self.assertIn("the shell exports ZOTERO_API_KEY", row)
            self.assertIn(
                "VERDICT: OK (shell side, MCP mode and web key unchecked)", out)
            self.assertNotIn("secret", out)

    def test_toolsearch_only_under_claude_code(self) -> None:
        for tool in ("claude-code", "codex", "opencode", "vibe", "none"):
            _, out = self.verdict({"env": GOOD}, RK_HARNESS=tool)
            self.assertEqual("ToolSearch" in out, tool == "claude-code", tool)
            self.assertIn("zotero_write_capabilities()", out)
        _, out = self.verdict({"env": GOOD}, CLAUDE_CODE_SESSION_ID="s")
        self.assertIn("ToolSearch", out)


if __name__ == "__main__":
    unittest.main()

"""Self-check for preflight.zotero_running across platforms (T-198, GitHub #1)."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))  # -I drops the script dir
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


if __name__ == "__main__":
    unittest.main()

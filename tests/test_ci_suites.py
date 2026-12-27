"""The list GitHub shows for a failed suite (scripts/ci_suites.py, T-614).

Run: python3 -I tests/test_ci_suites.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import ci_suites  # noqa: E402


def test_fail_colon_lines_are_counted_and_shown() -> None:
    """test-release-check.sh prints `FAIL: <name>`: each counts, and shows with
    the lines after it, like `FAIL <name>`."""
    text: str = "\n".join([
        "FAIL: first gate case (exit 0, want 1, pattern x)",
        "    what the gate said",
        "FAIL second: why",
        "FAIL: third",
        "test-release-check: 3 passed, 3 failed",
    ])
    got: list[str] = ci_suites.digest("scripts/test-release-check.sh", 1, 5, text)
    assert got[1] == (
        "  3 failed: first gate case (exit 0, want 1, pattern x), second, third"
    ), got
    assert got[2:4] == [
        "  FAIL: first gate case (exit 0, want 1, pattern x)",
        "      what the gate said",
    ], got
    assert not any("did not run to its end" in line for line in got), got


def test_a_suite_ends_before_the_job_does() -> None:
    """Past END a suite is stopped at once, so that the list is written before GitHub
    stops the whole job."""
    old: float = ci_suites.END
    with tempfile.TemporaryDirectory() as d:
        suite: Path = Path(d) / "test_sleeps.py"
        suite.write_text("import time\ntime.sleep(5)\n", encoding="utf-8")
        ci_suites.END = 0.0
        try:
            rc: int | None = ci_suites.run_suite(str(suite))[1]
        finally:
            ci_suites.END = old
    assert rc is None, rc


def test_the_list_names_both_temp_folders() -> None:
    """What Windows says and what Python uses, each entry (DB-368); a question that
    fails costs its answer, not the list."""
    with mock.patch.object(tempfile, "tempdir", "/of/python"):
        with mock.patch.object(ci_suites.windows, "temp_folders",
                               return_value=["/of/windows", "/of/user"]):
            line: str = ci_suites.temps()
        with mock.patch.object(ci_suites.windows, "temp_folders",
                               side_effect=AttributeError("no such call")):
            broken: str = ci_suites.temps()
    assert all(x in line for x in ("/of/windows", "/of/user", "/of/python")), line
    assert "no such call" in broken and "/of/python" in broken, broken
    assert "\n" not in line + broken


def test_a_fault_in_the_chain_does_not_stop_the_run() -> None:
    """No bash, or a Python that fails, costs the answer (DB-361), not the list."""
    with mock.patch.object(ci_suites, "bash", return_value="/no/such/bash"):
        no_bash: str = ci_suites.chain()
    with mock.patch.object(ci_suites, "CHAIN_PY", "raise SystemExit('broken')"):
        no_python: str = ci_suites.chain()
    assert no_bash.count("FileNotFoundError") == 2, no_bash
    assert no_python.count("broken") == 2, no_python
    assert "\n" not in no_bash + no_python


if __name__ == "__main__":
    test_a_fault_in_the_chain_does_not_stop_the_run()
    print("PASS test_a_fault_in_the_chain_does_not_stop_the_run")
    test_the_list_names_both_temp_folders()
    print("PASS test_the_list_names_both_temp_folders")
    test_fail_colon_lines_are_counted_and_shown()
    print("PASS test_fail_colon_lines_are_counted_and_shown")
    test_a_suite_ends_before_the_job_does()
    print("PASS test_a_suite_ends_before_the_job_does")

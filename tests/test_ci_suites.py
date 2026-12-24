"""The list GitHub shows for a failed suite (scripts/ci_suites.py, T-614).

Run: python3 -I tests/test_ci_suites.py
"""

from __future__ import annotations

import sys
from pathlib import Path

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


if __name__ == "__main__":
    test_fail_colon_lines_are_counted_and_shown()
    print("PASS test_fail_colon_lines_are_counted_and_shown")

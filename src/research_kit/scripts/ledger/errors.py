"""What rk says when something is wrong, and which rk wrote a line."""

from __future__ import annotations

import functools
import re
from pathlib import Path

from research_kit.scripts import harness, ledger

VERSION_RE: re.Pattern[str] = re.compile(  # bounded: int() refuses 4,300 digits
    r"(\d{1,9}(?:\.\d{1,9})*)(?:([+-])([0-9A-Za-z.-]{1,64}))?"
)
HINT: str = (
    "fix the line by hand outside Claude (agents' edits of the ledger are blocked)"
)
HINT_AGENT: str = (  # off Claude Code (DB-251, D-489): `fix_hint`
    "fix the line by hand, outside the agent (agents' edits of the ledger are blocked)"
)
NEWER: str = "a newer research-kit may have written it: update the plugin"  # D-217

SCRIPT: Path = Path(__file__).resolve()
KIT_VERSION: Path = SCRIPT.parents[2] / "VERSION"


class LedgerError(Exception):
    """User-facing error; str(e) is the whole message."""


class DuplicateId(LedgerError):
    """Two entries with one number: two computers logged it before a sync (D-642)."""


# ---- the kit that wrote a line, and what to do about a bad one ----------------------
@functools.cache
def kit_version() -> str:
    """The kit version from the core's VERSION file; 'unknown' if unreadable."""
    try:
        v: str = KIT_VERSION.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return "unknown"
    return v or "unknown"


def _version(v: str) -> tuple[tuple[int, ...], int, int, str] | tuple[()]:
    """A kit version as a key that sorts the way versions do (T-213): the dotted
    numbers first, then `-<suffix>` (a pre-release: below the release), no suffix,
    `+<suffix>` (a build after the release: above it, below the next number); two
    suffixes compare by the number they end in (none = 0), then by text. Returns
    () for a string that is neither form (never compared as newer)."""
    m: re.Match[str] | None = VERSION_RE.fullmatch(v)
    if m is None:
        return ()
    nums: tuple[int, ...] = tuple(map(int, m[1].split(".")))
    rank: int = {"-": 0, None: 1, "+": 2}[m[2]]
    tail: re.Match[str] | None = re.search(r"\d+$", m[3] or "")
    return nums, rank, int(tail[0]) if tail else 0, m[3] or ""


def is_newer(kit: object) -> bool:
    """Whether `kit`, the stamp of a line, is a version above the one of this rk."""
    mine: tuple[tuple[int, ...], int, int, str] | tuple[()] = _version(
        kit_version())
    return isinstance(kit, str) and bool(mine) and _version(kit) > mine


def fix_hint() -> str:
    """The hand-fix hint of a bad ledger line: HINT (it names Claude) under Claude
    Code only, else HINT_AGENT (DB-251; D-489: none too)."""
    return HINT if harness.detect_loadable() == "claude-code" else HINT_AGENT


def hint_for(kit: object) -> str:
    """The upgrade hint when `kit` (a line's `kit` stamp) is newer than this rk,
    else the plain hand-fix hint (DB-124 m3)."""
    return NEWER if is_newer(kit) else fix_hint()


def bad_line(n: int, what: str, hint: str | None = None) -> LedgerError:
    """The error of ledger line `n`: what is wrong with it and what to do."""
    return LedgerError(
        f"{ledger.constants.LEDGER_REL}:{n}: {what}; {hint or fix_hint()}"
    )

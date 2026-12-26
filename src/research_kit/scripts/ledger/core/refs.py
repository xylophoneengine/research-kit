"""How a file name in an entry is written (a ref).

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import posixpath
import re
from pathlib import Path

from research_kit.scripts import ledger

NON_PATH_RE: re.Pattern[str] = re.compile(r"^(doi|arxiv):", re.I)


def is_path(ref: str) -> bool:
    """A ref that names a file or folder (not a URL, not doi:...)."""
    return "://" not in ref and not NON_PATH_RE.match(ref)


def is_outside(ref: str) -> bool:
    """A stored path ref that breaks in a clone: absolute, or above the root.
    On Windows also /x (rooted, no drive) and C:x (a drive prefix): `repo / ref`
    leaves the repo for both, though Path.is_absolute() is False for them."""
    return is_path(ref) and (
        Path(ref).is_absolute()
        or ref.startswith("/")
        or (ledger.constants.WINDOWS and re.match(r"[A-Za-z]:", ref) is not None)
        or posixpath.normpath(ref).split("/")[0] == ".."
    )


def under_pm(ref: str) -> bool:
    """`ref` lies under pm/ (design I7)."""
    p: str = posixpath.normpath(ref)
    return p == "pm" or p.startswith("pm/")


def norm_ref(ref: str) -> str:
    """A path ref in one spelling (`./pm//x/../y/` -> `pm/y/`, a trailing /
    kept); a URL, doi:... or an empty ref as given (bughunt L1)."""
    if not ref or not is_path(ref):
        return ref
    n: str = posixpath.normpath(ref)
    return n + "/" if ref.endswith("/") and n not in (".", "/") else n

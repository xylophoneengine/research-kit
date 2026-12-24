"""Runs a Python program on a slow clock: `python3 -I test-patient.py <file> <args>`.

rk gives up on a git, ps, recall or input that takes longer than a few seconds. The
suites test what rk does with the answer, so on a slow machine they must wait for it:
they start rk through this file, and each limit of rk lasts SLOWER times as long. It
names no limit of rk, only the clock and the waits of Python they are made of. A row that
tests a limit itself sets REAL_LIMITS=1.
"""

from __future__ import annotations

import os
import runpy
import select
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

SLOWER: int = 30  # 2 s become a minute


def slow_down() -> None:
    # subprocess counts its timeouts on this clock too: it is not loaded yet
    assert "subprocess" not in sys.modules
    clock: Callable[[], float] = time.monotonic
    join: Callable[..., None] = threading.Thread.join
    wait: Callable[..., Any] = select.select

    def slow_join(self: threading.Thread, timeout: float | None = None) -> None:
        join(self, None if timeout is None else timeout * SLOWER)

    def slow_select(r: Any, w: Any, x: Any, timeout: float | None = None) -> Any:
        return wait(r, w, x, None if timeout is None else timeout * SLOWER)

    setattr(time, "monotonic", lambda: clock() / SLOWER)
    setattr(threading.Thread, "join", slow_join)
    setattr(select, "select", slow_select)


if __name__ == "__main__":
    if not os.environ.get("REAL_LIMITS"):
        slow_down()
    sys.argv = sys.argv[1:]
    runpy.run_path(sys.argv[0], run_name="__main__")

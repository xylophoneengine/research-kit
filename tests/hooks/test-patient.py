"""Runs a Python program on a slow clock: `python3 -I test-patient.py <file> <args>`.

rk gives up on a git, ps, recall or input that takes longer than a few seconds. The
suites test what rk does with the answer, so on a slow machine they must wait for it:
they start rk through this file, and each limit of rk lasts SLOWER times as long. It
names no limit of rk, only the clock and the waits of Python they are made of. A row that
tests a limit itself sets REAL_LIMITS=1, or RK_LIMIT, the seconds a hook then gives an rk
or git (RK_TIMEOUT in hook/base.py), so small that it is short here too.

HUNG names a file of the suite. Each time even the long limit runs out, it grows by a
byte. Once may be chance on a slow machine; from the third time on the limits are the
real ones: something hangs, and the suite is to say so in minutes. A row that lets a
limit run out on purpose sets HUNG= (empty): it leaves no such file and heeds none.
"""

from __future__ import annotations

import importlib
import os
import runpy
import select
import signal
import sys
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

SLOWER: int = 10  # 2 s become 20
HUNG: str = os.environ.get("HUNG", "")


def hangs() -> bool:
    return bool(HUNG) and os.path.exists(HUNG) and os.path.getsize(HUNG) >= 3


def slow_down() -> None:
    # subprocess counts its timeouts on this clock too: it is not loaded yet
    assert "subprocess" not in sys.modules
    clock: Callable[[], float] = time.monotonic
    join: Callable[..., None] = threading.Thread.join
    wait: Callable[..., Any] = select.select
    kill: Callable[[int, int], None] = os.kill
    # the real time and the slow one when the speed last changed, and the speed
    since: list[float] = [clock(), clock(), SLOWER]

    def now() -> float:
        return since[1] + (clock() - since[0]) / since[2]

    def ran_out() -> None:
        if HUNG:
            with open(HUNG, "a", encoding="utf-8") as f:
                f.write("x")
        if hangs():
            since[:] = [clock(), now(), 1]

    def slow_join(self: threading.Thread, timeout: float | None = None) -> None:
        join(self, None if timeout is None else timeout * since[2])
        if self.is_alive():
            ran_out()

    def slow_select(
        r: Iterable[object], w: Iterable[object], x: Iterable[object],
        timeout: float | None = None,
    ) -> tuple[list[object], list[object], list[object]]:
        return wait(r, w, x, None if timeout is None else timeout * since[2])

    if hasattr(signal, "setitimer"):  # the alarm that bounds a part of the state file
        alarm: Callable[..., Any] = signal.setitimer

        def slow_alarm(which: int, seconds: float, interval: float = 0) -> Any:
            return alarm(which, seconds * since[2], interval)

        setattr(signal, "setitimer", slow_alarm)

    def late_kill(pid: int, sig: int) -> None:  # so subprocess ends what is too late
        kill(pid, sig)
        if sig == 9:
            ran_out()

    setattr(time, "monotonic", now)
    setattr(threading.Thread, "join", slow_join)
    setattr(select, "select", slow_select)
    setattr(os, "kill", late_kill)


if __name__ == "__main__":
    if not os.environ.get("REAL_LIMITS") and not hangs():
        slow_down()
    sys.argv = sys.argv[1:]
    if not os.environ.get("RK_LIMIT"):
        runpy.run_path(sys.argv[0], run_name="__main__")
        sys.exit()
    rk: dict[str, Any] = runpy.run_path(sys.argv[0], run_name="rk")
    base: Any = importlib.import_module("research_kit.scripts.hook.base")
    base.RK_TIMEOUT = float(os.environ["RK_LIMIT"])
    sys.exit(rk["main"]())

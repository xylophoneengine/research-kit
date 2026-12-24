"""The viewers that run on this computer: who holds a port, the file each keeps in
STATE_DIR, and what rk ui --status and rk ui --statusline print of them.
"""

from __future__ import annotations

import contextlib
import json
import os
import select
import socket
import stat
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from research_kit.scripts.ledger import core

# One <port>.json per running viewer, for --status and --statusline.
STATE_DIR: Path = Path.home() / ".cache" / "research-kit" / "ui"
RK_PATH_FILE: str = "rk_path"  # in STATE_DIR: absolute path of rk.py, one line
STATE_BYTES: int = 1 << 16  # a state file is a few hundred bytes; read at most this
MAX_REPO_CHARS: int = 4096  # longest repo path --status will print

# ---- who holds a port ---------------------------------------------------------------

PROBE_BYTES: int = 1 << 20  # read at most this much of a holder's answer
PROBE_SECONDS: float = 2.0  # one deadline over connect and all reads


def port_taken(port: int) -> bool:
    """Something answers on 127.0.0.1:port. Catches a 0.0.0.0 listener, which
    SO_REUSEADDR lets a 127.0.0.1 bind shadow on macOS; SO_REUSEADDR itself stays
    on so a restart does not fail on the last run's TIME_WAIT sockets."""
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
    except (OSError, OverflowError, ValueError):
        return False
    return True


def _first_bytes(port: int, enough: int) -> bytes:
    """The start of what 127.0.0.1:port answers to GET /api/ledger, up to more than
    `enough` bytes of the body; b"" on any failure. A raw socket, so no redirect is
    followed and the one deadline (PROBE_SECONDS, checked between reads, each waits at
    most for what is left of it) also covers a holder that drips header bytes."""
    deadline: float = time.monotonic() + PROBE_SECONDS
    buf: bytearray = bytearray()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1) as s:
            s.sendall(
                f"GET /api/ledger HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode()
            )
            while len(buf) < PROBE_BYTES:
                left: float = deadline - time.monotonic()
                if left <= 0:
                    return b""
                s.settimeout(left)
                chunk: bytes = s.recv(65536)
                buf += chunk
                end: int = buf.find(b"\r\n\r\n")
                if not chunk or (end >= 0 and len(buf) > end + 4 + enough):
                    break
    except (OSError, OverflowError, ValueError):
        return b""
    return bytes(buf)


def is_viewer_of(port: int, repo: Path) -> bool:
    """True if 127.0.0.1:port answers GET /api/ledger like a viewer of `repo`.

    The holder is untrusted and nothing it sends is kept: the answer must be a
    200 whose body starts with the exact bytes our own payload() would start
    with for this repo (`{"repo": "<str(repo)>"` then `,` or `}`). Any failure is
    False."""
    want: bytes = b'{"repo": ' + json.dumps(str(repo)).encode()
    answer: bytes = _first_bytes(port, len(want))
    body: bytes = answer.partition(b"\r\n\r\n")[2]
    return (
        answer.startswith(b"HTTP/1.")
        and answer[8:13] == b" 200 "
        and body.startswith((want + b",", want + b"}"))
    )


def port_taken_message(port: int, ours: bool) -> str:
    """One of two texts built only from our own values, never the holder's. The
    second makes no claim about the holder: it also covers a slow or broken
    viewer of this repo and a path spelled differently."""
    if ours:
        return (
            "a ledger viewer for this repo already runs at "
            f"http://127.0.0.1:{port}/; pick another --port for a second one"
        )
    return (
        f"127.0.0.1:{port} is taken, and what holds it was not confirmed "
        "as this repo's ledger viewer; pick another --port"
    )


# ---- the files in STATE_DIR ---------------------------------------------------------


def _own_private_dir(d: Path) -> bool:
    """d is a real directory (no symlink) owned by us and not group or world
    writable."""
    try:
        st: os.stat_result = os.lstat(d)
    except OSError:
        return False
    if not stat.S_ISDIR(st.st_mode):
        return False
    if not hasattr(os, "getuid"):  # no uids or modes to check (Windows)
        return True
    return st.st_uid == os.getuid() and not st.st_mode & 0o022


def _state_dir_ok() -> bool:
    """STATE_DIR and its parent are own, private directories (see
    _own_private_dir; whoever can write the parent can swap STATE_DIR): only then
    are files in STATE_DIR written or trusted. The parent's parent (~/.cache) is
    not judged."""
    return _own_private_dir(STATE_DIR.parent) and _own_private_dir(STATE_DIR)


def _mkdir_private(d: Path) -> None:
    """Create d with mode 0700 whatever the umask; an existing d is left as is."""
    try:
        os.mkdir(d, 0o700)
    except FileExistsError:
        return
    os.chmod(d, 0o700)


def write_in_state_dir(name: str, text: str) -> Path | None:
    """STATE_DIR/<name> = text (mode 0600): a temp file created exclusively and
    without following a symlink, in the same dir, then os.replace. A leftover at
    the temp name (a crash, a reused pid, a planted link) is unlinked first, not
    followed. The file holds os.fsencode(text), so a path the locale cannot encode
    is written as the file system has it. None if the dirs are not ours or private,
    or on any error; no temp file stays."""
    try:
        data: bytes = os.fsencode(text)  # before the create: nothing to clean up
        cache: Path = STATE_DIR.parent.parent  # ~/.cache: private if we create it
        cache.parent.mkdir(parents=True, exist_ok=True)
        for d in (cache, STATE_DIR.parent, STATE_DIR):
            _mkdir_private(d)
        if not _state_dir_ok():
            return None
        tmp: Path = STATE_DIR / f".{name}.{os.getpid()}.tmp"
        flags: int = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        tmp.unlink(missing_ok=True)  # first: on Windows O_EXCL follows a dangling link
        fd: int = os.open(tmp, flags, 0o600)
        final: Path = STATE_DIR / name
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, final)
        except OSError:
            tmp.unlink(missing_ok=True)  # ours: created O_EXCL above
            raise
    except (OSError, ValueError):
        return None
    return final


def write_state(port: int, repo: Path) -> Path | None:
    """Write STATE_DIR/<port>.json ({"pid", "port", "repo"}) for --status and
    --statusline; None (the caller says so) if that fails. Also STATE_DIR/rk_path,
    the path of rk.py, one line, so a status line command can
    find rk.py on any install; never removed, the next viewer start rewrites it;
    a failure there is silent."""
    final: Path | None = write_in_state_dir(
        f"{port}.json",
        json.dumps({"pid": os.getpid(), "port": port, "repo": str(repo)}),
    )
    if final is not None:
        rk: Path = Path(__file__).resolve().parents[2] / "rk.py"
        write_in_state_dir(RK_PATH_FILE, f"{rk}\n")
    return final


def read_small(f: Path, most: int = STATE_BYTES) -> bytes | None:
    """Content of a regular file of at most `most` bytes, else None. A symlink is
    not followed and a FIFO or device is never read, so this cannot block."""
    flags: int = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    if not hasattr(os, "O_NOFOLLOW") and f.is_symlink():  # Windows
        return None
    try:
        fd: int = os.open(f, flags | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data: bytes = os.read(fd, most + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    return data if len(data) <= most else None


def _pid_alive(pid: int) -> bool:
    """Whether a process `pid` runs, whoever owns it; always true on Windows."""
    if pid <= 0:  # os.kill(0, 0) would address a whole process group
        return False
    if sys.platform == "win32":  # os.kill terminates the process there
        return True  # ponytail: no liveness check on Windows; --status still probes
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True  # it exists, another user owns it
    except (OSError, OverflowError):
        return False
    return True


def _valid_state(d: object, name: str) -> tuple[int, int, str] | None:
    """(port, pid, repo) if `d` is the content of the state file `name`: a dict
    with pid (1 to 2**31-1) and port (1 to 65535) as real ints (no bool) and a
    printable repo of 1 to MAX_REPO_CHARS chars, stored as <port>.json."""
    if not isinstance(d, dict):
        return None
    pid, port, repo = d.get("pid"), d.get("port"), d.get("repo")
    if type(pid) is not int or type(port) is not int or not isinstance(repo, str):
        return None
    if not (0 < pid < 2**31 and 0 < port < 65536 and name == f"{port}.json"):
        return None
    if not (0 < len(repo) <= MAX_REPO_CHARS and repo.isprintable()):
        return None
    return port, pid, repo


def _read_states(prune: bool) -> list[tuple[int, int, str]]:
    """(port, pid, repo) of every valid state file (see _valid_state) with a live
    pid, sorted by port. Nothing is read from a directory that is not ours and
    private. prune: delete the file of a dead pid (our own stale file). Nothing
    is probed here."""
    out: list[tuple[int, int, str]] = []
    if not _state_dir_ok():
        return out
    for f in STATE_DIR.glob("*.json"):
        try:
            d: object = json.loads(read_small(f) or b"null")
        except (ValueError, RecursionError):
            continue
        valid: tuple[int, int, str] | None = _valid_state(d, f.name)
        if valid is None:
            continue
        if _pid_alive(valid[1]):
            out.append(valid)
        elif prune:
            with contextlib.suppress(OSError):
                f.unlink()
    return sorted(out)


# ---- rk ui --status, rk ui --statusline ---------------------------------------------


def say(text: str) -> None:
    """Print to stdout; what the terminal cannot encode becomes "?" (DB-73)."""
    enc: str = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(text.encode(enc, "replace").decode(enc), flush=True)


def print_status() -> int:
    """One line per live viewer, `<port>  <repo>`, by port; else `no viewer runs`.
    Live: typed state file, live pid, and the port confirmed as a viewer of that
    repo (probed in parallel). The repo shown is the state file's, never the
    port holder's."""
    states: list[tuple[int, int, str]] = _read_states(prune=True)
    with ThreadPoolExecutor(max_workers=max(1, len(states))) as pool:
        ok: list[bool] = list(
            pool.map(
                is_viewer_of, [s[0] for s in states], [Path(s[2]) for s in states]
            )
        )
    lines: list[str] = [f"{s[0]}  {s[2]}" for s, good in zip(states, ok) if good]
    say("\n".join(lines) if lines else "no viewer runs")
    return 0


def _waiting(fd: int) -> bytes | None:
    """What lies ready in the pipe `fd`, after half a second at most. None for an open
    pipe nobody writes to: no wait for its end."""
    got: list[bytes] = []

    def read() -> None:
        """Takes what is there; no wait for EOF."""
        with contextlib.suppress(OSError):
            got.append(os.read(fd, 1 << 20))

    if sys.platform == "win32":  # select takes only sockets there
        t: threading.Thread = threading.Thread(target=read, daemon=True)
        t.start()
        t.join(0.5)
    else:
        with contextlib.suppress(OSError):
            if select.select([fd], [], [], 0.5)[0]:
                read()
    return got[0] if got else None


def _stdin_dir() -> Path | None:
    """workspace.current_dir or cwd of the JSON a status line command gets on
    stdin (Claude Code pipes it); None for a tty, no data, or anything else."""
    if sys.stdin is None or sys.stdin.isatty():
        return None
    raw: str | bytes | None
    try:
        fd: int = sys.stdin.fileno()
    except (OSError, ValueError):  # not a real file descriptor (a test double)
        raw = sys.stdin.read(1 << 20)
    else:
        raw = _waiting(fd)
    try:
        data: object = json.loads(raw or "null")
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    ws: object = data.get("workspace")
    d: object = ws.get("current_dir") if isinstance(ws, dict) else None
    d = d or data.get("cwd")
    return Path(d) if isinstance(d, str) and d else None


def print_statusline(repo_arg: Path | None) -> int:
    """Print `🔍rk:<port>` (lowest port, wrapped in an OSC 8 hyperlink to
    http://127.0.0.1:<port>/) if a state file of the repo here has a live pid,
    else nothing. For a status line script: no probe, no network, never an error
    text, exit 0 always."""
    try:
        start: Path = repo_arg or _stdin_dir() or Path.cwd()
        repo: Path = core.model.find_repo(start, explicit=repo_arg is not None)
        # ponytail: pid alive only, so a reused pid could show a stale port;
        # `--status` does the real check.
        ports: list[int] = [
            port for port, _pid, r in _read_states(prune=False) if r == str(repo)
        ]
        if ports:  # an OSC 8 terminal link to our own port; plain text elsewhere
            link: str = f"\x1b]8;;http://127.0.0.1:{ports[0]}/\x1b\\"
            print(f"{link}🔍rk:{ports[0]}\x1b]8;;\x1b\\", end="", flush=True)
    except Exception:  # a status line must stay quiet, whatever went wrong
        pass
    return 0

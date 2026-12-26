"""Local browser for pm/ledger.jsonl (rk ui): reads the ledger, writes only
the viewer notes and the inbox (DF-3).

Serves, from the derived index (entries.py), GET /api/entries (every entry with the few
fields a list needs), GET /api/entry (one entry whole, with its lines), GET /api/log
(the log, piece by piece) and GET /api/match (which entries hold a text, a file or a
commit) and GET /api/origin (which task made a file, its reason and its check).
Also GET /api/ledger (the whole ledger, read fresh per request), GET /api/diff
(read-only git for a recorded entry, diff.py), GET /api/notes (notes and inbox items),
GET /api/head (a change probe the open viewer polls),
GET /api/story (the project's evolution stage by stage, trace/data.py, from the
derived index: the status page the viewer opens on), GET /api/thread (one stage's
decisions, their work and the proof), GET /api/trace (what led to an entry and what
came of it), and the built frontend bundle in ../ui/dist on 127.0.0.1. The old pages
/story and /trace lead to the status page and to the trace's chart.
Writes go through entries/notes.py only: POST /api/notes/add, /api/notes/edit,
/api/notes/remove, /api/inbox/add and /api/inbox/withdraw, each behind
WRITE-GUARD (`_guard`): own Host and Origin, a same-origin fetch, a small JSON
body. POST /api/visit, behind the same guard, stores when the status page was last
open, in STATE_DIR. Never writes the ledger or STATUS.md, except for the repair of
a number that two computers used (`persistence.repair.end_doubles`), as every rk
command that reads the ledger.

GET_ROUTES and POST_ROUTES are the tables of addresses: a new one is a line there and a
function that gives the data (answers.py, diff.py). `Handler` checks each request and
sends the answers.

Usage:
  rk ui [--repo DIR] [--port N] [--no-open]
  rk ui --status       list running viewers
  rk ui --statusline   segment for a Claude Code status line

While serving it keeps ~/.cache/research-kit/ui/<port>.json (pid, port, repo)
for the two options above (running.py) and removes it on exit (SIGTERM included).
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import http.server
import json
import mimetypes
import re
import signal
import socketserver
import sys
import webbrowser
from collections.abc import Callable, Iterator, Mapping
from email.message import Message
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from types import FrameType, ModuleType
from typing import Any
from urllib.parse import quote, unquote

# started as a file, not as the installed command: Python then does not know the
# package this file is in. It is made known here, sys.path stays as it was
if not __package__:
    _kit: ModuleType = ModuleType("research_kit")
    _kit.__path__ = [str(Path(__file__).resolve().parents[3])]
    sys.modules.setdefault("research_kit", _kit)

from research_kit.scripts import constants, ledger
from research_kit.scripts.ledger import persistence, project, viewer
from research_kit.scripts.ledger.operations import entries
from research_kit.scripts.ledger.persistence import jsonl, sqlite

DIST: Path = Path(__file__).resolve().parents[3] / "ui" / "dist"
DEFAULT_PORT: int = 8765  # first port tried when no --port is given
PORT_TRIES: int = 10  # ports tried from DEFAULT_PORT upward without --port

# ---- the addresses ------------------------------------------------------------------

OLD_PAGES: tuple[str, ...] = ("/story", "/trace")  # once pages of their own
# address: its answer for the project and the query. The lambdas find their function at
# each request: a module loads when it is first used, a test puts another in its place
GET_ROUTES: dict[str, Callable[[Path, str], viewer.answers.Answer]] = {
    "/api/ledger": lambda repo, query: (200, viewer.answers.payload(repo)),
    "/api/entries": viewer.answers.list_data,
    "/api/entry": viewer.answers.entry_data,
    "/api/log": viewer.answers.log_data,
    "/api/match": viewer.answers.match_data,
    "/api/origin": viewer.answers.origin_data,
    "/api/head": lambda repo, query: (200, viewer.answers.head(repo)),
    "/api/notes": lambda repo, query: (200, persistence.notes.payload(repo)),
    "/api/diff": lambda repo, query: viewer.diff.payload(repo, query),
    "/api/story": viewer.answers.story_data,
    "/api/thread": viewer.answers.thread_data,
    "/api/trace": viewer.answers.trace_data,
    "/api/find": viewer.answers.find_data,
}


def _noted(
    write: Callable[[Path, viewer.answers.Data], object]
) -> Callable[[Path, viewer.answers.Data], Mapping[str, object]]:
    """`write`, a change through entries/notes.py, answering with all notes and
    items after it. Every write of the viewer is by `user`."""

    def answer(repo: Path, b: viewer.answers.Data) -> Mapping[str, object]:
        """Writes `b`; the notes and items as they are now."""
        write(repo, b)
        return persistence.notes.payload(repo)

    return answer


# address: the exact keys and types of its body (WRITE-GUARD (f)), and its answer
POST_ROUTES: dict[str, tuple[
    dict[str, type], Callable[[Path, viewer.answers.Data], Mapping[str, object]]
]] = {
    "/api/notes/add": (
        {"text": str, "links": list},
        _noted(lambda repo, b: entries.notes.add_note(
            repo, constants.USER, b["text"], b["links"])),
    ),
    "/api/notes/edit": (  # an edit keeps the links; `was`: the text the page showed
        {"id": str, "text": str, "was": str},
        _noted(lambda repo, b: entries.notes.edit_note(
            repo, b["id"], b["text"], b["was"])),
    ),
    "/api/notes/remove": (
        {"id": str}, _noted(lambda repo, b: entries.notes.remove_note(repo, b["id"]))
    ),
    "/api/inbox/add": (
        {"type": str, "title": str, "text": str, "links": list},
        _noted(lambda repo, b: entries.notes.add_item(
            repo, constants.USER, b["type"], b["title"], b["text"], b["links"])),
    ),
    "/api/inbox/withdraw": (  # D-211
        {"id": str}, _noted(lambda repo, b: entries.notes.withdraw_item(repo, b["id"]))
    ),
    # when the status page was last open; touches no file of the project
    "/api/visit": ({}, lambda repo, b: {"stored": viewer.answers.note_visit(repo)}),
}

# ---- the server ---------------------------------------------------------------------

BODY_MAX: int = 65536  # WRITE-GUARD (e): the largest POST body read
DRAIN_MAX: int = 1 << 24  # the most that is read and thrown away of a refused body
# Fixed types for what the bundle holds: on Windows mimetypes reads the registry,
# where .js is often text/plain, and a browser refuses that as a module script.
BUNDLE_TYPES: dict[str, str] = {
    ".html": "text/html", ".js": "text/javascript", ".css": "text/css",
    ".svg": "image/svg+xml", ".woff2": "font/woff2",
}
PLAIN: str = "text/plain; charset=utf-8"
# A write to a socket whose peer is gone. macOS is said to report EPROTOTYPE or
# EINVAL for it instead of EPIPE / ECONNRESET (not reproduced here; covered by
# a unit test); ConnectionError covers the usual two.
HANGUP_ERRNOS: frozenset[int] = frozenset(
    {errno.EPIPE, errno.ECONNRESET, errno.EPROTOTYPE, errno.EINVAL}
)


class ThreadingHTTPServer(http.server.ThreadingHTTPServer):
    """The standard one, with room for more connections that wait to be taken: at its
    default of 5 some are reset when several tabs load at once."""

    request_queue_size: int = 128
    # on Windows it would let a second viewer take a port that is in use
    allow_reuse_address: bool = sys.platform != "win32"

    def server_bind(self) -> None:
        """As the standard one, but without looking up the computer's name: nothing
        here needs it, and where nobody answers the start waits for it."""
        socketserver.TCPServer.server_bind(self)
        # pyrefly: ignore[bad-assignment] -- the address of a TCP server is (str, int)
        self.server_name, self.server_port = self.server_address[:2]


class Handler(BaseHTTPRequestHandler):
    """Checks a request, finds its address in the tables and sends the answer."""

    project: Path  # the repo that is shown; make_handler sets both
    bundle: Path  # the folder of the built frontend, resolved

    # -- sending

    def log_message(self, format: str, *args: object) -> None:
        """Logs nothing: the terminal belongs to the user."""

    def handle_one_request(self) -> None:
        """A client that hangs up early (a probing second rk ui) is not an
        error on any path, send_error's 403 / 404 / 405 included."""
        try:
            super().handle_one_request()
        except OSError as e:
            if not (isinstance(e, ConnectionError) or e.errno in HANGUP_ERRNOS):
                raise  # e.g. a failing file read is not a hang-up
            self.close_connection = True

    def send_error(
        self, code: int, message: str | None = None, explain: str | None = None
    ) -> None:
        """The standard error page, after the body of the refused request."""
        self._take_in()
        super().send_error(code, message, explain)

    def _refuse(self, code: int, why: str) -> None:
        """A refused write: as send_error, but in JSON, which the page shows."""
        self._take_in()
        self._json(code, {"error": why})

    def _take_in(self) -> None:
        """Reads the body of a refused request before the answer: a connection closed
        on unread data is cut (on Windows, and anywhere with a large body), and the
        answer is lost with it."""
        headers: Message | None = getattr(self, "headers", None)  # a bad first line
        size: str = headers.get("Content-Length", "") if headers else ""
        if not re.fullmatch(r"[0-9]{1,9}", size):
            return
        left: int = min(int(size), DRAIN_MAX)
        self.connection.settimeout(1)  # one that never comes
        with contextlib.suppress(OSError):
            while left > 0 and (got := self.rfile.read(min(left, BODY_MAX))):
                left -= len(got)

    def _send(
        self, code: int, ctype: str, body: bytes,
        extra: tuple[tuple[str, str], ...] = (),
    ) -> None:
        """Sends a whole answer, which no browser keeps; `extra`: more headers."""
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: object) -> None:
        """Sends `obj` as JSON."""
        self._send(code, "application/json; charset=utf-8", json.dumps(obj).encode())

    def _answer(self, ask: Callable[[], viewer.answers.Answer], refused: int) -> None:
        """Sends what `ask` gives, or its error as JSON. `refused`: the status of a
        LedgerError, 500 for a ledger that cannot be read, 400 for a value that cannot
        be written."""
        try:
            jsonl.weekly.refuse_unmoved(self.project)  # a write beside it too
            code, data = ask()
        except viewer.answers.BadQuery as e:
            code, data = 400, {"error": str(e)}
        except persistence.notes.StoreError as e:  # R8: a store that does not parse
            code, data = 500, {"error": str(e)}
        except ledger.errors.LedgerError as e:
            code, data = refused, {"error": str(e)}
        except Exception as e:  # e.g. a non-UTF-8 pm/kinds file, pm/ not writable
            sqlite.database.doubt(e)
            code, data = 500, {"error": f"{type(e).__name__}: {e}"}
        self._json(code, data)

    # -- checks

    def _host_ok(self) -> bool:
        """Host is 127.0.0.1:<port> or localhost:<port>: blocks DNS rebinding.
        Answers 403 when it is not."""
        port: int = self.connection.getsockname()[1]
        ok: bool = self.headers.get("Host") in (
            f"127.0.0.1:{port}",
            f"localhost:{port}",
        )
        if not ok:
            self.send_error(403, "bad Host header")
        return ok

    def _guard(self, keys: dict[str, type]) -> viewer.answers.Data | None:
        """WRITE-GUARD (a)-(f) in order; the first failure answers and gives
        None. Nothing under pm/ is opened before it passes."""
        if not self._host_ok():  # (a) 403
            return None
        h = self.headers
        size: str = h.get("Content-Length", "")
        if h.get("Origin") != f"http://{h.get('Host')}":  # (b)
            self._refuse(403, "bad Origin header")
        elif h.get("Sec-Fetch-Site", "same-origin") != "same-origin":  # (c)
            self._refuse(403, "not a same-origin request")
        elif (
            h.get("Content-Type", "").split(";")[0].strip().lower()
            != "application/json"
        ):  # (d)
            self._refuse(415, "want application/json")
        elif "Transfer-Encoding" in h or not re.fullmatch(r"[0-9]+", size):  # (e)
            self._refuse(411, "want a Content-Length, no chunked body")
        elif int(size) > BODY_MAX:
            self._refuse(413, f"the text is longer than {BODY_MAX // 1024} KB")
        else:
            return self._body(int(size), keys)  # (f)
        return None

    def _body(self, size: int, keys: dict[str, type]) -> viewer.answers.Data | None:
        """The body, a JSON object with exactly `keys`; answers 400 to any other."""
        try:
            body: object = json.loads(self.rfile.read(size).decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):  # crit2 m1
            body = None
        if (
            isinstance(body, dict)
            and set(body) == set(keys)
            and all(isinstance(body[k], t) for k, t in keys.items())
        ):
            return body
        want: str = ", ".join(f"{k} ({t.__name__})" for k, t in keys.items())
        # a page from before an update of rk shows this beside the text it did not save
        self._json(400, {
            "error": f"want a JSON object with exactly {want or 'no keys'}; if this "
            "page is older than the viewer: copy your text, then load the page again"
        })
        return None

    # -- the methods

    def do_GET(self) -> None:
        """Data (GET_ROUTES), the way on from an old page, or a file of the bundle."""
        if not self._host_ok():
            return
        path, _, query = self.path.split("#", 1)[0].partition("?")
        site: str = self.headers.get("Sec-Fetch-Site", "none")
        asks_data: bool = path.startswith("/api/") or path in OLD_PAGES
        if asks_data and site not in ("same-origin", "none"):
            # DB-108 F6: another site's page must not make git run (no-cors);
            # /story and /trace lead to views that ask for the same data
            self.send_error(403, "cross-site request")
        elif path in OLD_PAGES:
            self._to_view(path, query)
        elif path in GET_ROUTES:
            self._answer(lambda: GET_ROUTES[path](self.project, query), refused=500)
        else:
            self._send_file(path)

    def do_POST(self) -> None:
        """A write (POST_ROUTES), once `_guard` has let it through."""
        if self.path not in POST_ROUTES:
            self._not_allowed()
            return
        keys, write = POST_ROUTES[self.path]
        body: viewer.answers.Data | None = self._guard(keys)
        if body is not None:
            given: viewer.answers.Data = body
            self._answer(lambda: (200, write(self.project, given)), refused=400)

    def _not_allowed(self) -> None:
        """Refuses a method, or a POST to an address that takes none."""
        if self._host_ok():
            self.send_error(405)

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _not_allowed

    def _to_view(self, path: str, query: str) -> None:
        """From an old page on to the view that tells the same, the status page (D-661)
        or the chart (T-546), which says when the root is unknown."""
        view: str = "overview"
        if path == "/trace":
            try:
                view = "trace?root=" + quote(
                    viewer.answers.trace_query(query)[0], safe=""
                )
            except viewer.answers.BadQuery as e:
                self._send(400, PLAIN, f"{e}\n".encode())
                return
        self._send(302, PLAIN, b"", (("Location", f"/#/{view}"),))

    def _send_file(self, path: str) -> None:
        """Sends a file of the bundle, 404 when it has none at `path`."""
        file: Path | None = self._bundled(unquote(path).lstrip("/") or "index.html")
        if file is None:
            self.send_error(404)
            return
        ctype: str | None = (
            BUNDLE_TYPES.get(file.suffix.lower()) or mimetypes.guess_type(file.name)[0]
        )
        self._send(200, ctype or "application/octet-stream", file.read_bytes())

    def _bundled(self, rel: str) -> Path | None:
        """The file `rel` of the bundle; None for one that is not there or lies outside
        of it."""
        if Path(rel).anchor:  # Windows: \\host\share\x would ask that host
            return None
        try:
            file: Path = (self.bundle / rel).resolve()
            ok: bool = file.is_file() and file.is_relative_to(self.bundle)
        except (OSError, ValueError):  # e.g. an embedded NUL byte
            return None
        return file if ok else None


def make_handler(repo: Path, dist: Path) -> type[BaseHTTPRequestHandler]:
    """The handler that shows `repo` with the frontend bundle in `dist`."""

    class Bound(Handler):
        """Handler for this one project: the server makes one per connection."""

        project = repo
        bundle = dist.resolve()

    return Bound


# ---- rk ui --------------------------------------------------------------------------


def _options() -> argparse.ArgumentParser:
    """The options of rk ui."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk ui",
        description="Serve a browser view of pm/ledger.jsonl on 127.0.0.1. It opens "
        "on the status page: what waits for you, what happened since your last visit, "
        "what comes next, and how each stage came about and ended. In the project it "
        "writes only the viewer notes and the inbox, never the ledger.",
    )
    p.add_argument("--repo", type=Path, help="dir holding pm/ledger.jsonl")
    p.add_argument(
        "--port",
        type=int,
        help=f"default: the first free port from {DEFAULT_PORT}, {PORT_TRIES} tried",
    )
    p.add_argument("--no-open", action="store_true", help="do not open a browser")
    p.add_argument(
        "--status", action="store_true", help="list running viewers and exit"
    )
    p.add_argument(
        "--statusline",
        action="store_true",
        help="print the status line segment for this repo's viewer, or nothing",
    )
    return p


def _listen(repo: Path, wanted: int | None) -> ThreadingHTTPServer:
    """The server for `repo` on the port `wanted`, else on the first free one of
    PORT_TRIES. Refuses when none is free, when `wanted` is taken, or without `wanted`
    when a viewer of this repo runs: never a second viewer by accident."""
    runs: int | None = (
        None if wanted is not None else viewer.running.running_viewer(repo)
    )
    if runs is not None:
        raise ledger.errors.LedgerError(viewer.running.port_taken_message(runs, True))
    ports: range = range(DEFAULT_PORT, DEFAULT_PORT + PORT_TRIES)
    for port in ports if wanted is None else [wanted]:
        if not viewer.running.port_taken(port):
            if (server := _bind(repo, port, wanted is not None)) is not None:
                return server
        elif wanted is not None:
            ours: bool = viewer.running.is_viewer_of(port, repo)
            raise ledger.errors.LedgerError(
                viewer.running.port_taken_message(port, ours)
            )
    raise ledger.errors.LedgerError(
        f"127.0.0.1:{ports[0]} to {ports[-1]} are all taken; pick a --port"
    )


def _bind(repo: Path, port: int, explicit: bool) -> ThreadingHTTPServer | None:
    """The server for `repo` on `port`; None when another program has just taken it,
    which an `explicit` port refuses, as any other failure."""
    try:
        return ThreadingHTTPServer(("127.0.0.1", port), make_handler(repo, DIST))
    except (OSError, OverflowError) as e:
        if not (isinstance(e, OSError) and e.errno == errno.EADDRINUSE):
            why: str = (e.strerror if isinstance(e, OSError) else None) or str(e)
            raise ledger.errors.LedgerError(
                f"cannot listen on 127.0.0.1:{port}: {why}; pick another --port"
            ) from None
    if explicit:  # taken after all (e.g. bound, not listening): say so
        raise ledger.errors.LedgerError(
            viewer.running.port_taken_message(
                port, viewer.running.is_viewer_of(port, repo)
            )
        )
    # ponytail: lost a race for this port; go on to the next free one without
    # asking the state files again, so a viewer of this repo that won it is not seen.
    return None


def _on_term(signum: int, frame: FrameType | None) -> None:
    """SIGTERM / SIGHUP end serve_forever like Ctrl-C."""
    raise KeyboardInterrupt


@contextlib.contextmanager
def _held(sigs: list[int]) -> Iterator[None]:
    """`sigs` and Ctrl-C wait until the block has ended; one that came meanwhile raises
    KeyboardInterrupt then. main is the only thread yet, so its mask holds the signal
    for the process."""
    if not hasattr(signal, "pthread_sigmask"):  # Windows
        yield
        return
    old: set[int | signal.Signals] = signal.pthread_sigmask(
        signal.SIG_BLOCK, [*sigs, signal.SIGINT]
    )
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, old)


def _serve(server: ThreadingHTTPServer, repo: Path, open_page: bool) -> None:
    """Serves until Ctrl-C or a stop signal; the state file is there as long."""
    url: str = f"http://127.0.0.1:{server.server_port}/"
    # SIGTERM (a stopped background task) and SIGHUP (a closed terminal) end
    # serve_forever like Ctrl-C; installed before the state file exists
    sigs: list[int] = [signal.SIGTERM]
    if hasattr(signal, "SIGHUP"):
        sigs.append(signal.SIGHUP)
    old: dict[int, Any] = {s: signal.signal(s, _on_term) for s in sigs}
    state: Path | None = None
    try:
        # a stop signal ends the viewer only once `state` is set, so that finally
        # removes the file (DB-224)
        with _held(sigs):
            state = viewer.running.write_state(server.server_port, repo)
        # what the terminal cannot encode in the repo path becomes "?" (DB-73)
        viewer.running.say(f"rk ui: {repo} at {url}")
        if state is None:  # after the first line, which is the one that is read
            where: Path | str = viewer.running.STATE_DIR or "~/.cache: no home folder"
            print(
                f"warning: cannot write a state file in {where}; "
                "--status and --statusline will not list this viewer",
                file=sys.stderr,
            )
        if open_page:
            webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for s, h in old.items():
            signal.signal(s, signal.SIG_DFL if h is None else h)
        server.server_close()
        if state is not None:
            with contextlib.suppress(OSError):
                state.unlink()


def main(argv: list[str]) -> int:
    """rk ui: serves the viewer until it is stopped, or does what --status or
    --statusline asks; exit 1 with one line on stderr when it cannot start."""
    a: argparse.Namespace = _options().parse_args(argv)
    if a.status:
        return viewer.running.print_status()
    if a.statusline:
        return viewer.running.print_statusline(a.repo)
    try:
        repo: Path = project.place.repo_for(a.repo)
        jsonl.weekly.refuse_unmoved(repo)
        if not (DIST / "index.html").is_file():
            raise ledger.errors.LedgerError(
                f"no built bundle in {DIST}; run: cd {DIST.parent} && npm ci && "
                "npm run build"
            )
        server: ThreadingHTTPServer = _listen(repo, a.port)
    except ledger.errors.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    _serve(server, repo, open_page=not a.no_open)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

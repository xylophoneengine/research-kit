"""Setup of meaning-based search: `rk semantic on | off | status`, the model
manifest, the per-machine model folder and the checked download (T-310, D-250,
D-307, D-346, D-347).

Opt-in: a repo has it when pm/config.json holds `"semantic": "<setup>"`, written
only by `rk semantic on|off`. Stdlib only, loaded as `rk_semantic`: it imports none
of onnxruntime, tokenizers, numpy (vectors.py alone does, when it embeds).
`ready()` reads no repo and opens no connection; only `on` fetches the files, with
their size and SHA-256 checked, `status` checks both, then loads the model through
vectors.py and embeds one query (D-530), and never fetches.

  rk semantic on [--repo DIR]      fetch the model files (~25 MB) when missing or
                                   wrong, write the key, embed every entry
  rk semantic off [--repo DIR]     remove the key; model and vectors stay
  rk semantic status [--repo DIR]  four lines: semantic, model, vectors, runtime
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NamedTuple

from research_kit.scripts import ledger
from research_kit.scripts.ledger import persistence, project, search
from research_kit.scripts.ledger.persistence import sqlite

COMMANDS: tuple[str, ...] = ("on", "off", "status")
KEY: str = "semantic"  # the key in pm/config.json
DEFAULT: str = "leaf-ir-int8"
# an index in memory keeps no vectors (`in_memory`)
NO_FOLDER: str = "the index is in memory (no writable index folder)"
HELD: str = "another session holds the index just now: try again in a moment"
PACKAGES: tuple[str, ...] = ("onnxruntime", "tokenizers", "numpy")
TIMEOUT_S: float = 60.0
CHUNK: int = 1 << 20

# D-346: python_version >= "3.11" and not (darwin and (Intel or macOS < 14)) by De
# Morgan, with no `not` (not PEP 508); pyproject.toml's extra carries the same text
MARKER: str = (
    'python_version >= "3.11" and (sys_platform != "darwin" or '
    '(platform_machine != "x86_64" and platform_release >= "23"))'
)
INSTALL: str = (
    'uv tool install --python 3.12 "research-kit[semantic] @ '
    'git+https://github.com/xylophoneengine/research-kit"'
)
# the lines of a machine without the runtime: all start with UNSUPPORTED (the
# words /rk-init matches on, DB-208), then the cause that applies (DB-205)
UNSUPPORTED: str = "meaning-based search needs onnxruntime 1.32: not available on"
NOT_INSTALLED: str = (
    "meaning-based search needs onnxruntime, tokenizers and numpy, which this "
    f"rk does not have: ask the user to run {INSTALL}; then run rk semantic on again"
)


class SemanticError(Exception):
    """A setup step failed; str() is the text for the user."""


class ModelFile(NamedTuple):
    """One file of a model, as it must be on disk."""

    path: str  # inside the model repo and inside the model folder
    size: int
    sha256: str


class Setup(NamedTuple):
    """A model that rk can use, pinned to one commit of its repo."""

    repo: str  # Hugging Face model repo id
    revision: str  # its commit: the files below are those of this one
    files: tuple[ModelFile, ...]


# MongoDB/mdbr-leaf-ir, Apache-2.0, int8 ONNX; sizes and hashes of the fetched files
SETUPS: dict[str, Setup] = {
    DEFAULT: Setup(
        "MongoDB/mdbr-leaf-ir",
        "4262131b32c3182bd06e67e92ae69d7bd66e0c5c",
        (
            ModelFile(
                "onnx/model_quantized.onnx", 220597,
                "8c08cb4ecc00bad721b117a85738c537ceb9b85b3eedc52d9c6906fddaa55718",
            ),
            ModelFile(
                "onnx/model_quantized.onnx_data", 22954752,
                "e77ea96a124230e23e5bac8e26c3ffe5410154973d8635673fa0220b06c13f8b",
            ),
            ModelFile(
                "tokenizer.json", 711661,
                "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
            ),
            ModelFile(
                "special_tokens_map.json", 732,
                "5aa43c2f985a25296d5a5ce621c2f77376ca8091a47993c492fd5460b895b140",
            ),
            ModelFile(
                "config_sentence_transformers.json", 353,
                "4767e73872580e50fbcf120e6943c57a85a7813373850c9a0a5a290de4869601",
            ),
            ModelFile(
                "1_Pooling/config.json", 321,
                "b4105bf48c5257a542a7e1968cef220b3ecd49ae24943143279650c4ac6e30a0",
            ),
            ModelFile(
                "2_Dense/config.json", 137,
                "95727b5a377737b5df1b579e28d716d1587201ce2130e41820fca7142feddde7",
            ),
            ModelFile(
                "2_Dense/model.safetensors", 1182880,
                "b3e7c0e1ef65e39a5ef1ca3bc5e4aef5feafb6e204bd161503145ed062f12c69",
            ),
        ),
    )
}

# the URL opener; None = urllib's (imported on first fetch); tests put a fake here
opener: Callable[..., Any] | None = None


# ---- is this machine one the runtime exists for -------------------------------------


def _ints(text: str) -> tuple[int, ...]:
    """The leading dotted number of `text` ("23.6.0-x" -> (23, 6, 0)); (0,) if none."""
    m: re.Match[str] | None = re.match(r"\d+(?:\.\d+)*", text)
    return tuple(int(n) for n in m.group().split(".")) if m else (0,)


def _environment() -> dict[str, str]:
    """This machine, under the PEP 508 names that MARKER uses."""
    import platform

    return {
        "python_version": f"{sys.version_info[0]}.{sys.version_info[1]}",
        "sys_platform": sys.platform,
        "platform_machine": platform.machine(),
        "platform_release": platform.release(),
    }


def unsupported(env: Mapping[str, str] | None = None) -> str:
    """"" when MARKER holds for `env` (the four PEP 508 names) or this machine,
    else the one line naming the test that failed: the hardware first (no reinstall
    helps), then the Python (a 3.12 reinstall does)."""
    e: Mapping[str, str] = env if env is not None else _environment()
    if e["sys_platform"] == "darwin":
        if e["platform_machine"] == "x86_64":
            return f"{UNSUPPORTED} Intel Macs; word search stays"
        if _ints(e["platform_release"])[0] < 23:
            return f"{UNSUPPORTED} macOS before 14; word search stays"
    if _ints(e["python_version"])[:2] < (3, 11):
        return (
            f"{UNSUPPORTED} Python {e['python_version']} (needs 3.11 or newer); "
            "word search stays, or ask the user to reinstall rk with Python 3.12: "
            f"{INSTALL}"
        )
    return ""


# ---- the model folder ---------------------------------------------------------------


def data_dir(
    platform: str | None = None, env: Mapping[str, str] | None = None
) -> Path:
    """The per-user data folder of the OS."""
    plat: str = sys.platform if platform is None else platform
    e: Mapping[str, str] = os.environ if env is None else env
    home: Path = Path(e["HOME"]) if e.get("HOME") else Path.home()
    if plat == "darwin":
        return home / "Library" / "Application Support"
    if plat == "win32":
        return Path(e["LOCALAPPDATA"]) if e.get("LOCALAPPDATA") else (
            home / "AppData" / "Local"
        )
    return Path(e["XDG_DATA_HOME"]) if e.get("XDG_DATA_HOME") else (
        home / ".local" / "share"
    )


def model_dir(setup: str) -> Path:
    """`$RK_MODEL_DIR/<setup>@<sha8>/`, else `<data>/research-kit/models/...`."""
    base: str = os.environ.get("RK_MODEL_DIR", "").strip()
    root: Path = Path(base) if base else data_dir() / "research-kit" / "models"
    return root / f"{setup}@{SETUPS[setup].revision[:8]}"


def _sha256(path: Path) -> str:
    """The SHA-256 of a file, read in pieces: a model may be larger than the memory."""
    h: Any = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def _problem(f: ModelFile, folder: Path, hashed: bool) -> str:
    """Why `f` is not in `folder` as the manifest says, or "" (hashed: SHA-256 too)."""
    path: Path = folder / f.path
    try:
        size: int = path.stat().st_size
    except OSError:
        return f"{f.path} missing"
    if size != f.size:
        return f"{f.path} has {size} bytes, expected {f.size}"
    if hashed and _sha256(path) != f.sha256:
        return f"{f.path} fails its SHA-256 check"
    return ""


def _first_problem(setup: str, folder: Path, hashed: bool) -> str:
    """The first `_problem` among the files of `setup`, "" when all are there."""
    whys = (_problem(f, folder, hashed) for f in SETUPS[setup].files)
    return next((why for why in whys if why), "")


def _have(package: str) -> bool:
    """The package can be imported; it is not loaded to find out."""
    return importlib.util.find_spec(package) is not None


def _have_all() -> bool:
    """All three packages of the runtime can be imported."""
    return all(_have(p) for p in PACKAGES)


def _version(package: str) -> str | None:
    """The installed version of a package, None when it has none on record."""
    from importlib import metadata

    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None


def ready(setup: str) -> tuple[Path | None, str]:
    """(folder, "") when `setup` is known, this machine is supported, the three
    packages are findable and every model file has its manifest size (no hash, no
    import, no connection: rk find asks this), else (None, one reason line). The
    machine is checked first: on an unsupported one nothing the user edits helps,
    so rk find says nothing there, whatever the setup name (D-356)."""
    why: str = unsupported()
    if why:
        return None, why
    if setup not in SETUPS:
        return None, f'unknown semantic setup "{setup}" in pm/config.json'
    if not _have_all():
        return None, NOT_INSTALLED
    folder: Path = model_dir(setup)
    why = _first_problem(setup, folder, False)
    if why:
        return None, f"model files not in {folder}: {why}; run rk semantic on"
    return folder, ""


# ---- the checked download (R16) -----------------------------------------------------
# SETUPS is a constant of this file: its file kinds and paths are checked once, by
# test_manifest_is_the_measured_model, not on every fetch


def _failure(st: Setup, folder: Path, why: str) -> SemanticError:
    """A fetch that failed, with what the user can do by hand instead."""
    base: str = f"https://huggingface.co/{st.repo}"
    lines: list[str] = [
        f"could not fetch the model: {why}",
        f"download these files from {base}/tree/{st.revision}, keep their paths "
        f"and copy them into {folder}, then run rk semantic on again:",
        *(f"  {f.path} ({f.size} bytes)" for f in st.files),
    ]
    return SemanticError("\n".join(lines))


def _get(st: Setup, f: ModelFile, folder: Path) -> None:
    """One file: to a temp file next to its place, size and SHA-256 checked, then
    renamed; nothing stays on any failure."""
    import urllib.request

    url: str = f"https://huggingface.co/{st.repo}/resolve/{st.revision}/{f.path}"
    op: Callable[..., Any] = opener or urllib.request.urlopen
    dest: Path = folder / f.path
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd: int
    tmp: str
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=dest.name + ".", suffix=".part")
    h: Any = hashlib.sha256()
    n: int = 0
    try:
        with os.fdopen(fd, "wb") as out, op(url, timeout=TIMEOUT_S) as resp:
            for block in iter(lambda: resp.read(CHUNK), b""):
                n += len(block)
                if n > f.size:
                    raise SemanticError(f"{f.path}: more than {f.size} bytes")
                h.update(block)
                out.write(block)
        if n != f.size:
            raise SemanticError(f"{f.path}: the stream ended at {n} of {f.size} bytes")
        if h.hexdigest() != f.sha256:
            raise SemanticError(f"{f.path}: SHA-256 differs from the manifest")
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def missing(setup: str, folder: Path) -> list[ModelFile]:
    """The files of `setup` that are absent from `folder` or fail size or SHA-256."""
    return [f for f in SETUPS[setup].files if _problem(f, folder, True)]


def fetch(setup: str, folder: Path) -> list[str]:
    """The `missing` files from huggingface.co into `folder`; the paths fetched.
    SemanticError (the files and the folder to copy them into) on any failure."""
    import http.client

    st: Setup = SETUPS[setup]
    got: list[str] = []
    for f in missing(setup, folder):
        try:
            _get(st, f, folder)
        except (SemanticError, OSError, http.client.HTTPException) as e:
            # URLError, a timeout, no space; IncompleteRead and BadStatusLine are
            # no OSError
            raise _failure(st, folder, str(e) or type(e).__name__) from None
        got.append(f.path)
    return got


# ---- the key in pm/config.json ------------------------------------------------------


def _own_config(repo: Path, off: bool) -> dict[str, object]:
    """The object of the repo's own pm/config.json, as the file has it ({} when
    there is none): no default added, no main checkout's file
    (project.config.read_config
    does both). A linked worktree without its own file is refused, one line naming
    the main checkout, whose file `rk` reads there; `off` passes when the key is
    not on anyway. SemanticError: the file cannot be used."""
    path: Path = repo / "pm" / "config.json"
    try:
        raw: bytes = path.read_bytes()
    except FileNotFoundError:
        main: Path = project.place.main_checkout(repo)
        theirs: Path = main / "pm" / "config.json"
        if main == repo or not theirs.exists():
            return {}
        if off and KEY not in project.config.read_config(repo):
            return {}
        raise SemanticError(
            f"pm/config.json: this worktree has none and reads {theirs}: "
            f"run rk semantic there (--repo {main})"
        ) from None
    except OSError as e:
        raise SemanticError(f"pm/config.json: {e}") from None
    try:
        obj: object = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):  # not UTF-8, not JSON, nested too deep
        obj = None
    if not isinstance(obj, dict):
        raise SemanticError("pm/config.json: not a JSON object")
    return obj


def _write_key(repo: Path, setup: str | None) -> bool:
    """The repo's own pm/config.json with `semantic` set (or removed), every other
    key kept and none added; False when there was nothing to change.
    ponytail: no lock, two simultaneous `rk semantic` calls may lose one write."""
    cfg: dict[str, object] = _own_config(repo, setup is None)
    if setup is None:
        if KEY not in cfg:
            return False
        del cfg[KEY]
    elif cfg.get(KEY) == setup:
        return False
    else:
        cfg[KEY] = setup
    text: str = json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"
    project.place.write_utf8(repo / "pm" / "config.json", text)
    return True


# ---- the vectors --------------------------------------------------------------------


def _oneline(e: Exception, plain: type) -> str:
    """`e` as one line of at most 200 characters; a `plain` error (vectors.py's, one
    line by contract) as its text, any other with its class name."""
    msg: str = " ".join(str(e).split())
    if not isinstance(e, plain):
        msg = f"{type(e).__name__}: {msg}" if msg else type(e).__name__
    return msg[:200]


def in_memory(repo: Path) -> str:
    """Why the index of `repo` was opened in memory, where it has no vectors."""
    return HELD if sqlite.database.is_held(repo) else NO_FOLDER


def embed_all(repo: Path, con: sqlite3.Connection, folder: Path) -> int:
    """Embeds every entry without a fresh vector and prints how many have one, or why
    none can have; the exit code: 1 when some have none."""
    if sqlite.database.is_memory(con):  # its rows would die with the process
        print(f"vectors: {in_memory(repo)}")
        return 1
    try:
        docs: list[tuple[str, str]] = sqlite.transform.docs(con)
        emb: Callable[[list[str], bool], list[bytes]] = search.model.load(folder)
        written, left = sqlite.vectors.embed(con, folder.name, emb, docs, None)
        fresh: int = sqlite.vectors.count(con, folder.name, docs)
    except Exception as e:  # noqa: BLE001 - VectorsError, an onnxruntime error in
        # inference, the index: one line, never a traceback
        sqlite.database.doubt(e)
        print(f"vectors: {_oneline(e, sqlite.vectors.VectorsError)}")
        return 1
    print(f"vectors: {written} new, {fresh} of {len(docs)} entries ({folder.name})")
    if left:  # another session held the write lock
        print(f"vectors: {left} entries not embedded (index busy): rk index --embed")
        return 1
    return 0


def _vectors_line(repo: Path, folder: Path) -> str:
    """How many entries have a fresh vector, or why that cannot be said."""
    con: Any = None
    try:
        con = persistence.reading.open_index(repo)
        if sqlite.database.is_memory(con):
            return f"vectors: {in_memory(repo)}"
        docs: list[tuple[str, str]] = sqlite.transform.docs(con)
        return (
            f"vectors: {sqlite.vectors.count(con, folder.name, docs)} of {len(docs)} "
            f"entries ({folder.name})"
        )
    except Exception as e:  # noqa: BLE001 - status stays four lines
        return f"vectors: {_oneline(e, sqlite.vectors.VectorsError)}"
    finally:
        if con is not None:
            con.close()


def _load_problem(folder: Path) -> str:
    """"" when search.model.load() loads the model in `folder` and it embeds one
    query, else "does not load: <the one-line reason rk find gives>" (D-530:
    files that pass their hashes can still fail in the runtime, DB-264)."""
    try:
        search.model.load(folder)(["status"], True)
    except Exception as e:  # noqa: BLE001 - VectorsError, an onnxruntime error
        return f"does not load: {_oneline(e, sqlite.vectors.VectorsError)}"
    return ""


# ---- rk semantic --------------------------------------------------------------------


def _on(repo: Path) -> int:
    """rk semantic on: fetches what is missing of the model, writes the key, embeds."""
    if not _have_all():
        print(NOT_INSTALLED)
        return 1
    # a config that cannot take the key is told before 25 MB are fetched
    project.config.read_config(repo)
    _own_config(repo, False)
    folder: Path = model_dir(DEFAULT)
    todo: list[ModelFile] = missing(DEFAULT, folder)
    if todo:
        mb: float = sum(f.size for f in todo) / 1e6
        print(f"fetching {len(todo)} model files ({mb:.1f} MB) from huggingface.co",
              flush=True)
    fetch(DEFAULT, folder)
    print(f"model: {folder} ok")
    _write_key(repo, DEFAULT)
    print(f"semantic: on ({DEFAULT})")
    con: sqlite3.Connection | None = None
    try:
        con = persistence.reading.open_index(repo)
        return embed_all(repo, con, folder)
    except Exception as e:  # noqa: BLE001 - the index does not open: one line
        print(f"vectors: {_oneline(e, ledger.errors.LedgerError)}")
        return 1
    finally:
        if con is not None:
            con.close()


def _off(repo: Path) -> int:
    """rk semantic off: removes the key; model and vectors stay."""
    changed: bool = _write_key(repo, None)
    print("semantic: off" + ("" if changed else " (it was not on)"))
    return 0


def _runtime() -> str:
    """The versions of the three packages, or how to get them."""
    if not _have_all():
        return NOT_INSTALLED
    return ", ".join(f"{p} {_version(p) or 'unknown'}" for p in PACKAGES)


def _status(repo: Path | None) -> int:
    """rk semantic status: always four lines; without a repo, what the machine has."""
    key: object = None if repo is None else project.config.read_config(repo).get(KEY)
    on: bool = isinstance(key, str)
    print(f"semantic: on ({key})" if on else "semantic: off")
    if isinstance(key, str) and key not in SETUPS:  # the reason rk find gives too
        reason: str = ready(key)[1]
        print(f"model: {reason}")
        print(f"vectors: {reason}")
        print(f"runtime: {_runtime()}")
        return 0
    setup: str = key if isinstance(key, str) else DEFAULT
    folder: Path = model_dir(setup)
    why: str = _first_problem(setup, folder, True)
    if not why and _have_all():
        why = _load_problem(folder)
    print(f"model: {folder} {why or 'ok'}")
    if repo is None:
        print("vectors: no repo")
    elif on:
        print(_vectors_line(repo, folder))
    else:
        print("vectors: not counted (semantic off)")
    print(f"runtime: {_runtime()}")
    return 0


def _run(action: str, repo_arg: Path | None) -> int:
    """The command `action` in the repo it names or stands in; LedgerError or
    SemanticError when it cannot be done."""
    try:
        repo: Path = project.place.repo_for(repo_arg)
    except ledger.errors.LedgerError:
        if action != "status":  # status outside a repo: what the machine has
            raise
        return _status(None)
    commands: dict[str, Callable[[Path], int]] = {
        "on": _on, "off": _off, "status": _status
    }
    return commands[action](repo)


def main(argv: list[str]) -> int:
    """rk semantic: runs the action in `argv`, prints what refuses it; the exit code."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk semantic", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("action", choices=COMMANDS)
    p.add_argument("--repo", type=Path, default=None, help="the project (default: cwd)")
    a: argparse.Namespace = p.parse_args(argv)
    cause: str = unsupported()
    if a.action != "off" and cause:  # D-307: say it, write nothing
        print(cause)
        return 1 if a.action == "on" else 0
    try:
        return _run(a.action, a.repo)
    except (ledger.errors.LedgerError, SemanticError) as e:
        print(e)
        return 1

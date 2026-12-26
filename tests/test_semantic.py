#!/usr/bin/env python3
"""Tests for semantic.py (T-310, W3). Run: python3 -I test_semantic.py.

Needs none of onnxruntime, tokenizers, numpy; opens no network connection (a fake
opener); writes only into temp dirs (RK_MODEL_DIR, RK_INDEX_DIR); vectors and the
index are stand-ins (test_stand_in.swapped)."""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import importlib.util
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import traceback
import urllib.error
from collections.abc import Callable, Iterator
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any, NoReturn

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import ledger_lines  # noqa: E402
import test_stand_in as stand  # noqa: E402

PROJECT: str = "0123456789abcdef"  # main checkout and worktree are one project

_INDEX_TMP: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory()
os.environ["RK_INDEX_DIR"] = _INDEX_TMP.name
os.environ.pop("RK_MODEL_DIR", None)


def _load(name: str, file: str) -> ModuleType:
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        name, stand.SCRIPTS / file
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


rk: ModuleType = _load("rk_under_test", "rk.py")
sem: ModuleType = importlib.import_module("research_kit.scripts.ledger.search.semantic")

SETUP: str = "leaf-ir-int8"
REV: str = "4262131b32c3182bd06e67e92ae69d7bd66e0c5c"
REPO_ID: str = "MongoDB/mdbr-leaf-ir"
UNSUPPORTED: str = (  # the fixed words /rk-init matches on (DB-208), then a cause
    "meaning-based search needs onnxruntime 1.32: not available on"
)
INSTALL: str = (
    'uv tool install --python 3.12 "research-kit[semantic] @ '
    'git+https://github.com/xylophoneengine/research-kit"'
)
FILES: dict[str, bytes] = {  # a tiny stand-in for the model: same paths, same rules
    "onnx/model_quantized.onnx": b"graph" * 10,
    "onnx/model_quantized.onnx_data": b"weights" * 100,
    "tokenizer.json": b'{"t": 1}',
    "special_tokens_map.json": b'{"pad": "x"}',
    "config_sentence_transformers.json": b'{"prompts": {}}',
    "1_Pooling/config.json": b'{"p": 1}',
    "2_Dense/config.json": b'{"d": 1}',
    "2_Dense/model.safetensors": b"dense" * 20,
}


# ---- helpers -----------------------------------------------------------------


def _manifest(files: dict[str, bytes]) -> object:
    return sem.Setup(
        REPO_ID, REV,
        tuple(
            sem.ModelFile(p, len(b), hashlib.sha256(b).hexdigest())
            for p, b in files.items()
        ),
    )


@contextlib.contextmanager
def env(files: dict[str, bytes] | None = None, **over: object) -> Iterator[Path]:
    """A temp RK_MODEL_DIR, the setup's manifest = `files`, runtime present and the
    machine supported unless `over` says otherwise (unsupported= the line, have=,
    opener=)."""
    saved: dict[str, Any] = {
        "setups": sem.SETUPS, "unsupported": sem.unsupported, "have": sem._have,
        "version": sem._version, "opener": sem.opener,
    }
    old_dir: str | None = os.environ.get("RK_MODEL_DIR")
    with tempfile.TemporaryDirectory() as d:
        os.environ["RK_MODEL_DIR"] = str(Path(d) / "models")
        sem.SETUPS = {SETUP: _manifest(FILES if files is None else files)}
        why: object = over.get("unsupported", "")
        sem.unsupported = lambda env=None: why
        sem._have = over.get("have", lambda pkg: True)
        sem._version = lambda pkg: "9.9"
        sem.opener = over.get("opener")
        try:
            yield Path(d)
        finally:
            sem.SETUPS, sem.unsupported = saved["setups"], saved["unsupported"]
            sem._have, sem._version = saved["have"], saved["version"]
            sem.opener = saved["opener"]
            if old_dir is None:
                os.environ.pop("RK_MODEL_DIR", None)
            else:
                os.environ["RK_MODEL_DIR"] = old_dir


def _folder() -> Path:
    return Path(os.environ["RK_MODEL_DIR"]) / f"{SETUP}@{REV[:8]}"


def _put(files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        p: Path = _folder() / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def _opener(files: dict[str, bytes], log: list[str]) -> Callable[..., Any]:
    def op(url: str, timeout: float = 0) -> io.BytesIO:
        log.append(url)
        head: str = f"https://huggingface.co/{REPO_ID}/resolve/{REV}/"
        assert url.startswith(head), url
        return io.BytesIO(files[url[len(head):]])

    return op


def _leftovers(folder: Path) -> list[str]:
    return sorted(
        p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()
    ) if folder.exists() else []


def _run(*argv: str) -> tuple[int, str]:
    out: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc: int = sem.main(list(argv))
    return rc, out.getvalue()


@contextlib.contextmanager
def _cwd(d: Path) -> Iterator[None]:
    """A folder with no pm/ above it (the temp dir), never the kit's own repo."""
    old: str = os.getcwd()
    os.chdir(d)
    try:
        yield
    finally:
        os.chdir(old)


def _repo(root: Path, cfg: dict[str, object] | None = None) -> Path:
    repo: Path = root / "repo"
    ledger_lines.init(repo)
    if cfg is not None:
        (repo / "pm" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    return repo


def _cfg(repo: Path) -> dict[str, object]:
    return json.loads((repo / "pm" / "config.json").read_text(encoding="utf-8"))


CLOSED: list[int] = []  # one entry per closed stand-in connection


class _Con:
    """Stands for the index connection."""

    def close(self) -> None:
        CLOSED.append(1)


@contextlib.contextmanager
def stubs(
    embed: Callable[..., tuple[int, int]] | None = None,
    load: Callable[[Path], Any] | None = None,
    entries: int = 3,
    fresh: int = 3,
    vectors: bool = True,
    memory: bool = False,
) -> Iterator[list[tuple[Any, ...]]]:
    """vectors.py and persistence/sqlite stand-ins (exp15's API); the calls are logged."""
    calls: list[tuple[Any, ...]] = []
    ix: Any = ModuleType("reading")
    file: Any = ModuleType("file")
    rows: Any = ModuleType("rows")
    ix.open_index = lambda repo, sync=True: _Con()
    file.is_memory = lambda con: memory
    rows.docs = lambda con: [(f"T-{i}", f"t{i}") for i in range(entries)]
    vx: Any = None  # a kit without vectors.py: its import fails, as for a missing file
    if vectors:
        vx = ModuleType("vectors")

        class VectorsError(Exception):
            pass

        def emb(texts: list[str], is_query: bool) -> list[bytes]:
            calls.append(("run", len(texts), is_query))
            return [b"\0" * 4 for _ in texts]

        def _load_default(folder: Path) -> Callable[[list[str], bool], list[bytes]]:
            calls.append(("load", folder.name))
            return emb

        def _embed(
            con: sqlite3.Connection, model: str,
            emb: Callable[[list[str], bool], list[bytes]],
            docs: list[tuple[str, str]], cap: int | None = 64,
        ) -> tuple[int, int]:
            name: str = getattr(emb, "__name__", str(emb))
            calls.append(("embed", model, name, len(docs), cap))
            return (len(docs), 0)

        vx.VectorsError = VectorsError
        vx.load = load or _load_default
        vx.embed = embed or _embed
        vx.count = lambda con, model, docs: fresh
    with stand.swapped(**{"ledger.persistence.reading": ix,
                         "ledger.persistence.sqlite.database": file,
                         "ledger.persistence.sqlite.transform": rows,
                         "ledger.search.model": vx,
                         "ledger.persistence.sqlite.vectors": vx}):
        yield calls


# ---- R14: the marker and unsupported() -----------------------------------------

# (label, python_version, sys_platform, platform_machine, platform_release, want)
ROWS: list[tuple[str, str, str, str, str, bool]] = [
    ("macOS 12 arm64", "3.12", "darwin", "arm64", "21.6.0", False),
    ("macOS 13 arm64", "3.12", "darwin", "arm64", "22.6.0", False),
    ("macOS 14 arm64", "3.12", "darwin", "arm64", "23.6.0", True),
    ("macOS 15 arm64", "3.12", "darwin", "arm64", "24.6.0", True),
    ("macOS 26 arm64", "3.12", "darwin", "arm64", "25.0.0", True),
    ("this Mac 27.2.0", "3.15", "darwin", "arm64", "27.2.0", True),
    ("macOS 14 Intel", "3.12", "darwin", "x86_64", "23.6.0", False),
    ("Linux x86_64 Ubuntu", "3.12", "linux", "x86_64", "6.8.0-45-generic", True),
    ("Linux aarch64 cloud", "3.12", "linux", "aarch64", "6.1.0-23-arm64", True),
    ("Linux old kernel", "3.12", "linux", "x86_64", "4.19.0", True),
    ("Linux WSL2", "3.12", "linux", "x86_64",
     "5.15.167.4-microsoft-standard-WSL2", True),
    ("Windows", "3.12", "win32", "AMD64", "10", True),
    ("Linux Python 3.10", "3.10", "linux", "x86_64", "6.8.0", False),
    ("Linux Python 3.9", "3.9", "linux", "x86_64", "6.8.0", False),
]


def _env(row: tuple[str, str, str, str, str, bool]) -> dict[str, str]:
    return {
        "python_version": row[1], "sys_platform": row[2],
        "platform_machine": row[3], "platform_release": row[4],
    }


def test_supported_matches_the_marker_rows() -> None:  # R14, jr3's 14 rows
    for row in ROWS:
        got: bool = sem.unsupported(_env(row)) == ""
        assert got == row[5], (row[0], got)


# ---- the store: folder, ready() ------------------------------------------------


# ---- R15: unsupported -----------------------------------------------------------


def test_unsupported_prints_and_writes_nothing() -> None:  # R15
    calls: list[str] = []
    line: str = UNSUPPORTED + " Intel Macs; word search stays"
    with env(unsupported=line, opener=_opener(FILES, calls)) as d:
        repo: Path = _repo(d, {"pm": "tracked"})
        before: str = (repo / "pm" / "config.json").read_text(encoding="utf-8")
        for act in ("on", "status"):
            rc, out = _run(act, "--repo", str(repo))
            assert out == line + "\n", (act, out)
            assert rc == (1 if act == "on" else 0), (act, rc)
        assert (repo / "pm" / "config.json").read_text(encoding="utf-8") == before
        assert not (d / "models").exists() and calls == []
        with _cwd(d):
            _, out = _run("status")  # outside a repo: the init skill asks it first
        assert out == line + "\n", out


# ---- R16: the checked download --------------------------------------------------


def test_fetch_failures_leave_no_partial_file() -> None:  # R16
    bad: dict[str, bytes] = {**FILES, "tokenizer.json": b'{"t": 2}'}  # same size
    cut: dict[str, bytes] = {**FILES, "2_Dense/model.safetensors": b"d"}
    long: dict[str, bytes] = {**FILES, "2_Dense/config.json": b'{"d": 1}  '}

    def offline(url: str, timeout: float = 0) -> io.BytesIO:
        raise urllib.error.URLError("no network")

    def incomplete(url: str, timeout: float = 0) -> io.BytesIO:  # F3: not an OSError
        raise http.client.IncompleteRead(b"abc", 10)

    def bad_status(url: str, timeout: float = 0) -> io.BytesIO:
        raise http.client.BadStatusLine("")

    for label, op in (
        ("bad hash", _opener(bad, [])), ("cut stream", _opener(cut, [])),
        ("too long", _opener(long, [])), ("offline", offline),
        ("incomplete read", incomplete), ("bad status line", bad_status),
    ):
        with env(opener=op):
            try:
                sem.fetch(SETUP, _folder())
            except sem.SemanticError as e:
                msg: str = str(e)
            else:
                raise AssertionError(f"{label}: no error")
            assert str(_folder()) in msg, (label, msg)  # where to copy them
            for rel in FILES:
                assert rel in msg, (label, rel)  # the files to copy
            for left in _leftovers(_folder()):  # only whole, checked files
                assert (_folder() / left).read_bytes() == FILES[left], (label, left)
            assert not [p for p in _leftovers(_folder()) if "part" in p], label
            assert "huggingface.co" in msg


# ---- R17: on, off, status -------------------------------------------------------


def test_on_writes_key_fetches_embeds_and_counts() -> None:  # R17
    calls: list[str] = []
    cfg: dict[str, object] = {"pm": "local", "recall": "off", "base": "dev"}
    with env(opener=_opener(FILES, calls)) as d, stubs(entries=3, fresh=3) as vcalls:
        repo: Path = _repo(d, cfg)
        rc, out = _run("on", "--repo", str(repo))
        assert rc == 0, out
        assert _cfg(repo) == {**cfg, "semantic": SETUP}, _cfg(repo)  # others kept
        assert len(calls) == len(FILES)
        name: str = _folder().name
        assert ("load", name) in vcalls
        assert ("embed", name, "emb", 3, None) in vcalls, vcalls  # all, no cap
        assert f"vectors: 3 new, 3 of 3 entries ({name})" in out, out
        rc, out = _run("on", "--repo", str(repo))  # again: nothing to fetch
        assert rc == 0 and len(calls) == len(FILES), out


def test_status_loads_the_model_for_real() -> None:  # D-530, DB-264
    """Files that pass are not enough: status loads the model through
    vectors.load() and embeds one query; "ok" only when both work, else the
    one-line reason rk find gives. Missing files or packages: no load."""
    with env() as d:
        repo: Path = _repo(d, {"pm": "tracked", "semantic": SETUP})
        with stubs() as calls:
            lines: list[str] = _run("status", "--repo", str(repo))[1].splitlines()
            assert "missing" in lines[1], lines  # the file reason, no load
            assert not [c for c in calls if c[0] == "load"], calls
        _put(FILES)
        with stubs() as calls:
            rc, out = _run("status", "--repo", str(repo))
            assert rc == 0 and out.splitlines()[1] == f"model: {_folder()} ok", out
            assert ("load", _folder().name) in calls and ("run", 1, True) in calls

        def broken(folder: Path) -> NoReturn:
            raise sys.modules[
                "research_kit.scripts.ledger.persistence.sqlite.vectors"
            ].VectorsError(f"{folder.name}: model does not load: no enable_truncation")

        with stubs(load=broken):
            rc, out = _run("status", "--repo", str(repo))
        assert rc == 0 and len(out.splitlines()) == 4, out
        assert out.splitlines()[1] == (
            f"model: {_folder()} does not load: {_folder().name}: model does not "
            "load: no enable_truncation"
        ), out

        class Ort(Exception):  # an onnxruntime error in the first run
            pass

        def runs_badly(folder: Path) -> Callable[[list[str], bool], list[bytes]]:
            def emb(texts: list[str], is_query: bool) -> list[bytes]:
                raise Ort("Non-zero status code\nnode x")

            return emb

        with stubs(load=runs_badly):
            line: str = _run("status", "--repo", str(repo))[1].splitlines()[1]
        assert line == (
            f"model: {_folder()} does not load: Ort: Non-zero status code node x"
        ), line
        with env(have=lambda p: False) as d2, stubs() as calls:
            _put(FILES)
            out = _run("status", "--repo", str(_repo(d2, {"semantic": SETUP})))[1]
            assert out.splitlines()[1] == f"model: {_folder()} ok", out
            assert not [c for c in calls if c[0] == "load"], calls  # no packages


# ---- stdlib only, no package at import ------------------------------------------


def main() -> int:
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    failed: list[str] = []
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except KeyboardInterrupt:
            raise
        except BaseException as e:
            failed.append(name)
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            if not isinstance(e, AssertionError):
                traceback.print_exc(limit=4, file=sys.stdout)
    if failed:
        print(f"{len(failed)} of {len(tests)} failed: {', '.join(failed)}")
        return 1
    print("all ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())

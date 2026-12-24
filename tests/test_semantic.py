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
import test_stand_in as stand  # noqa: E402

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
    (repo / "pm").mkdir(parents=True)
    (repo / "pm" / "ledger.jsonl").write_text("", encoding="utf-8")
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
    """vectors.py and search/index.py stand-ins (exp15's API); the calls are logged."""
    calls: list[tuple[Any, ...]] = []
    ix: Any = ModuleType("rkindex")
    ix.open_index = lambda repo, sync=True: _Con()
    ix.is_memory = lambda con: memory
    ix.docs = lambda con: [(f"T-{i}", f"t{i}") for i in range(entries)]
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
    with stand.swapped(**{"ledger.search.index": ix, "ledger.search.vectors": vx}):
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


def test_unsupported_names_the_cause_that_applies() -> None:  # DB-205, blind12 F3
    causes: dict[str, str] = {  # row label -> text after the fixed words
        "macOS 12 arm64": " macOS before 14; word search stays",
        "macOS 14 Intel": " Intel Macs; word search stays",
        "Linux Python 3.10": (
            " Python 3.10 (needs 3.11 or newer); word search stays, or ask the user to "
            f"reinstall rk with Python 3.12: {INSTALL}"
        ),
    }
    for row in ROWS:
        if row[0] in causes:
            assert sem.unsupported(_env(row)) == UNSUPPORTED + causes[row[0]], row[0]
    # Python 3.9 on an Apple Silicon Mac with macOS 14+: the Python is the cause,
    # not the hardware, and the line says which reinstall helps
    mac: dict[str, str] = {
        "python_version": "3.9", "sys_platform": "darwin",
        "platform_machine": "arm64", "platform_release": "23.6.0",
    }
    line: str = sem.unsupported(mac)
    assert "Python 3.9" in line and INSTALL in line, line
    assert "Intel" not in line and "macOS" not in line, line
    # the hardware wins over the Python: a reinstall cannot help there
    assert "Intel Macs" in sem.unsupported(
        {**mac, "platform_machine": "x86_64"}), mac
    assert "\n" not in line


def test_marker_agrees_with_pip_packaging() -> None:  # R14: M evaluated by packaging
    try:
        from pip._vendor.packaging.markers import Marker
    except ImportError:  # no pip in this Python: the rows above stand alone
        return
    m: Any = Marker(sem.MARKER)
    for row in ROWS:
        assert m.evaluate(_env(row)) == row[5], row[0]


def test_marker_form() -> None:  # D-346: no `not`; M exactly as written
    assert sem.MARKER == (
        'python_version >= "3.11" and (sys_platform != "darwin" or '
        '(platform_machine != "x86_64" and platform_release >= "23"))'
    )
    assert " not " not in sem.MARKER


def test_unsupported_of_this_machine_is_a_line_or_empty() -> None:
    got: str = sem.unsupported()
    assert got == "" or got.startswith(UNSUPPORTED), got


# ---- the store: folder, ready() ------------------------------------------------


def test_folder_layout() -> None:  # Model store and config key
    with env() as d:
        assert sem.model_dir(SETUP) == d / "models" / f"{SETUP}@{REV[:8]}"
    assert sem.data_dir("darwin", {"HOME": "/h"}) == Path(
        "/h/Library/Application Support"
    )
    assert sem.data_dir("win32", {"LOCALAPPDATA": "C:/L"}) == Path("C:/L")
    assert sem.data_dir("linux", {"XDG_DATA_HOME": "/x", "HOME": "/h"}) == Path("/x")
    assert sem.data_dir("linux", {"HOME": "/h"}) == Path("/h/.local/share")
    old: str | None = os.environ.pop("RK_MODEL_DIR", None)
    try:
        want: Path = sem.data_dir() / "research-kit" / "models" / f"{SETUP}@{REV[:8]}"
        assert sem.model_dir(SETUP) == want
    finally:
        if old is not None:
            os.environ["RK_MODEL_DIR"] = old


def test_manifest_is_the_measured_model() -> None:  # R16: repo, revision, 8 files
    real: Any = sem.SETUPS[SETUP]
    assert real.repo == REPO_ID and real.revision == REV
    assert [f.path for f in real.files] == list(FILES)
    for f in real.files:
        assert re.fullmatch(r"[0-9a-f]{64}", f.sha256) and f.size > 0, f
        # only these file kinds (no pickle), only paths inside the model folder:
        # checked here once, on the constant (fetch no longer checks per call)
        assert f.path.rsplit(".", 1)[-1] in ("onnx", "onnx_data", "safetensors", "json")
        parts: list[str] = f.path.split("/")
        assert not (f.path.startswith("/") or ".." in parts or "" in parts), f
        assert "\\" not in f.path, f


def test_ready_reasons_and_ok() -> None:  # R15, Reported facts
    with env():
        folder, why = sem.ready(SETUP)
        assert folder is None and str(_folder()) in why, why  # files missing
        _put(FILES)
        assert sem.ready(SETUP) == (_folder(), "")
        assert sem.ready("no-such-setup")[0] is None
        (_folder() / "tokenizer.json").write_bytes(b"x")  # wrong size
        assert sem.ready(SETUP)[0] is None
    with env(have=lambda pkg: pkg != "numpy"):
        _put(FILES)
        assert sem.ready(SETUP) == (None, sem.NOT_INSTALLED)
    line: str = UNSUPPORTED + " Intel Macs; word search stays"
    with env(unsupported=line, have=lambda pkg: False):
        _put(FILES)
        assert sem.ready(SETUP) == (None, line)  # first reason wins
    assert sem.UNSUPPORTED == UNSUPPORTED
    assert f"ask the user to run {INSTALL}" in sem.NOT_INSTALLED  # never the agent
    assert "\n" not in sem.NOT_INSTALLED
    # DB-209: the reinstall text says to run `rk semantic on` again afterwards, and
    # differs from the unsupported lines in its first words (DB-208)
    assert sem.NOT_INSTALLED.endswith("; then run rk semantic on again")
    assert not sem.NOT_INSTALLED.startswith("meaning-based search needs onnxruntime 1.")


def test_unsupported_machine_wins_over_an_unknown_setup() -> None:  # D-356, crit10 B1
    """The real ready() (only the machine's facts are faked): on an unsupported
    machine the reason is the UNSUPPORTED line also for an unknown setup name, so
    rk find stays silent; on a supported machine the unknown setup is the reason."""
    old: Callable[[], dict[str, str]] = sem._environment
    try:
        for row in ROWS:
            facts: dict[str, str] = _env(row)
            sem._environment = lambda: facts
            why: str = sem.ready("nope")[1]
            if row[5]:
                assert why == 'unknown semantic setup "nope" in pm/config.json', row[0]
            else:
                assert why.startswith(sem.UNSUPPORTED), (row[0], why)
    finally:
        sem._environment = old


def test_skill_matches_the_unsupported_words() -> None:  # DB-211: DB-208's contract
    """The init step (`rk guide setup`) matches on the UNSUPPORTED words up to the
    colon: a reworded constant must break this test, not the guide silently (W5)."""
    skill: str = (stand.PKG / "guides" / "setup.md").read_text(encoding="utf-8")
    words: str = sem.UNSUPPORTED.split(":")[0]
    assert f"`{words}`" in " ".join(skill.split()), words
    # recall's stderr hint tells these lines apart by the same words (D-356)
    for row in ROWS:
        if not row[5]:
            assert sem.unsupported(_env(row)).startswith(sem.UNSUPPORTED), row[0]


def test_ready_never_hashes_or_connects() -> None:  # D-347: size only per rk find
    with env(opener=lambda *a, **k: (_ for _ in ()).throw(AssertionError("net"))):
        _put(FILES)
        data: bytes = (_folder() / "tokenizer.json").read_bytes()
        (_folder() / "tokenizer.json").write_bytes(b"z" * len(data))  # same size
        assert sem.ready(SETUP) == (_folder(), "")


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


def test_fetch_writes_checked_files() -> None:  # R16
    calls: list[str] = []
    with env(opener=_opener(FILES, calls)):
        got: list[str] = sem.fetch(SETUP, _folder())
        assert sorted(got) == sorted(FILES), got
        for rel, data in FILES.items():
            assert (_folder() / rel).read_bytes() == data
        assert _leftovers(_folder()) == sorted(FILES)  # no temp file stays
        assert len(calls) == len(FILES) and all(
            u.startswith(f"https://huggingface.co/{REPO_ID}/resolve/{REV}/")
            for u in calls
        )
        assert sem.fetch(SETUP, _folder()) == [] and len(calls) == len(FILES)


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


def test_fetch_replaces_a_file_with_a_wrong_hash() -> None:  # D-347
    calls: list[str] = []
    with env(opener=_opener(FILES, calls)):
        _put(FILES)
        data: bytes = (_folder() / "tokenizer.json").read_bytes()
        (_folder() / "tokenizer.json").write_bytes(b"z" * len(data))
        assert sem.fetch(SETUP, _folder()) == ["tokenizer.json"]
        assert (_folder() / "tokenizer.json").read_bytes() == data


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


def test_on_without_config_file_and_with_broken_one() -> None:  # R17, crit7 F5
    with env(opener=_opener(FILES, [])) as d, stubs():
        repo: Path = _repo(d)
        assert _run("on", "--repo", str(repo))[0] == 0
        assert _cfg(repo) == {"semantic": SETUP}  # nothing else added, no "pm"
    with env(opener=_opener(FILES, [])) as d, stubs():
        repo = _repo(d)
        (repo / "pm" / "config.json").write_text("{nope", encoding="utf-8")
        rc, out = _run("on", "--repo", str(repo))
        assert rc == 1 and "config.json" in out, out
        assert (repo / "pm" / "config.json").read_text(encoding="utf-8") == "{nope"


def test_on_failures_write_nothing() -> None:  # R16, R17
    with env(opener=_opener({**FILES, "tokenizer.json": b'{"t": 2}'}, [])) as d:
        repo: Path = _repo(d, {"pm": "tracked"})
        with stubs():
            rc, out = _run("on", "--repo", str(repo))
        assert rc == 1 and str(_folder()) in out, out
        assert _cfg(repo) == {"pm": "tracked"}  # no key without a model
    calls: list[str] = []
    with env(have=lambda p: p == "tokenizers", opener=_opener(FILES, calls)) as d:
        repo = _repo(d, {"pm": "tracked"})
        rc, out = _run("on", "--repo", str(repo))
        assert rc == 1 and INSTALL in out, out
        assert calls == [] and _cfg(repo) == {"pm": "tracked"}
        assert not (d / "models").exists()


def test_on_when_it_cannot_embed_says_so() -> None:  # R17, exp15 not merged yet
    with env(opener=_opener(FILES, [])) as d:
        repo: Path = _repo(d, {"pm": "tracked"})
        with stubs(vectors=False):
            rc, out = _run("on", "--repo", str(repo))
        assert rc == 1 and re.search(r"(?m)^vectors: .*cannot embed", out), out
        assert _cfg(repo)["semantic"] == SETUP  # the model is there, key stays
    with env(opener=_opener(FILES, [])) as d:
        repo = _repo(d, {"pm": "tracked"})

        def boom(folder: Path) -> NoReturn:
            raise sys.modules[
                "research_kit.scripts.ledger.search.vectors"
            ].VectorsError("onnx runtime failed")

        with stubs(load=boom):
            rc, out = _run("on", "--repo", str(repo))
        assert rc == 1 and "vectors: onnx runtime failed" in out, out


def test_on_with_an_in_memory_index_says_so() -> None:  # R11: nothing is stored
    with env(opener=_opener(FILES, [])) as d, stubs(memory=True) as vcalls:
        repo: Path = _repo(d, {"pm": "tracked"})
        rc, out = _run("on", "--repo", str(repo))
        assert rc == 1 and "vectors: the index is in memory" in out, out
        assert not [c for c in vcalls if c[0] == "embed"], vcalls


def test_on_catches_any_embedder_error_and_closes_the_index() -> None:  # crit7 F4
    class Ort(Exception):  # an onnxruntime error during inference
        pass

    def infer(
        con: sqlite3.Connection, model: str,
        emb: Callable[[list[str], bool], list[bytes]],
        docs: list[tuple[str, str]], cap: int | None = 64,
    ) -> NoReturn:
        raise Ort("Non-zero status code returned while running\nnode x")

    with env(opener=_opener(FILES, [])) as d:
        repo: Path = _repo(d, {"pm": "tracked"})
        CLOSED.clear()
        with stubs(embed=infer):
            rc, out = _run("on", "--repo", str(repo))
        assert rc == 1 and len(out.splitlines()) == 4, out  # model, semantic, vectors
        last: str = out.splitlines()[-1]
        assert last.startswith("vectors: ") and "Ort" in last and "node x" in last
        assert CLOSED == [1], CLOSED  # closed on the error path
        CLOSED.clear()
        with stubs():
            assert _run("on", "--repo", str(repo))[0] == 0
        assert CLOSED == [1], CLOSED  # and on the good one
        ledger_model: ModuleType = sys.modules["research_kit.scripts.ledger.core.model"]

        def no_ledger(repo: Path, sync: bool = True) -> NoReturn:
            raise ledger_model.LedgerError("pm/ledger.jsonl:3: broken")

        with stubs():
            sys.modules[
                "research_kit.scripts.ledger.search.index"
            ].open_index = no_ledger
            rc, out = _run("on", "--repo", str(repo))
        assert rc == 1 and out.splitlines()[-1].startswith("vectors: "), out
        assert "broken" in out
        with stubs():
            sys.modules[
                "research_kit.scripts.ledger.search.index"
            ].open_index = no_ledger
            rc, out = _run("status", "--repo", str(repo))
        assert rc == 0 and len(out.splitlines()) == 4, out  # still four lines
        assert "broken" in out.splitlines()[2], out


def test_status_closes_the_index() -> None:  # crit7 F4
    with env() as d, stubs():
        repo: Path = _repo(d, {"semantic": SETUP})
        CLOSED.clear()
        assert _run("status", "--repo", str(repo))[0] == 0
        assert CLOSED == [1], CLOSED


def _worktree(root: Path, name: str = "wt") -> tuple[Path, Path]:
    """(main checkout with pm/ledger.jsonl, a linked worktree of it with its own)."""
    main: Path = root / "main"
    (main / "pm").mkdir(parents=True)
    (main / "pm" / "ledger.jsonl").write_text("", encoding="utf-8")
    (main / ".git" / "worktrees" / name).mkdir(parents=True)
    wt: Path = root / name
    (wt / "pm").mkdir(parents=True)
    (wt / "pm" / "ledger.jsonl").write_text("", encoding="utf-8")
    (wt / ".git").write_text(
        f"gitdir: {main.resolve()}/.git/worktrees/{name}\n", encoding="utf-8"
    )
    return main.resolve(), wt.resolve()


def test_key_is_written_to_the_repos_own_config_only() -> None:  # crit7 F5, arch3 m4
    with env(opener=_opener(FILES, [])) as d, stubs():
        main, wt = _worktree(d)
        (main / "pm" / "config.json").write_text(
            json.dumps({"pm": "local", "base": "dev"}), encoding="utf-8"
        )
        rc, out = _run("off", "--repo", str(wt))  # not on anywhere: nothing to do
        assert rc == 0 and "not on" in out, out
        rc, out = _run("on", "--repo", str(wt))  # no own config: refused, one line
        assert rc == 1 and len(out.strip().splitlines()) == 1, out
        assert str(main) in out and "config.json" in out, out
        assert not (wt / "pm" / "config.json").exists()
        assert _cfg(main) == {"pm": "local", "base": "dev"}  # main untouched
        (main / "pm" / "config.json").write_text(  # on in main: off here is refused
            json.dumps({"pm": "local", "semantic": SETUP}), encoding="utf-8"
        )
        rc, out = _run("off", "--repo", str(wt))
        assert rc == 1 and str(main) in out and not (wt / "pm" / "config.json").exists()
        (main / "pm" / "config.json").write_text(
            json.dumps({"pm": "local", "base": "dev"}), encoding="utf-8"
        )
        rc, out = _run("on", "--repo", str(main))  # in the main checkout: written
        assert rc == 0 and _cfg(main) == {
            "pm": "local", "base": "dev", "semantic": SETUP
        }, out
        (wt / "pm" / "config.json").write_text('{"recall": "off"}', encoding="utf-8")
        assert _run("on", "--repo", str(wt))[0] == 0  # its own config: used
        assert _cfg(wt) == {"recall": "off", "semantic": SETUP}  # no "pm" added
        assert _run("off", "--repo", str(wt))[0] == 0
        assert _cfg(wt) == {"recall": "off"}
    with env() as d:  # off in a worktree where the key is not on at all: nothing
        main, wt = _worktree(d)
        rc, out = _run("off", "--repo", str(wt))
        assert rc == 0 and not (wt / "pm" / "config.json").exists(), out
    with env(opener=_opener(FILES, [])) as d, stubs():  # T-566: no config anywhere
        main, wt = _worktree(d)
        rc, out = _run("on", "--repo", str(wt))
        assert rc == 0 and _cfg(wt) == {"semantic": SETUP}, out
        assert not (main / "pm" / "config.json").exists()


def test_off_removes_only_the_key() -> None:  # R17
    with env() as d:
        repo: Path = _repo(d, {"pm": "local", "recall": "off", "semantic": SETUP})
        rc, out = _run("off", "--repo", str(repo))
        assert rc == 0 and "semantic: off" in out, out
        assert _cfg(repo) == {"pm": "local", "recall": "off"}
        text: str = (repo / "pm" / "config.json").read_text(encoding="utf-8")
        assert _run("off", "--repo", str(repo))[0] == 0  # idempotent
        assert (repo / "pm" / "config.json").read_text(encoding="utf-8") == text
        bare: Path = _repo(d / "x")
        assert _run("off", "--repo", str(bare))[0] == 0
        assert not (bare / "pm" / "config.json").exists()  # nothing to remove


def test_status_prints_four_lines_and_never_fetches() -> None:  # R17, D-347
    def net(url: str, timeout: float = 0) -> io.BytesIO:
        raise AssertionError("status opened a connection")

    with env(opener=net) as d, stubs(entries=5, fresh=2):
        repo: Path = _repo(d, {"pm": "tracked", "semantic": SETUP})
        rc, out = _run("status", "--repo", str(repo))
        lines: list[str] = out.splitlines()
        assert rc == 0 and len(lines) == 4, out
        assert lines[0] == f"semantic: on ({SETUP})", lines
        assert lines[1].startswith(f"model: {_folder()} ") and "missing" in lines[1]
        assert lines[2] == f"vectors: 2 of 5 entries ({_folder().name})", lines
        assert lines[3] == "runtime: onnxruntime 9.9, tokenizers 9.9, numpy 9.9", lines
        _put(FILES)
        assert _run("status", "--repo", str(repo))[1].splitlines()[1] == (
            f"model: {_folder()} ok"
        )
        (_folder() / "tokenizer.json").write_bytes(b"z" * len(FILES["tokenizer.json"]))
        line: str = _run("status", "--repo", str(repo))[1].splitlines()[1]
        assert "tokenizer.json" in line and "SHA-256" in line, line  # hash checked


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
                "research_kit.scripts.ledger.search.vectors"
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


def test_status_with_an_unknown_setup_gives_the_reason() -> None:  # crit7 F2
    with env() as d, stubs():
        repo: Path = _repo(d, {"pm": "tracked", "semantic": "foo"})
        rc, out = _run("status", "--repo", str(repo))
        lines: list[str] = out.splitlines()
        assert rc == 0 and len(lines) == 4 and lines[0] == "semantic: on (foo)", out
        reason: str = sem.ready("foo")[1]
        assert "foo" in reason
        assert lines[1] == f"model: {reason}" and lines[2] == f"vectors: {reason}", out


def test_status_off_and_runtime_reason() -> None:  # R17
    with env(have=lambda p: False) as d, stubs():
        repo: Path = _repo(d, {"pm": "tracked"})
        rc, out = _run("status", "--repo", str(repo))
        lines: list[str] = out.splitlines()
        assert rc == 0 and len(lines) == 4 and lines[0] == "semantic: off", out
        assert lines[3] == f"runtime: {sem.NOT_INSTALLED}", lines
        assert "vectors:" in lines[2]
        with _cwd(d):
            _, out = _run("status")  # outside a repo: four lines too
        assert out.splitlines()[0] == "semantic: off" and len(out.splitlines()) == 4


# ---- stdlib only, no package at import ------------------------------------------


def test_semantic_module_imports_none_of_the_three() -> None:  # R3
    src: str = (stand.SCRIPTS / "ledger" / "search" / "semantic.py").read_text(
        encoding="utf-8"
    )
    assert not re.search(
        r"(?m)^\s*(import|from) (onnxruntime|tokenizers|numpy)\b", src
    )
    assert "pickle" not in src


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

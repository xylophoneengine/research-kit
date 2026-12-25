#!/usr/bin/env python3
"""Tests for vectors.py and the index's `vectors` table: rows per (id, model),
stale rows, what survives a rebuild, the write lock, the cap, the in-memory
index, the text a provider is handed, and `rk index --embed`. A fake embedder
stands in for the model: none of onnxruntime, tokenizers, numpy is needed.
Every test points RK_INDEX_DIR at a temp dir (test_rkindex's repo_dir).
Run: python3 -I test_vectors.py (prints PASS/FAIL per test)."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import math
import os
import sqlite3
import struct
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable, Iterator
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType

HERE: Path = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # -I drops it
import test_stand_in as stand  # noqa: E402


class Skip(Exception):
    """A test that cannot run here: main prints its reason, no PASS."""


def _load(name: str, file: str) -> ModuleType:
    """`file` next to this one: python3 -I drops the script dir from sys.path."""
    if name in sys.modules:
        return sys.modules[name]
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(name, HERE / file)
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


th: ModuleType = _load("test_rkindex", "test_rkindex.py")  # fixture, repo_dir
rkindex: ModuleType = th.rkindex
search_query: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.query"
)
vectors: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.vectors"
)
search_commands: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.commands"
)

MODEL: str = "leaf-ir-int8@abcd1234"
DIM: int = 4


def fake(texts: list[str], is_query: bool) -> list[bytes]:
    """A stand-in model: DIM floats from the sha1 of the text, L2-normalised."""
    out: list[bytes] = []
    for t in texts:
        xs: list[float] = [b - 127.5 for b in hashlib.sha1(t.encode()).digest()[:DIM]]
        n: float = math.sqrt(sum(x * x for x in xs))
        out.append(struct.pack(f"<{DIM}f", *(x / n for x in xs)))
    return out


def sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def stored(con: sqlite3.Connection) -> dict[str, tuple[int, str, bytes]]:
    return {
        r[0]: (r[1], r[2], r[3])
        for r in con.execute(
            "SELECT id, dim, text_hash, v FROM vectors WHERE model = ?", (MODEL,)
        )
    }


def run(argv: list[str]) -> tuple[int, str]:
    """A command of the lookup with stdout caught."""
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        code: int = search_commands.main(argv)
    return code, buf.getvalue()


@contextlib.contextmanager
def semantic_on(
    repo: Path, folder: Path | None, why: str = "", emb: object = fake,
) -> Iterator[None]:
    """The `semantic` key set, semantic.py stubbed (sr11 builds it), and
    vectors.load returning `emb` (or raising it when it is an exception)."""
    (repo / "pm" / "config.json").write_text(
        json.dumps({"pm": "tracked", "semantic": "leaf-ir-int8"})
    )
    stub: ModuleType = ModuleType("semantic")

    def ready(setup: str) -> tuple[Path | None, str]:
        assert setup == "leaf-ir-int8", setup
        return folder, why

    def load(path: Path) -> object:
        assert folder is not None and path == folder, path
        if isinstance(emb, Exception):
            raise emb
        return emb

    setattr(stub, "ready", ready)
    old_load: object = vectors.load
    vectors.load = load
    try:
        with stand.swapped(**{"ledger.search.semantic": stub}):
            yield
    finally:
        vectors.load = old_load


# ---- R9: one row per (id, model), stale rows ----------------------------------


def test_table_and_schema() -> None:
    with th.repo_dir() as repo:
        th.fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            cols: list[tuple[str, int]] = [
                (r[1], r[5]) for r in con.execute("PRAGMA table_info(vectors)")
            ]
            assert cols == [
                ("id", 1), ("model", 2), ("dim", 0), ("text_hash", 0), ("v", 0)
            ], cols
            assert con.execute("PRAGMA user_version").fetchone()[0] == rkindex.SCHEMA
        finally:
            con.close()


def test_docs_text() -> None:
    """rkindex.docs: (id, title + desc) per entry in rid order."""
    with th.repo_dir() as repo:
        th.fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            docs: list[tuple[str, str]] = rkindex.docs(con)
            assert [d[0] for d in docs] == [
                r[0] for r in con.execute("SELECT id FROM entries ORDER BY rid")
            ]
            got: dict[str, str] = dict(docs)
            assert got["D-1"] == (
                "use tabs for indentation in generated files "
                "Generated files are indented with tabs."
            ), got["D-1"]
            assert got["T-1"] == "build the splitter", got["T-1"]
        finally:
            con.close()


def test_stale_row_until_embedded() -> None:
    """R9: edit a desc; the provider omits that id until embed() runs."""
    with th.repo_dir() as repo:
        th.fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            docs: list[tuple[str, str]] = rkindex.docs(con)
            n: int = len(docs)
            assert vectors.embed(con, MODEL, fake, docs) == (n, 0)
            rows: dict[str, tuple[int, str, bytes]] = stored(con)
            for eid, text in docs:
                dim, h, v = rows[eid]
                assert (dim, h, len(v)) == (DIM, sha1(text), 4 * DIM), rows[eid]
                xs: tuple[float, ...] = struct.unpack(f"<{DIM}f", v)
                assert abs(sum(x * x for x in xs) - 1.0) < 1e-5
            score: Callable[..., list[tuple[str, float]]] = vectors.provider(
                con, MODEL, fake
            )
            assert {x[0] for x in score("tabs", docs)} == set(dict(docs))
            assert vectors.embed(con, MODEL, fake, docs) == (0, 0)
            th.put(repo, [th.ev(30, "set", "D-1", {"desc": "Spaces from now on."})])
            assert rkindex.sync(con, repo) == "tail"
            docs = rkindex.docs(con)
            assert "D-1" not in {x[0] for x in score("tabs", docs)}
            assert vectors.count(con, MODEL, docs) == n - 1
            assert vectors.embed(con, MODEL, fake, docs) == (1, 0)
            got: list[tuple[str, float]] = score("tabs", docs)
            assert "D-1" in {x[0] for x in got}
            assert vectors.count(con, MODEL, docs) == n
            q: tuple[float, ...] = struct.unpack(f"<{DIM}f", fake(["tabs"], True)[0])
            d: tuple[float, ...] = struct.unpack(f"<{DIM}f", stored(con)["D-1"][2])
            want: float = sum(a * b for a, b in zip(q, d))
            assert abs(dict(got)["D-1"] - want) < 1e-6, (got, want)
            assert vectors.provider(con, "other@00000000", fake)("x", docs) == []
        finally:
            con.close()


# ---- R10: kept through sync, rebuild, schema change; gone with drop -----------


def test_rows_survive_and_drop() -> None:
    with th.repo_dir() as repo:
        th.fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        n: int = len(rkindex.docs(con))
        vectors.embed(con, MODEL, fake, rkindex.docs(con))
        th.put(repo, [th.add(40, "T-9", "task", "a later task", "open")])
        assert rkindex.sync(con, repo) == "tail"
        assert len(stored(con)) == n, "kept by a tail sync"
        rkindex.rebuild(con, repo)
        assert len(stored(con)) == n, "kept by a rebuild"
        con.execute("PRAGMA user_version = 99")  # another schema, older or newer
        con.close()
        con = rkindex.open_index(repo)
        try:
            assert con.execute("PRAGMA user_version").fetchone()[0] == rkindex.SCHEMA
            assert len(stored(con)) == n, "kept by a schema change"
        finally:
            con.close()
        code, out = run(["index", "drop", "--repo", str(repo)])
        assert (code, out) == (0, "index: dropped\n"), (code, out)
        con = rkindex.open_index(repo)
        try:
            assert stored(con) == {}, "gone with the index file"
        finally:
            con.close()


# ---- R11: no transaction while computing, the lock, the cap, memory -----------


def test_cap_lock_and_memory() -> None:
    with th.repo_dir() as repo, tempfile.TemporaryDirectory() as d:
        th.fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            calls: list[bool] = []

            def watched(texts: list[str], is_query: bool) -> list[bytes]:
                calls.append(con.in_transaction)
                return fake(texts, is_query)

            many: list[tuple[str, str]] = [(f"X-{k}", f"text {k}") for k in range(70)]
            assert vectors.embed(con, MODEL, watched, many) == (64, 6)
            assert vectors.embed(con, MODEL, watched, many) == (6, 0)
            assert calls == [False, False], calls
            assert vectors.embed(con, MODEL, watched, many, cap=None) == (0, 0)
            path: str = th.db_file(con)
            other: sqlite3.Connection = sqlite3.connect(
                path, timeout=0.05, isolation_level=None
            )
            other.execute("BEGIN IMMEDIATE")
            try:
                docs: list[tuple[str, str]] = rkindex.docs(con)
                assert vectors.embed(con, MODEL, fake, docs) == (0, len(docs))
                assert not con.in_transaction
                assert set(stored(con)) == set(dict(many)), "a busy lock writes nothing"
                with semantic_on(repo, Path(d) / MODEL):
                    code, out = run(["find", "storage", "--repo", str(repo)])
                assert code == 0 and "D-4" in out, (code, out)
            finally:
                other.execute("ROLLBACK")
                other.close()
        finally:
            con.close()
        mem: sqlite3.Connection = rkindex._memory(repo)
        try:
            assert rkindex.is_memory(mem)
            docs = rkindex.docs(mem)
            assert vectors.embed(mem, MODEL, fake, docs) == (0, len(docs))
            assert stored(mem) == {}
        finally:
            mem.close()


# ---- R12: the text a provider is handed is docs()'s text ---------------------


def test_search_hands_docs_text() -> None:
    with th.repo_dir() as repo:
        th.fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            vectors.embed(con, MODEL, fake, rkindex.docs(con))
            inner: Callable[..., list[tuple[str, float]]] = vectors.provider(
                con, MODEL, fake
            )
            seen: list[tuple[str, str]] = []

            def capture(q: str, docs: list[tuple[str, str]]) -> list[tuple[str, float]]:
                seen.extend(docs)
                return inner(q, docs)

            search_query.search(con, "storage format file", semantic=capture)
            rows: dict[str, tuple[int, str, bytes]] = stored(con)
            assert {x[0] for x in seen} == set(rows), seen
            for eid, text in seen:
                assert sha1(text) == rows[eid][1], (eid, text)
        finally:
            con.close()


# ---- rk index --embed, and plain rk index loads nothing (R2, W1 part) --------


def test_index_embed() -> None:
    with th.repo_dir() as repo, tempfile.TemporaryDirectory() as d:
        th.fixture(repo)
        code, out = run(["index", "--repo", str(repo)])
        assert code == 0 and out.startswith("index: 9 entries"), (code, out)
        code, out = run(["index", "--embed", "--repo", str(repo)])
        assert code == 1 and out.splitlines()[-1].startswith("vectors: off"), out
        folder: Path = Path(d) / MODEL
        with semantic_on(repo, folder):
            code, out = run(["index", "--embed", "--repo", str(repo)])
            assert code == 0, out
            assert out.splitlines()[-1] == f"vectors: 9 new, 9 of 9 entries ({MODEL})"
            code, out = run(["index", "rebuild", "--embed", "--repo", str(repo)])
            assert code == 0, out
            assert out.splitlines()[-1] == f"vectors: 0 new, 9 of 9 entries ({MODEL})"
            code, out = run(["index", "drop", "--embed", "--repo", str(repo)])
            assert code == 1 and "--embed" in out, out
        why: str = "model: not downloaded (rk semantic on)"
        with semantic_on(repo, None, why):
            code, out = run(["index", "--embed", "--repo", str(repo)])
            assert (code, out.splitlines()[-1]) == (1, f"vectors: {why}"), out
        with semantic_on(repo, folder, emb=vectors.VectorsError("no model here")):
            code, out = run(["index", "--embed", "--repo", str(repo)])
            assert (code, out.splitlines()[-1]) == (1, "vectors: no model here"), out


def test_index_loads_nothing() -> None:
    """R2 (rk index part): with the key set, `rk index` status and rebuild load
    neither vectors.py nor semantic.py nor any of the three packages."""
    code: str = (
        "import importlib.util, sys\n"
        "s = importlib.util.spec_from_file_location('rk', sys.argv[1])\n"
        "rk = importlib.util.module_from_spec(s); s.loader.exec_module(rk)\n"
        "from research_kit.scripts.ledger.search import commands as m\n"
        "for act in ('status', 'rebuild'):\n"
        "    assert m.main(['index', act, '--repo', sys.argv[2]]) == 0\n"
        "names = ('research_kit.scripts.ledger.search.vectors', "
        "'research_kit.scripts.ledger.search.semantic',\n"
        "         'onnxruntime', 'tokenizers', 'numpy')\n"
        "print('loaded:', [n for n in names if n in sys.modules])\n"
    )
    with th.repo_dir() as repo:
        th.fixture(repo)
        (repo / "pm" / "config.json").write_text('{"semantic": "leaf-ir-int8"}')
        done: subprocess.CompletedProcess[str] = subprocess.run(
            [sys.executable, "-I", "-c", code, str(stand.SCRIPTS / "rk.py"), str(repo)],
            capture_output=True, text=True, env=dict(os.environ),
        )
        assert done.returncode == 0, done.stdout + done.stderr
        assert done.stdout.splitlines()[-1] == "loaded: []", done.stdout


def test_load_error_is_one_line() -> None:
    """load() of a folder without the model (or without the packages) raises
    VectorsError, one line of at most 200 characters."""
    with tempfile.TemporaryDirectory() as d:
        try:
            vectors.load(Path(d) / ("x" * 300))
        except vectors.VectorsError as e:
            msg: str = str(e)
            assert msg and "\n" not in msg and len(msg) <= 200, msg
        else:
            raise AssertionError("no VectorsError")


def test_load_turns_the_runtime_s_telemetry_off() -> None:
    """onnxruntime reports to its maker over the network unless told not to
    before it starts; the guide says that nothing but `rk semantic on` opens a
    connection. A value the user has set stays."""
    key: str = "ORT_DISABLE_TELEMETRY"
    old: str | None = os.environ.pop(key, None)
    try:
        for given, want in ((None, "1"), ("0", "0")):
            if given is not None:
                os.environ[key] = given
            with tempfile.TemporaryDirectory() as d:
                try:
                    vectors.load(Path(d))
                except vectors.VectorsError:
                    pass  # no model there
            assert os.environ.get(key) == want, (given, os.environ.get(key))
    finally:
        os.environ.pop(key, None)
        if old is not None:
            os.environ[key] = old


def test_real_model_cosines() -> None:  # DB-207, blind12 F7
    """The one test that runs the real model: it checks pooling, the 2_Dense
    layer, the query prompt, the padding token and the safetensors offsets, which
    every fake above skips. Skips itself, printing why, unless semantic.ready()
    finds the packages and the model folder (RK_MODEL_DIR, else the per-machine
    folder: `rk semantic on` puts it there). The cosines are measured values of
    the pinned model (int8 ONNX, CPU), allowed 1e-3 of drift."""
    sem: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.search.semantic"
    )
    folder: Path | None
    why: str
    folder, why = sem.ready(sem.DEFAULT)
    if folder is None:
        raise Skip(why)
    embed: Callable[[list[str], bool], list[bytes]] = vectors.load(folder)

    def cos(a: bytes, b: bytes) -> float:
        return sum(x * y for x, y in zip(vectors._floats(a), vectors._floats(b)))

    log: str = "The ledger is an append-only event log."
    cats: str = "Cats sleep most of the day."
    q: bytes = embed(["how do I keep a log of every change"], True)[0]
    d: list[bytes] = embed([log, cats], False)
    assert len(q) == len(d[0]) == 4 * 768, (len(q), len(d[0]))
    ql: bytes = embed([log], True)[0]  # the same text with the query prompt
    want: dict[str, float] = {
        "query~log": 0.37798, "query~cats": 0.20541, "log~cats": 0.57854,
        "log~log": 1.0, "query-prompted log~log": 0.67576,
    }
    got: dict[str, float] = {
        "query~log": cos(q, d[0]), "query~cats": cos(q, d[1]),
        "log~cats": cos(d[0], d[1]), "log~log": cos(d[0], d[0]),
        "query-prompted log~log": cos(ql, d[0]),
    }
    for k, v in want.items():
        assert abs(got[k] - v) < 1e-3, (k, got[k], v)
    assert got["query~log"] > got["query~cats"]  # the order that matters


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
        except Skip as e:
            print(f"SKIP {name}: {e}")
        except BaseException as e:  # SystemExit from argparse too
            failed.append(name)
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            if not isinstance(e, AssertionError):
                traceback.print_exc(limit=3, file=sys.stdout)
    if failed:
        print(f"{len(failed)} of {len(tests)} failed: {', '.join(failed)}")
        return 1
    print("all ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())

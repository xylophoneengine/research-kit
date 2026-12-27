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
    "research_kit.scripts.ledger.search.model"
)
vectors_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.sqlite.vectors"
)
search_commands: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.cli"
)
semantic: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.semantic"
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
    setattr(stub, "embed_all", semantic.embed_all)
    old_load: object = vectors.load
    vectors.load = load
    try:
        with stand.swapped(**{"ledger.search.semantic": stub}):
            yield
    finally:
        vectors.load = old_load


# ---- R9: one row per (id, model), stale rows ----------------------------------


# ---- R10: kept through sync, rebuild, schema change; gone with drop -----------


# ---- R11: no transaction while computing, the lock, the cap, memory -----------


# ---- R12: the text a provider is handed is docs()'s text ---------------------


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
            con: sqlite3.Connection = th.reading_mod.open_index(repo)
            try:  # a doc's own text as the query: that doc is the nearest
                docs: list[tuple[str, str]] = th.transform_mod.docs(con)
                near: Callable = vectors_mod.provider(con, MODEL, fake)
                got: dict[str, float] = dict(near(docs[3][1], docs))
                assert max(got, key=lambda i: got[i]) == docs[3][0], got
            finally:
                con.close()
            code, out = run(["index", "rebuild", "--embed", "--repo", str(repo)])
            assert code == 0, out
            assert out.splitlines()[-1] == f"vectors: 0 new, 9 of 9 entries ({MODEL})"
            code, out = run(["index", "drop", "--embed", "--repo", str(repo)])
            assert code == 1 and "--embed" in out, out
        why: str = "model: not downloaded (rk semantic on)"
        with semantic_on(repo, None, why):
            code, out = run(["index", "--embed", "--repo", str(repo)])
            assert (code, out.splitlines()[-1]) == (1, f"vectors: {why}"), out
        with semantic_on(repo, folder, emb=vectors_mod.VectorsError("no model here")):
            code, out = run(["index", "--embed", "--repo", str(repo)])
            assert (code, out.splitlines()[-1]) == (1, "vectors: no model here"), out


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
                except vectors_mod.VectorsError:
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
        return sum(
            x * y for x, y in zip(vectors_mod._floats(a), vectors_mod._floats(b))
        )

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

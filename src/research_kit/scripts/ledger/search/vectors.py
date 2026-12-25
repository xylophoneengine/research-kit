"""Vectors for meaning-based search in research-kit: load the local model, turn
texts into vectors, keep them in the index's `vectors` table, score candidates.

load() is the only place that imports onnxruntime, tokenizers and numpy (the
`semantic` extra); everything else here is standard library, imports nothing
from the kit, and runs on Python 3.9. A vector is `dim` float32 values, little
endian, L2-normalised, stored per (id, model) with the sha1 of the text it was
made from; a row whose hash differs from the text now is stale: never scored,
embedded again.
"""

from __future__ import annotations

import functools
import hashlib
import json
import operator
import os
import sqlite3
import sys
from array import array
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:  # Python itself skips it: only load() imports them
    import numpy
    import onnxruntime
    import tokenizers

# (texts, is_query) -> one 4*dim-byte little-endian float32 L2-normalised vector each
Embed = Callable[[list[str], bool], list[bytes]]
# search.query.SemanticProvider: (query, [(id, text)]) -> [(id, similarity)]
Provider = Callable[[str, list[tuple[str, str]]], list[tuple[str, float]]]
CAP: int = 64  # vectors one `rk find` writes at most
BATCH: int = 8
MAX_TOKENS: int = 256
LINE_MAX: int = 200
ONNX_FILE: str = "onnx/model_quantized.onnx"


class VectorsError(Exception):
    """The model cannot be loaded; str() is one line of at most LINE_MAX chars."""


def _line(text: str) -> str:
    """`text` on one line, cut at LINE_MAX."""
    return " ".join(text.split())[:LINE_MAX]


# ---- the model ----------------------------------------------------------------------


@functools.lru_cache(maxsize=1)  # the viewer asks at every pause of the typing
def load(folder: Path) -> Embed:
    """The embedder of the model in `folder` (the model repo's layout), a `_Model`.
    VectorsError when the packages or the files are not there."""
    # onnxruntime's official builds send usage events to their maker over HTTPS
    # unless this is set before they start (its Privacy.md); rk opens no
    # connection but in `rk semantic on`
    os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")
    try:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Padding, Tokenizer, Truncation
    except ImportError as e:
        raise VectorsError(_line(
            f"meaning-based search needs onnxruntime, tokenizers and numpy: {e}"
        )) from None
    try:
        prompt: str = _query_prompt(folder)
        tok: tokenizers.CompiledTokenizer = _tokenizer(
            folder, Tokenizer, Truncation, Padding
        )
        weight, bias = _dense(folder, np)
        session: onnxruntime.InferenceSession = _session(folder, ort)
    except VectorsError:
        raise
    except Exception as e:  # a missing or broken file, whatever raised it
        raise VectorsError(_line(f"{folder.name}: model does not load: {e}")) from None
    return _Model(np, prompt, tok, weight, bias, session)


class _ModelFile(TypedDict, total=False):
    """A JSON file of the model; each of the files has some of these fields."""

    pooling_mode_mean_tokens: bool
    prompts: dict[str, str]  # by use: "query" goes before a query
    pad_token: str | dict[str, str]  # the token, or an object with it as "content"


class _Tensor(TypedDict):
    """What the head of a safetensors file says of one tensor."""

    dtype: str
    shape: list[int]
    data_offsets: list[int]  # start and end, behind the head


def _json(path: Path) -> _ModelFile:
    """The object in a JSON file of the model."""
    return json.loads(path.read_text(encoding="utf-8"))


def _query_prompt(folder: Path) -> str:
    """The text the model wants before a query; refuses a model whose pooling is not
    the mean, since `_Model` computes no other."""
    if not _json(folder / "1_Pooling/config.json").get("pooling_mode_mean_tokens"):
        raise VectorsError(_line(f"{folder.name}: not a mean-pooling model"))
    return _json(folder / "config_sentence_transformers.json")["prompts"]["query"]


def _tokenizer(
    folder: Path, tokenizer: type[tokenizers.Tokenizer],
    truncation: type[tokenizers.Truncation], padding: type[tokenizers.Padding],
) -> tokenizers.CompiledTokenizer:
    """The model's tokenizer, which cuts at MAX_TOKENS; the last three are the classes
    of the tokenizers package."""
    edit: tokenizers.Tokenizer = tokenizer.from_file(str(folder / "tokenizer.json"))
    edit.truncation = truncation(max_length=MAX_TOKENS)
    named: str | dict[str, str] = _json(folder / "special_tokens_map.json")["pad_token"]
    pad: str = named["content"] if isinstance(named, dict) else named
    # only a compiled tokenizer maps a token to its id; padding to the
    # batch's longest item (length None) replaces tokenizer.json's own
    edit.padding = padding(pad_id=edit.compile().token_to_id(pad), pad_token=pad)
    return edit.compile()


def _dense(folder: Path, np: ModuleType) -> tuple[numpy.ndarray, numpy.ndarray]:
    """Weight and bias of the 2_Dense layer, read without the safetensors package;
    refuses numbers that are not F32."""
    raw: bytes = (folder / "2_Dense/model.safetensors").read_bytes()
    size: int = int.from_bytes(raw[:8], "little")
    head: dict[str, _Tensor] = json.loads(raw[8:8 + size])

    def tensor(key: str) -> numpy.ndarray:
        """One tensor of the file."""
        t: _Tensor = head[key]
        if t["dtype"] != "F32":
            raise VectorsError(_line(f"2_Dense: {key} is {t['dtype']}, not F32"))
        a, b = t["data_offsets"]
        return np.frombuffer(
            raw, dtype="<f4", count=(b - a) // 4, offset=8 + size + a
        ).reshape(t["shape"])

    return tensor("linear.weight"), tensor("linear.bias")


def _session(folder: Path, ort: ModuleType) -> onnxruntime.InferenceSession:
    """The onnxruntime session of the model, on the CPU."""
    opts: onnxruntime.SessionOptions = ort.SessionOptions()
    opts.log_severity_level = 3  # errors only: no warnings on stderr
    return ort.InferenceSession(
        str(folder / ONNX_FILE), opts, providers=["CPUExecutionProvider"]
    )


class _Model:
    """A loaded model; called as an `Embed` it gives the vectors of texts: mean pooling
    over the attention mask, the 2_Dense layer, L2 norm."""

    def __init__(
        self, np: ModuleType, prompt: str, tok: tokenizers.CompiledTokenizer,
        weight: numpy.ndarray, bias: numpy.ndarray,
        session: onnxruntime.InferenceSession,
    ) -> None:
        """Keeps the parts that `load` has read; `np` is numpy."""
        self.np = np
        self.prompt = prompt
        self.tok = tok
        self.weight = weight
        self.bias = bias
        self.session = session
        self.inputs: set[str] = {i.name for i in session.get_inputs()}
        self.hidden: str = session.get_outputs()[0].name  # last_hidden_state

    def __call__(self, texts: list[str], is_query: bool) -> list[bytes]:
        """One vector per text, in their order; queries get the model's query prompt,
        documents none."""
        if is_query:
            texts = [self.prompt + t for t in texts]
        out: list[bytes] = [b""] * len(texts)
        # texts of like length together: a batch is padded to its longest
        order: list[int] = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        for s in range(0, len(texts), BATCH):
            idx: list[int] = order[s:s + BATCH]
            for i, row in zip(idx, self._batch([texts[i] for i in idx])):
                out[i] = row.tobytes()
        return out

    def _batch(self, texts: list[str]) -> numpy.ndarray:
        """The vectors of a few texts, as the rows of one array."""
        np: ModuleType = self.np
        encs: list[tokenizers.Encoding] = self.tok.encode_batch(texts)
        mask: numpy.ndarray = np.array(
            [e.attention_mask for e in encs], dtype=np.int64
        )
        feed: dict[str, numpy.ndarray] = {
            "input_ids": np.array([e.ids for e in encs], dtype=np.int64),
            "attention_mask": mask,
            "token_type_ids": np.array([e.type_ids for e in encs], dtype=np.int64),
        }
        feed = {k: v for k, v in feed.items() if k in self.inputs}
        h: numpy.ndarray = self.session.run([self.hidden], feed)[0]
        m: numpy.ndarray = mask[..., None].astype(np.float32)
        v: numpy.ndarray = (h * m).sum(1) / np.clip(m.sum(1), 1e-9, None)
        v = v @ self.weight.T + self.bias
        v = v / np.clip(np.linalg.norm(v, axis=1, keepdims=True), 1e-9, None)
        return v.astype("<f4")


# ---- the stored vectors -------------------------------------------------------------


def _hash(text: str) -> str:
    """What a row keeps of its text, to see later that the text has changed."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _stale(
    con: sqlite3.Connection, model: str, docs: list[tuple[str, str]]
) -> list[tuple[str, str, str]]:
    """(id, text, hash) of the docs without a fresh row."""
    have: dict[str, str] = dict(
        con.execute(
            "SELECT id, text_hash FROM vectors WHERE model = ?", (model,)
        ).fetchall()
    )
    hashed: list[tuple[str, str, str]] = [(eid, t, _hash(t)) for eid, t in docs]
    return [x for x in hashed if have.get(x[0]) != x[2]]


def embed(
    con: sqlite3.Connection, model: str, embed: Embed, docs: list[tuple[str, str]],
    cap: int | None = CAP,
) -> tuple[int, int]:
    """Embed the docs without a fresh row (`cap` of them at most, None: all) and
    store them: (written, left). Computes with no transaction open, then
    writes in one BEGIN IMMEDIATE; a busy lock writes nothing. Nothing on an
    in-memory index (its rows would die with the process)."""
    todo: list[tuple[str, str, str]] = _stale(con, model, docs)
    if not con.execute("PRAGMA database_list").fetchone()[2] or not todo:
        return 0, len(todo)
    part: list[tuple[str, str, str]] = todo if cap is None else todo[:max(cap, 0)]
    vecs: list[bytes] = embed([text for _, text, _ in part], False) if part else []
    if len(vecs) != len(part):
        raise VectorsError(f"the embedder gave {len(vecs)} vectors for {len(part)}")
    try:
        con.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as e:
        if "locked" in str(e) or "busy" in str(e):
            return 0, len(todo)  # another session writes: the rows we have answer
        raise
    with con:  # commits, or rolls back when it raises
        con.executemany(
            "INSERT OR REPLACE INTO vectors VALUES (?, ?, ?, ?, ?)",
            [(eid, model, len(v) // 4, h, v) for (eid, _, h), v in zip(part, vecs)],
        )
    return len(part), len(todo) - len(part)


def count(con: sqlite3.Connection, model: str, docs: list[tuple[str, str]]) -> int:
    """How many of the docs have a fresh row."""
    return len(docs) - len(_stale(con, model, docs))


# ---- scores -------------------------------------------------------------------------


def _floats(blob: bytes) -> array[float]:
    """A stored vector as numbers, whatever the byte order of this machine."""
    a: array[float] = array("f")
    a.frombytes(blob)
    if sys.byteorder == "big":
        a.byteswap()
    return a


def provider(con: sqlite3.Connection, model: str, embed: Embed) -> Provider:
    """The index's SemanticProvider over the stored rows: (id, cosine) for each
    doc with a fresh row, nothing for the rest; the query is embedded only
    when there is something to score."""

    def score(query: str, docs: list[tuple[str, str]]) -> list[tuple[str, float]]:
        """The cosine of `query` with each doc that has a fresh row."""
        rows: dict[str, tuple[str, bytes]] = {
            r[0]: (r[1], r[2])
            for r in con.execute(
                "SELECT id, text_hash, v FROM vectors WHERE model = ?", (model,)
            ).fetchall()
        }
        fresh: list[tuple[str, bytes]] = [
            (eid, rows[eid][1])
            for eid, text in docs
            if eid in rows and rows[eid][0] == _hash(text)
        ]
        if not fresh:
            return []
        q: array[float] = _floats(embed([query], True)[0])
        # ponytail: a Python dot product (20 ms for 1653 x 768 on 3.15); numpy
        # from load()'s embedder if a ledger grows past ~50k entries
        return [(eid, sum(map(operator.mul, q, _floats(v)))) for eid, v in fresh]

    return score

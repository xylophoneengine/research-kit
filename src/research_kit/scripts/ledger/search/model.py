"""Loads the model, turns text into vectors."""

from __future__ import annotations

import functools
import json
import os
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:  # Python itself skips it: only load() imports them
    import numpy
    import onnxruntime
    import tokenizers

from research_kit.scripts.ledger.persistence import sqlite

BATCH: int = 8
MAX_TOKENS: int = 256
LINE_MAX: int = 200
ONNX_FILE: str = "onnx/model_quantized.onnx"


def _line(text: str) -> str:
    """`text` on one line, cut at LINE_MAX."""
    return " ".join(text.split())[:LINE_MAX]


# ---- the model ----------------------------------------------------------------------
@functools.lru_cache(maxsize=1)  # the viewer asks at every pause of the typing
def load(folder: Path) -> sqlite.vectors.Embed:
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
        raise sqlite.vectors.VectorsError(_line(
            f"meaning-based search needs onnxruntime, tokenizers and numpy: {e}"
        )) from None
    try:
        prompt: str = _query_prompt(folder)
        tok: tokenizers.CompiledTokenizer = _tokenizer(
            folder, Tokenizer, Truncation, Padding
        )
        weight, bias = _dense(folder, np)
        session: onnxruntime.InferenceSession = _session(folder, ort)
    except sqlite.vectors.VectorsError:
        raise
    except Exception as e:  # a missing or broken file, whatever raised it
        raise sqlite.vectors.VectorsError(
            _line(f"{folder.name}: model does not load: {e}")
        ) from None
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
        raise sqlite.vectors.VectorsError(
            _line(f"{folder.name}: not a mean-pooling model")
        )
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
            raise sqlite.vectors.VectorsError(
                _line(f"2_Dense: {key} is {t['dtype']}, not F32")
            )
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

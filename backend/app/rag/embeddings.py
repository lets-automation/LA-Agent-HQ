"""Text embeddings for RAG (384-dim, L2-normalised).

- `e5` (default): intfloat/multilingual-e5-small (English / Hindi / Gujarati) run locally with ONNX Runtime
  (int8 export from Xenova/multilingual-e5-small; downloaded once into FILES_DIR/models). e5 expects the
  "query: " / "passage: " prefixes, mean pooling and normalisation.
- `hash`: dependency-free hashed bag of words (tests, or a server that can't download the model). Lexical only.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from app.config import get_settings

log = logging.getLogger(__name__)

DIM = 384
E5_REPO = "Xenova/multilingual-e5-small"
E5_FILES = ("onnx/model_quantized.onnx", "tokenizer.json")
MAX_TOKENS = 512


class Embedder(Protocol):
    name: str

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


class HashEmbedder:
    """Hashed bag of words. Deterministic, no downloads; good for exact-term matches only.
    (Unigrams only: with 384 buckets, adding bigrams caused more collisions than it added signal.)"""

    name = "hash"

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * DIM
        for g in re.findall(r"\w+", text.lower()):
            h = int.from_bytes(hashlib.blake2b(g.encode(), digest_size=8).digest(), "little")
            v[h % DIM] += 1.0 if (h >> 32) & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


class E5Embedder:
    """multilingual-e5-small via ONNX Runtime (loaded on first use, thread-safe)."""

    name = "e5"

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir
        self._session: Any = None
        self._tokenizer: Any = None
        self._lock = threading.Lock()

    def _load(self) -> None:
        with self._lock:
            if self._session is not None:
                return
            import onnxruntime as ort
            from huggingface_hub import hf_hub_download
            from tokenizers import Tokenizer

            self.cache_dir.mkdir(parents=True, exist_ok=True)
            log.info("Loading embedding model %s (first use downloads ~120 MB)…", E5_REPO)
            model_path, tok_path = (hf_hub_download(E5_REPO, f, cache_dir=str(self.cache_dir)) for f in E5_FILES)
            tok = Tokenizer.from_file(tok_path)
            tok.enable_truncation(MAX_TOKENS)
            tok.enable_padding(pad_id=tok.token_to_id("<pad>") or 1, pad_token="<pad>")
            self._tokenizer = tok
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            self._session = ort.InferenceSession(model_path, opts, providers=["CPUExecutionProvider"])

    def _embed(self, texts: list[str]) -> list[list[float]]:
        import numpy as np

        self._load()
        out: list[list[float]] = []
        for i in range(0, len(texts), 16):
            enc = self._tokenizer.encode_batch(texts[i : i + 16])
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            feeds = {"input_ids": ids, "attention_mask": mask}
            if any(inp.name == "token_type_ids" for inp in self._session.get_inputs()):
                feeds["token_type_ids"] = np.zeros_like(ids)
            hidden = self._session.run(None, feeds)[0]  # (batch, seq, 384)
            m = mask[..., None].astype(np.float32)
            pooled = (hidden * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
            pooled /= np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12, None)
            out.extend(pooled.astype(float).tolist())
        return out

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        return self._embed([f"passage: {t}" for t in texts])

    def embed_query(self, text: str) -> list[float]:
        return self._embed([f"query: {text}"])[0]


_embedder: Embedder | None = None


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        s = get_settings()
        _embedder = E5Embedder(Path(s.files_dir) / "models") if s.embeddings == "e5" else HashEmbedder()
    return _embedder


def set_embedder(embedder: Embedder | None) -> None:
    """Swap the embedder (tests)."""
    global _embedder
    _embedder = embedder

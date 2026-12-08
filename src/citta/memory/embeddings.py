"""Multilingual semantic embedding engine (ONNX multilingual-e5-small + offline fallback)."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

EMBEDDING_DIM = 384


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    if norm <= 1e-12:
        return vec.astype(np.float32)
    return (vec / norm).astype(np.float32)


class EmbeddingEngine:
    """Computes 384-dim L2-normalized vectors for semantic memory search.

    Uses `intfloat/multilingual-e5-small` INT8 ONNX when installed under
    `<models_dir>/embedding/multilingual-e5-small-int8/`, and transparently falls
    back to a deterministic character-trigram hashed projection (384-dim) when
    model weights have not been downloaded yet so local recall never breaks.
    """

    def __init__(self, model_dir: Path | None = None) -> None:
        self.model_dir = model_dir
        self._session = None
        self._tokenizer = None
        self.backend_name = "hash-fallback"
        if model_dir is not None:
            self.try_load(model_dir)

    def try_load(self, model_dir: Path) -> bool:
        self.model_dir = model_dir
        onnx_path = model_dir / "model_quantized.onnx"
        if not onnx_path.exists():
            onnx_path = model_dir / "model.onnx"
        tok_path = model_dir / "tokenizer.json"
        if not (onnx_path.exists() and tok_path.exists()):
            self._session = None
            self._tokenizer = None
            self.backend_name = "hash-fallback"
            return False
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer

            self._tokenizer = Tokenizer.from_file(str(tok_path))
            self._tokenizer.enable_truncation(max_length=256)
            self._tokenizer.enable_padding(length=None)
            self._session = ort.InferenceSession(
                str(onnx_path),
                providers=["CPUExecutionProvider"],
            )
            self.backend_name = "multilingual-e5-small-onnx"
            return True
        except Exception as exc:
            logger.warning("Could not load ONNX embedding model (%s); using hash fallback", exc)
            self._session = None
            self._tokenizer = None
            self.backend_name = "hash-fallback"
            return False

    def embed(self, text: str, *, is_query: bool = False) -> np.ndarray:
        clean = (text or "").strip()
        if not clean:
            return np.zeros(EMBEDDING_DIM, dtype=np.float32)

        if self._session is not None and self._tokenizer is not None:
            prefix = "query: " if is_query else "passage: "
            enc = self._tokenizer.encode(prefix + clean)
            input_ids = np.array([enc.ids], dtype=np.int64)
            attn_mask = np.array([enc.attention_mask], dtype=np.int64)
            inputs = {
                "input_ids": input_ids,
                "attention_mask": attn_mask,
            }
            input_names = {i.name for i in self._session.get_inputs()}
            if "token_type_ids" in input_names:
                inputs["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)
            outputs = self._session.run(None, inputs)
            token_embs = outputs[0][0]  # (seq_len, dim)
            mask = attn_mask[0][:, None].astype(np.float32)
            pooled = (token_embs * mask).sum(axis=0) / np.clip(mask.sum(), 1.0, None)
            if pooled.shape[0] != EMBEDDING_DIM:
                pooled = pooled[:EMBEDDING_DIM]
            return _l2_normalize(pooled)

        # Deterministic multilingual char-trigram + word hashed projection (zero external deps)
        vec = np.zeros(EMBEDDING_DIM, dtype=np.float32)
        lowered = f" {clean.lower()} "
        features: list[str] = [w for w in lowered.split() if len(w) >= 2]
        if len(lowered) >= 3:
            features.extend(lowered[i : i + 3] for i in range(len(lowered) - 2))
        for feat in features[:512]:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=4).digest()
            idx = int.from_bytes(digest[:2], "little") % EMBEDDING_DIM
            sign = 1.0 if (digest[2] & 1) == 0 else -1.0
            vec[idx] += sign
        return _l2_normalize(vec)


def pack_vector(vec: np.ndarray) -> bytes:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    if arr.shape[0] != EMBEDDING_DIM:
        raise ValueError(f"Expected {EMBEDDING_DIM}-dim vector, got {arr.shape[0]}")
    return arr.tobytes()


def unpack_vector(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)

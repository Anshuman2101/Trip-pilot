"""Text to vectors. Every mode uses the same model: vectors from different models don't compare."""

import hashlib
import io
import os
import tarfile
import tempfile
import threading
import zlib
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

import httpx2 as httpx
import numpy as np

from trippilot_agent.fare_rules.keywords import terms

MODEL_NAME = "all-MiniLM-L6-v2"
MODEL_URL = "https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz"
# Pinned: a changed or tampered download is refused.
MODEL_SHA256 = "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3"
DIMENSIONS = 384


class Embedder(Protocol):
    dimensions: int

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        """One unit-length row per text, so a dot product is the cosine similarity."""
        ...


class MiniLMEmbedder:
    """all-MiniLM-L6-v2 on onnxruntime: 384 numbers per text, on the CPU, no API calls.

    Downloaded on first use (about 80 MB) into ``models_dir`` and loaded once.
    """

    dimensions = DIMENSIONS

    def __init__(self, models_dir: Path) -> None:
        self._model_dir = models_dir / MODEL_NAME
        self._lock = threading.Lock()
        self._session = None
        self._tokenizer = None

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        from tokenizers import Padding, Truncation

        session, tokenizer = self._load()
        encodings = tokenizer.encode_batch(
            list(texts),
            truncation=Truncation(max_length=256),
            padding=Padding(pad_id=0, pad_token="[PAD]"),  # to the longest text in the batch
        )
        input_ids = np.array([e.ids for e in encodings], dtype=np.int64)
        attention_mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
        token_vectors = session.run(
            None,
            {
                "input_ids": input_ids,
                "attention_mask": attention_mask,
                "token_type_ids": np.zeros_like(input_ids),
            },
        )[0]
        # Mean of the token vectors, ignoring padding, as the model was trained.
        mask = attention_mask[..., None].astype(np.float32)
        pooled = (token_vectors * mask).sum(axis=1) / np.clip(mask.sum(axis=1), 1e-9, None)
        return _unit_rows(pooled)

    def _load(self):  # noqa: ANN202
        with self._lock:
            if self._session is None:
                import onnxruntime
                from tokenizers import Tokenizer

                onnx_dir = download_model(self._model_dir)
                self._tokenizer = Tokenizer.from_file(str(onnx_dir / "tokenizer.json")).compile()
                self._session = onnxruntime.InferenceSession(
                    str(onnx_dir / "model.onnx"), providers=["CPUExecutionProvider"]
                )
            return self._session, self._tokenizer


class HashingEmbedder:
    """Model-free stand-in for fast tests: hashed word stems. Same words, not same meaning."""

    dimensions = DIMENSIONS

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        vectors = np.zeros((len(texts), self.dimensions), dtype=np.float32)
        for row, text in enumerate(texts):
            for term in terms(text):
                vectors[row, zlib.crc32(term.encode()) % self.dimensions] += 1
        return _unit_rows(vectors)


def download_model(model_dir: Path) -> Path:
    """Download and unpack the model once; returns the folder with model.onnx."""
    onnx_dir = model_dir / "onnx"
    if (onnx_dir / "model.onnx").exists():
        return onnx_dir
    response = httpx.get(MODEL_URL, timeout=300, follow_redirects=True)
    response.raise_for_status()
    if hashlib.sha256(response.content).hexdigest() != MODEL_SHA256:
        raise RuntimeError(f"embedding model from {MODEL_URL} failed its checksum")
    model_dir.mkdir(parents=True, exist_ok=True)
    # Unpack next to the target, then move it in, so a crash never leaves a half-written model.
    with tempfile.TemporaryDirectory(dir=model_dir) as unpacked:
        with tarfile.open(fileobj=io.BytesIO(response.content), mode="r:gz") as archive:
            archive.extractall(unpacked, filter="data")
        os.replace(Path(unpacked) / "onnx", onnx_dir)
    return onnx_dir


def _unit_rows(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return (vectors / np.clip(norms, 1e-12, None)).astype(np.float32)

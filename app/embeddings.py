"""Embedding functions for the vector store, and the rule for choosing one.

EMBEDDING_PROVIDER (in .env):
  onnx   - Chroma's default model (all-MiniLM-L6-v2 on onnxruntime). Runs locally; downloaded
           once, then works offline.
  gemini - Gemini embeddings over HTTPS (needs GEMINI_API_KEY). Fallback if onnxruntime cannot
           load (for example if Windows Device Guard blocks its unsigned DLL).
  hash   - deterministic word-hashing embedding. No model, no network. Used by all tests, and
           as the last resort so the app always starts offline.
  auto   - try onnx, then gemini (if a key is set), then hash. The choice is logged and shown
           at GET /api/health.

Each provider gets its own Chroma folder (var/chroma/<name>) because vectors from different
models have different sizes and cannot share a collection.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import urllib.request
from typing import Any

from chromadb import Documents, EmbeddingFunction, Embeddings

from . import config
from .retry import with_retries

log = logging.getLogger("visa_agent.embeddings")


class HashEmbedding(EmbeddingFunction):
    """Bag of words hashed into a fixed-size vector, then L2-normalised.
    Texts that share words land close together. Crude, but fully deterministic and offline."""

    DIM = 512

    def __init__(self) -> None:
        pass

    @staticmethod
    def name() -> str:
        return "hash"

    def get_config(self) -> dict[str, Any]:
        return {}

    @staticmethod
    def build_from_config(config: dict[str, Any]) -> "HashEmbedding":
        return HashEmbedding()

    @staticmethod
    def _tokens(text: str) -> list[str]:
        words = re.findall(r"[a-z0-9]+", text.lower())
        # crude stemming so "approved"/"approval"/"approve" share a token
        return [w[:6] for w in words if len(w) > 2]

    def __call__(self, input: Documents) -> Embeddings:
        vectors = []
        for text in input:
            vec = [0.0] * self.DIM
            for tok in self._tokens(text):
                bucket = int.from_bytes(hashlib.sha256(tok.encode()).digest()[:4], "big") % self.DIM
                vec[bucket] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


class GeminiEmbedding(EmbeddingFunction):
    """Gemini embedContent over HTTPS (standard library). The key is sent in a header only."""

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self._key = api_key or config.gemini_api_key()
        self.model = model or config.gemini_embed_model()
        if not self._key:
            raise RuntimeError("GEMINI_API_KEY is not set")

    @staticmethod
    def name() -> str:
        return "gemini"

    def get_config(self) -> dict[str, Any]:
        return {"model": self.model}              # never the key

    @staticmethod
    def build_from_config(config: dict[str, Any]) -> "GeminiEmbedding":
        return GeminiEmbedding(model=config.get("model"))

    def _batch(self, texts: list[str]) -> list[list[float]]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:batchEmbedContents"
        body = {"requests": [{"model": f"models/{self.model}", "content": {"parts": [{"text": t}]}} for t in texts]}
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "x-goog-api-key": self._key})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
        return [e["values"] for e in data["embeddings"]]

    def __call__(self, input: Documents) -> Embeddings:
        out: list[list[float]] = []
        for start in range(0, len(input), 100):            # API limit: 100 texts per batch
            chunk = list(input[start:start + 100])
            out.extend(with_retries(lambda: self._batch(chunk), what="gemini.embed"))
        return out


def _onnx() -> EmbeddingFunction:
    from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
    ef = DefaultEmbeddingFunction()
    ef(["probe"])            # forces onnxruntime + model to load now, so a blocked DLL fails here
    return ef


def build_embedding() -> tuple[EmbeddingFunction, str]:
    """Return (embedding_function, provider_name) according to EMBEDDING_PROVIDER."""
    choice = config.provider("EMBEDDING_PROVIDER")
    if choice == "hash":
        return HashEmbedding(), "hash"
    if choice == "onnx":
        return _onnx(), "onnx"
    if choice == "gemini":
        return GeminiEmbedding(), "gemini"
    if choice != "auto":
        raise ValueError(f"Unknown EMBEDDING_PROVIDER '{choice}' (use auto, onnx, gemini or hash)")
    try:
        return _onnx(), "onnx"
    except Exception as e:                                  # DLL blocked, model download failed ...
        log.warning("ONNX embedding unavailable (%s); trying the next option", type(e).__name__)
    if config.gemini_api_key():
        return GeminiEmbedding(), "gemini"
    log.warning("No Gemini key: using the offline hash embedding (lower answer quality)")
    return HashEmbedding(), "hash"

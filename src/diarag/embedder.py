"""嵌入 provider：fastembed / sentence-transformers / hash 兜底。"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import threading
from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence

import numpy as np

from .config import Settings

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[a-zA-Z0-9_]+")
_CJK_RE = re.compile(r"[一-鿿]")


class Embedder(ABC):
    """向量化接口。doc 和 query 分开，便于处理 e5 这类需要前缀的模型。"""

    name: str
    dim: int
    doc_prefix: str = ""
    query_prefix: str = ""

    @abstractmethod
    def embed(self, texts: Sequence[str]) -> list[np.ndarray]: ...

    def embed_query(self, text: str) -> np.ndarray:
        return self.embed_queries([text])[0]

    def embed_queries(self, texts: Sequence[str]) -> list[np.ndarray]:
        if not self.query_prefix:
            return self.embed(texts)
        return self.embed([self.query_prefix + t for t in texts])

    def embed_documents(self, texts: Sequence[str]) -> list[np.ndarray]:
        if not self.doc_prefix:
            return self.embed(texts)
        return self.embed([self.doc_prefix + t for t in texts])

    @staticmethod
    def _normalize(vec: np.ndarray) -> np.ndarray:
        vec = np.asarray(vec, dtype=np.float32)
        norm = float(np.linalg.norm(vec))
        if norm > 1e-12:
            vec = vec / norm
        return vec


class HashEmbedder(Embedder):
    """无依赖兜底：字符/词特征哈希。

    不追求语义质量，只保证离线、可测试、流程可跑通。
    生产环境应安装 fastembed 或 sentence-transformers。
    """

    name = "hash"

    def __init__(self, dim: int = 384):
        self.dim = dim

    @staticmethod
    def _tokens(text: str) -> Iterable[str]:
        lowered = text.lower()
        yield from _WORD_RE.findall(lowered)
        chars = _CJK_RE.findall(lowered)
        yield from chars
        # 中文二元组，弥补单字信息量不足
        yield from ("".join(pair) for pair in zip(chars, chars[1:]))

    def embed(self, texts: Sequence[str]) -> list[np.ndarray]:
        out: list[np.ndarray] = []
        for text in texts:
            vec = np.zeros(self.dim, dtype=np.float32)
            for token in self._tokens(text):
                digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
                hashed = int.from_bytes(digest, "little")
                idx = hashed % self.dim
                sign = 1.0 if (hashed >> 63) & 1 else -1.0
                vec[idx] += sign * (1.0 + math.log1p(len(token)))
            out.append(self._normalize(vec))
        return out


class FastEmbedEmbedder(Embedder):
    def __init__(
        self,
        model_name: str,
        cache_dir: str | None = None,
        threads: int | None = None,
    ):
        from fastembed import TextEmbedding  # 延迟导入，未安装时由上层降级

        kwargs = {"threads": threads} if threads else {}
        self._model = TextEmbedding(model_name=model_name, cache_dir=cache_dir, **kwargs)
        self.name = f"fastembed:{model_name}"
        probe = next(iter(self._model.embed(["dimension probe"])))
        self.dim = int(np.asarray(probe).size)
        if "e5" in model_name.lower():
            self.doc_prefix = "passage: "
            self.query_prefix = "query: "

    def embed(self, texts: Sequence[str]) -> list[np.ndarray]:
        return [self._normalize(v) for v in self._model.embed(list(texts))]


class SentenceTransformerEmbedder(Embedder):
    def __init__(self, model_name: str):
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(model_name)
        self.name = f"st:{model_name}"
        self.dim = int(self._model.get_sentence_embedding_dimension())
        self._lock = threading.Lock()
        if "e5" in model_name.lower():
            self.doc_prefix = "passage: "
            self.query_prefix = "query: "

    def embed(self, texts: Sequence[str]) -> list[np.ndarray]:
        with self._lock:
            vectors = self._model.encode(
                list(texts),
                batch_size=32,
                show_progress_bar=False,
                normalize_embeddings=True,
            )
        return [self._normalize(v) for v in vectors]


_EMBEDDER_CACHE: dict[tuple, Embedder] = {}
_CACHE_LOCK = threading.Lock()


def _build_one(provider: str, model: str, cache_dir: str | None, threads: int | None) -> Embedder:
    if provider == "hash":
        return HashEmbedder()
    if provider == "fastembed":
        return FastEmbedEmbedder(model, cache_dir, threads=threads)
    if provider in ("sentence-transformers", "sentence_transformers", "st"):
        return SentenceTransformerEmbedder(model)
    raise ValueError(f"未知的 embedding provider: {provider}")


def get_embedder(settings: Settings) -> Embedder:
    provider = settings.embed_provider
    candidates: list[str]
    if provider == "auto":
        candidates = ["fastembed", "sentence_transformers", "hash"]
    else:
        candidates = [provider]

    threads = settings.embed_threads
    if threads <= 0:
        threads = min(16, os.cpu_count() or 4)
    key = (provider, settings.embed_model, str(settings.model_cache_dir), threads)
    with _CACHE_LOCK:
        cached = _EMBEDDER_CACHE.get(key)
        if cached is not None:
            return cached

        last_error: Exception | None = None
        for candidate in candidates:
            try:
                embedder = _build_one(
                    candidate,
                    settings.embed_model,
                    str(settings.model_cache_dir),
                    threads,
                )
                logger.info("Embedding provider: %s (dim=%s)", embedder.name, embedder.dim)
                _EMBEDDER_CACHE[key] = embedder
                return embedder
            except Exception as exc:  # noqa: BLE001 - 逐个降级
                last_error = exc
                logger.warning("Embedding provider %s 不可用: %s", candidate, exc)

        logger.warning(
            "全部 embedding provider 不可用，回退到 hash（检索质量有限）: %s", last_error
        )
        embedder = HashEmbedder()
        _EMBEDDER_CACHE[key] = embedder
        return embedder

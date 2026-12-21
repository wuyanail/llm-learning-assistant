"""文本向量化：优先走可配置的 OpenAI 兼容接口，未配置时使用确定性的模拟向量。"""
from __future__ import annotations

import hashlib
import math
import re
from functools import lru_cache

import httpx

from app.config import get_settings

_TOKEN_RE = re.compile(r"[\w\u4e00-\u9fff]+")


def mock_embed(texts: list[str], dim: int) -> list[list[float]]:
    """确定性模拟向量：基于 token 哈希叠加，用于无接口时的开发与测试。"""
    out: list[list[float]] = []
    for text in texts:
        vec = [0.0] * dim
        for tok in _TOKEN_RE.findall(text.lower()):
            digest = hashlib.md5(tok.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "little") % dim
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        out.append([v / norm for v in vec])
    return out


def api_embed(texts: list[str], base: str, key: str, model: str) -> list[list[float]]:
    url = base.rstrip("/") + "/embeddings"
    resp = httpx.post(
        url,
        headers={"Authorization": f"Bearer {key}"},
        json={"model": model, "input": texts},
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()
    items = sorted(data["data"], key=lambda x: x["index"])
    return [it["embedding"] for it in items]


class Embedder:
    def __init__(self) -> None:
        self.s = get_settings()
        self._use_api = (not self.s.embedding_mock) and bool(self.s.embedding_api_key)

    def embed(self, texts: list[str]) -> list[list[float]]:
        if self._use_api:
            base = self.s.embedding_api_base or self.s.llm_api_base
            key = self.s.embedding_api_key or self.s.llm_api_key
            return api_embed(texts, base, key, self.s.embedding_model)
        return mock_embed(texts, self.s.embedding_dim)


@lru_cache
def get_embedder() -> Embedder:
    return Embedder()

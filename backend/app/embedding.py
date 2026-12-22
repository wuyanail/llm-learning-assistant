"""文本向量化：优先走可配置的 OpenAI 兼容接口，未配置时使用确定性的模拟向量。"""
from __future__ import annotations

import hashlib
import math
import re
import time
from functools import lru_cache

import httpx

from app.config import get_settings
from app.usage_store import record_usage_event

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


def _estimate_embedding_tokens(texts: list[str]) -> int:
    value = "".join(str(t or "") for t in texts)
    if not value:
        return 0
    cjk = sum(1 for ch in value if "\u3000" <= ch <= "\u9fff")
    other = len(value) - cjk
    return max(1, int(cjk + other / 4 + 0.5))


def api_embed(texts: list[str], base: str, key: str, model: str, scene: str = "embedding") -> list[list[float]]:
    url = base.rstrip("/") + "/embeddings"
    started = time.perf_counter()
    data = None
    success = False
    err_text = ""
    try:
        resp = httpx.post(
            url,
            headers={"Authorization": f"Bearer {key}"},
            json={"model": model, "input": texts},
            timeout=60,
        )
        resp.raise_for_status()
        data = resp.json()
        items = sorted(data["data"], key=lambda x: x["index"])
        success = True
        return [it["embedding"] for it in items]
    except Exception as e:
        err_text = f"{type(e).__name__}: {e}"
        raise
    finally:
        elapsed = int(round((time.perf_counter() - started) * 1000))
        u = data.get("usage") if isinstance(data, dict) else None
        if isinstance(u, dict):
            total = int(u.get("total_tokens", u.get("prompt_tokens", 0)) or 0)
            prompt = int(u.get("prompt_tokens", total) or 0)
            usage_estimated = False
        else:
            total = 0
            prompt = 0
            usage_estimated = True
        if success and total == 0 and prompt == 0:
            total = prompt = _estimate_embedding_tokens(texts)
            usage_estimated = True
        record_usage_event(
            call_type="embedding", scene=scene, model=model, prompt_tokens=prompt, completion_tokens=0,
            total_tokens=total, estimated=usage_estimated, success=success, duration_ms=elapsed, error=err_text,
        )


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

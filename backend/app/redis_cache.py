"""可选 Redis L2 缓存客户端（标准库 socket 实现，无第三方依赖）。

- 默认自动探测本机 127.0.0.1:6379；配置 REDIS_URL 可指定 host/port/db/密码（支持 redis:// 与 rediss://）。
- 主机没有 Redis 或连接失败时：立即回退 SQLite，并在冷却时间（默认 15 秒）后再次探测；
  因此 Redis 稍后启动也可自动恢复使用，无需重启后端（热启动）。
- 所有缓存方法都吞掉 Redis 异常并返回未命中/失败，保证缓存故障不影响主业务。
"""
from __future__ import annotations

import json
import hashlib
import socket
import ssl
import threading
import time
from collections.abc import Iterable
from functools import lru_cache
from urllib.parse import unquote, urlparse

from app.config import get_settings


class RedisReplyError(Exception):
    pass


def _encode_command(args: Iterable[object]) -> bytes:
    parts: list[bytes] = []
    for a in args:
        if isinstance(a, bytes):
            b = a
        else:
            b = str(a).encode("utf-8")
        parts.append(b"$" + str(len(b)).encode("ascii") + b"\r\n" + b + b"\r\n")
    return b"*" + str(len(parts)).encode("ascii") + b"\r\n" + b"".join(parts)


def _read_reply(fp):
    line = fp.readline()
    if not line:
        raise ConnectionError("Redis 连接已关闭")
    prefix, data = line[:1], line[1:].strip()
    if prefix == b"+":
        return data.decode("utf-8", "replace")
    if prefix == b"-":
        raise RedisReplyError(data.decode("utf-8", "replace"))
    if prefix == b":":
        return int(data)
    if prefix == b"$":
        n = int(data)
        if n == -1:
            return None
        payload = fp.read(n)
        if len(payload) != n:
            raise ConnectionError("Redis 响应被截断")
        fp.read(2)
        return payload
    if prefix == b"*":
        n = int(data)
        if n == -1:
            return None
        return [_read_reply(fp) for _ in range(n)]
    raise ConnectionError(f"无法识别的 Redis 响应前缀: {prefix!r}")


class RedisCache:
    def __init__(
        self,
        url: str | None = None,
        enabled: bool | None = None,
        timeout: float = 0.35,
        retry_cooldown_seconds: float = 15.0,
    ) -> None:
        s = get_settings()
        self.enabled = bool(s.redis_enabled if enabled is None else enabled)
        self.url = (url or s.redis_url or "redis://127.0.0.1:6379/0").strip()
        self.timeout = float(timeout)
        self.cooldown = float(retry_cooldown_seconds)
        self._lock = threading.Lock()
        self._unavailable_until = 0.0
        self._available: bool | None = None
        self._last_error = ""
        self._host = "127.0.0.1"
        self._port = 6379
        self._db = 0
        self._username = ""
        self._password = ""
        self._tls = False
        try:
            u = urlparse(self.url)
            if u.scheme not in ("redis", "rediss"):
                self.enabled = False
                self._last_error = "仅支持 redis:// 或 rediss:// URL"
            else:
                self._host = u.hostname or "127.0.0.1"
                self._port = u.port or 6379
                self._db = int((u.path or "/0").strip("/") or 0)
                self._username = unquote(u.username or "") if u.username else ""
                self._password = unquote(u.password or "") if u.password else ""
                self._tls = u.scheme == "rediss"
        except Exception as e:
            self.enabled = False
            self._last_error = str(e)[:200]

    def _command(self, *args: object):
        if not self.enabled:
            return None
        now = time.monotonic()
        with self._lock:
            if now < self._unavailable_until:
                return None
        try:
            raw = socket.create_connection((self._host, self._port), timeout=self.timeout)
            raw.settimeout(self.timeout)
            if self._tls:
                raw = ssl.create_default_context().wrap_socket(raw, server_hostname=self._host)
            fp = raw.makefile("rb")
            try:
                if self._password:
                    auth_args: tuple[object, ...] = ("AUTH", self._username, self._password) if self._username else ("AUTH", self._password)
                    raw.sendall(_encode_command(auth_args))
                    _read_reply(fp)
                if self._db:
                    raw.sendall(_encode_command(("SELECT", self._db)))
                    _read_reply(fp)
                raw.sendall(_encode_command(args))
                reply = _read_reply(fp)
            finally:
                try:
                    fp.close()
                finally:
                    raw.close()
            with self._lock:
                self._available = True
                self._last_error = ""
                self._unavailable_until = 0.0
            return reply
        except Exception as e:
            with self._lock:
                # 熔断冷却：Redis 不可用时短时间跳过以避免每个请求都等待连接超时
                self._unavailable_until = now + self.cooldown
                self._available = False
                self._last_error = f"{type(e).__name__}: {e}"[:200]
            return None

    def ping(self) -> bool:
        return self._command("PING") in ("PONG", b"PONG")

    def get_json(self, key: str):
        raw = self._command("GET", key)
        if raw is None:
            return None
        try:
            text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
            return json.loads(text)
        except Exception:
            self._command("DEL", key)
            return None

    def set_json(self, key: str, value, ttl: int = 300) -> bool:
        try:
            raw = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            return False
        return self._command("SET", key, raw, "EX", max(1, int(ttl or 300))) is not None

    def delete(self, key: str) -> bool:
        return self._command("DEL", key) is not None

    def status(self) -> dict:
        """当前缓存状态（不含凭据）；available=None 表示尚未探测过。"""
        with self._lock:
            return {
                "enabled": bool(self.enabled),
                "available": self._available,
                "last_error": self._last_error,
            }


@lru_cache
def get_redis_cache() -> RedisCache:
    s = get_settings()
    return RedisCache(
        url=s.redis_url,
        enabled=s.redis_enabled,
        timeout=s.redis_connect_timeout_seconds,
        retry_cooldown_seconds=s.redis_retry_cooldown_seconds,
    )


def reset_redis_cache() -> None:
    """测试或配置热更新时清空单例（正常业务无需调用）。"""
    get_redis_cache.cache_clear()


@lru_cache
def cache_namespace() -> str:
    """同一 Redis 可能服务多个项目副本/测试数据目录，key 加数据目录哈希避免串用。"""
    s = get_settings()
    digest = hashlib.sha1(str(s.store_dir.resolve()).encode("utf-8")).hexdigest()[:8]
    return f"{s.redis_key_namespace or 'llm'}:{digest}"

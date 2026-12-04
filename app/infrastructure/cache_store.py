"""热点字节缓存、滑动窗口限流与故障分级降级基础设施。"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import logging
import math
import threading
import time
from typing import Callable, Literal, Protocol
from uuid import uuid4

from redis.exceptions import RedisError

logger = logging.getLogger(__name__)
RateScope = Literal["login", "ask", "batch", "signup", "signup_global"]

_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, '-inf', now_ms - window_ms)
local count = redis.call('ZCARD', key)
if count >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry_ms = window_ms
    if oldest[2] then
        retry_ms = tonumber(oldest[2]) + window_ms - now_ms
    end
    if retry_ms < 1000 then retry_ms = 1000 end
    return {0, math.ceil(retry_ms / 1000)}
end
redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms)
return {1, 0}
"""


class CacheBackendError(Exception):
    """缓存或限流底层存储连接/读写异常。"""


class RateLimitExceeded(Exception):
    """滑动窗口配额超限，携带需要等待的秒数。"""

    def __init__(self, retry_after: int):
        self.retry_after = max(1, int(retry_after))
        super().__init__("rate limit exceeded")


class GuardUnavailableError(Exception):
    """Fail-closed 模式下限流后端不可用。"""


@dataclass(frozen=True)
class RatePolicy:
    window_seconds: int = 60
    login: int = 10
    ask: int = 20
    batch: int = 10
    signup: int = 5
    signup_global: int = 30

    def limit_for(self, scope: RateScope) -> int:
        return getattr(self, scope)


class CacheBackend(Protocol):
    def get_bytes(self, key: str) -> bytes | None: ...
    def set_bytes(self, key: str, value: bytes, ttl_seconds: int) -> None: ...
    def allow_rate(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]: ...
    def ready(self) -> bool: ...
    def close(self) -> None: ...


class MemoryCacheBackend:
    """单机与测试内存后端：支持注入时钟精确验证 TTL 淘汰与滑动窗口边界。"""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._kv: dict[str, tuple[bytes, float]] = {}
        self._windows: dict[str, deque[float]] = {}

    def get_bytes(self, key: str) -> bytes | None:
        now = self._clock()
        with self._lock:
            entry = self._kv.get(key)
            if entry is None:
                return None
            payload, expires_at = entry
            if now >= expires_at:
                self._kv.pop(key, None)
                return None
            return payload

    def set_bytes(self, key: str, value: bytes, ttl_seconds: int) -> None:
        now = self._clock()
        with self._lock:
            self._kv[key] = (bytes(value), now + ttl_seconds)

    def allow_rate(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = self._clock()
        cutoff = now - window_seconds
        with self._lock:
            q = self._windows.setdefault(key, deque())
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, math.ceil(q[0] + window_seconds - now))
                return False, retry_after
            q.append(now)
            return True, 0

    def ready(self) -> bool:
        return True

    def close(self) -> None:
        pass


class RedisCacheBackend:
    """生产多实例共享 Redis 后端：使用单次 Lua 脚本保证滑动窗口原子性。"""

    def __init__(self, client, prefix: str = "ppt:v1:"):
        self._client = client
        self._prefix = prefix

    def _k(self, key: str) -> str:
        return f"{self._prefix}{key}"

    def get_bytes(self, key: str) -> bytes | None:
        try:
            raw = self._client.get(self._k(key))
        except RedisError as exc:
            raise CacheBackendError("redis get failed") from exc
        if raw is None:
            return None
        return bytes(raw) if isinstance(raw, (bytes, bytearray)) else raw.encode("utf-8")

    def set_bytes(self, key: str, value: bytes, ttl_seconds: int) -> None:
        try:
            self._client.set(self._k(key), value, ex=ttl_seconds)
        except RedisError as exc:
            raise CacheBackendError("redis set failed") from exc

    def allow_rate(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now_ms = int(time.time() * 1000)
        window_ms = int(window_seconds * 1000)
        member = f"{now_ms}:{uuid4().hex[:8]}"
        try:
            res = self._client.eval(_SLIDING_WINDOW_LUA, 1, self._k(key), now_ms, window_ms, limit, member)
        except RedisError as exc:
            raise CacheBackendError("redis rate eval failed") from exc
        return bool(int(res[0])), int(res[1])

    def ready(self) -> bool:
        try:
            return bool(self._client.ping())
        except RedisError:
            return False

    def close(self) -> None:
        try:
            self._client.close()
        except RedisError:
            pass


class ServiceGuard:
    """统一封装知识库字节缓存回退与 Fail-open / Fail-closed 分级限流。"""

    def __init__(self, backend: CacheBackend, *, policy: RatePolicy = RatePolicy(),
                 kb_ttl: int = 1800, fail_closed: bool = False):
        self.backend = backend
        self.policy = policy
        self.kb_ttl = kb_ttl
        self.fail_closed = fail_closed

    def get_kb_bytes(self, object_key: str) -> bytes | None:
        try:
            return self.backend.get_bytes(f"kb:raw:{object_key}")
        except CacheBackendError as exc:
            logger.warning("KB cache read unavailable (%s); falling back to object store", exc)
            return None

    def set_kb_bytes(self, object_key: str, raw: bytes) -> None:
        try:
            self.backend.set_bytes(f"kb:raw:{object_key}", raw, self.kb_ttl)
        except CacheBackendError as exc:
            logger.warning("KB cache write skipped (%s)", exc)

    def check_rate(self, scope: RateScope, subject: str, *, fail_closed: bool | None = None) -> None:
        limit = self.policy.limit_for(scope)
        strict = self.fail_closed if fail_closed is None else fail_closed
        try:
            allowed, retry_after = self.backend.allow_rate(
                f"rl:{scope}:{subject}", limit, self.policy.window_seconds,
            )
        except CacheBackendError as exc:
            if strict:
                raise GuardUnavailableError("rate limit backend unavailable") from exc
            logger.warning("Rate limiter unavailable in demo mode (%s); allowing %s", exc, scope)
            return
        if not allowed:
            raise RateLimitExceeded(retry_after)

    def close(self) -> None:
        self.backend.close()

"""Redis-кэш (cache-aside). Кэш НЕ источник истины: при недоступности Redis сервис работает через БД."""
import json
import logging
import os
from typing import Any, Optional

from prometheus_client import Counter
from redis.asyncio import Redis
from redis.exceptions import RedisError

from .logs import SERVICE_NAME, log_event

log = logging.getLogger("cache")
CACHE_OPS = Counter("cache_operations_total", "Операции с кэшем", ["service", "result"])
_ERRORS = (RedisError, OSError)


class Cache:
    def __init__(self, url: Optional[str] = None):
        self.redis = Redis.from_url(
            url or os.environ["REDIS_URL"],
            decode_responses=True,
            socket_timeout=0.3,  # короткие таймауты: медленный кэш хуже отсутствующего
            socket_connect_timeout=0.3,
        )

    def _fail(self, op: str, exc: Exception) -> None:
        CACHE_OPS.labels(SERVICE_NAME, "error").inc()
        log_event(log, logging.WARNING, "cache unavailable, degrade to DB", op=op, error=str(exc))

    async def get_json(self, key: str) -> Optional[Any]:
        try:
            raw = await self.redis.get(key)
        except _ERRORS as exc:
            self._fail("get", exc)
            return None
        CACHE_OPS.labels(SERVICE_NAME, "hit" if raw is not None else "miss").inc()
        return json.loads(raw) if raw is not None else None

    async def set_json(self, key: str, value: Any, ttl: int) -> None:
        try:
            await self.redis.set(key, json.dumps(value, ensure_ascii=False), ex=ttl)
        except _ERRORS as exc:
            self._fail("set", exc)

    async def delete(self, *keys: str) -> None:
        if not keys:
            return
        try:
            await self.redis.delete(*keys)
        except _ERRORS as exc:
            self._fail("delete", exc)

    async def delete_prefix(self, prefix: str) -> None:
        try:
            keys = [k async for k in self.redis.scan_iter(match=f"{prefix}*", count=200)]
            if keys:
                await self.redis.delete(*keys)
        except _ERRORS as exc:
            self._fail("delete_prefix", exc)

    async def status(self) -> str:
        try:
            await self.redis.ping()
            return "ok"
        except _ERRORS:
            return "down"

    async def close(self) -> None:
        try:
            await self.redis.aclose()
        except _ERRORS:
            pass

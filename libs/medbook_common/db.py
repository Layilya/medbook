"""PostgreSQL: пул соединений с ретраями и автоматическим переключением на реплику после failover."""
import asyncio
import json
import logging
import os
import uuid
from datetime import date, datetime, tzinfo
from typing import Awaitable, Callable, Optional

import asyncpg

from .logs import log_event

log = logging.getLogger("db")


async def _init_connection(conn: asyncpg.Connection) -> None:
    # jsonb <-> dict автоматически
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


async def create_pool(dsn: Optional[str] = None, attempts: int = 60) -> asyncpg.Pool:
    """Создаёт пул. DSN содержит два хоста (primary и replica); target_session_attrs=read-write
    гарантирует, что пишем только в узел, который сейчас является primary. После промоута реплики
    новые соединения сами уйдут на неё."""
    dsn = dsn or os.environ["DATABASE_URL"]
    delay = 1.0
    for attempt in range(1, attempts + 1):
        try:
            return await asyncpg.create_pool(
                dsn,
                min_size=1,
                max_size=int(os.getenv("DB_POOL_MAX", "10")),
                command_timeout=5,
                timeout=5,
                target_session_attrs=os.getenv("DB_TARGET_SESSION_ATTRS", "read-write"),
                init=_init_connection,
            )
        except Exception as exc:
            log_event(log, logging.WARNING, "database not ready, retrying", attempt=attempt, error=str(exc))
            await asyncio.sleep(delay)
            delay = min(delay * 2, 5.0)
    raise RuntimeError("PostgreSQL недоступен")


async def run_migrations(
    pool: asyncpg.Pool,
    sql: str,
    lock_key: int,
    seed: Optional[Callable[[asyncpg.Connection], Awaitable[None]]] = None,
) -> None:
    """Миграции под advisory lock: несколько реплик сервиса стартуют одновременно и не мешают друг другу."""
    async with pool.acquire() as conn:
        await conn.execute("SELECT pg_advisory_lock($1)", lock_key)
        try:
            await conn.execute(sql)
            if seed is not None:
                await seed(conn)
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", lock_key)
    log.info("migrations applied")


def load_schema(name: str) -> str:
    """Читает SQL-файл схемы db/<name>.sql (в образе — /app/db)."""
    path = os.path.join(os.getenv("SCHEMA_DIR", "/app/db"), f"{name}.sql")
    with open(path, encoding="utf-8") as f:
        return f.read()


async def ping(pool: asyncpg.Pool) -> dict:
    async with pool.acquire(timeout=2) as conn:
        await conn.fetchval("SELECT 1")
    return {"db": "ok"}


def row_to_dict(row, tz: Optional[tzinfo] = None) -> dict:
    out = {}
    for key, value in dict(row).items():
        if isinstance(value, datetime):
            if tz is not None and value.tzinfo is not None:
                value = value.astimezone(tz)
            out[key] = value.isoformat()
        elif isinstance(value, date):
            out[key] = value.isoformat()
        elif isinstance(value, uuid.UUID):
            out[key] = str(value)
        else:
            out[key] = value
    return out

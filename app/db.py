from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

from app.config import settings

pool = AsyncConnectionPool(settings.database_url, min_size=2, max_size=30, open=False,
                           kwargs={"row_factory": dict_row})
redis = Redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=5)


async def migrate():
    async with pool.connection() as conn:
        await conn.execute("SELECT pg_advisory_xact_lock(804210)")
        await conn.execute(Path(__file__).with_name("schema.sql").read_text())


async def one(conn, sql, params=()):
    return await (await conn.execute(sql, params)).fetchone()


async def all_rows(conn, sql, params=()):
    return await (await conn.execute(sql, params)).fetchall()

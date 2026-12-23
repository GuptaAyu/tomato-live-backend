import asyncio
import os
import sys

import httpx
import pytest
import pytest_asyncio

os.environ.setdefault("DATABASE_URL", "postgresql://tomato:tomato@localhost:5432/tomato_test")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")
os.environ["JWT_SECRET"] = "test-only-secret-with-at-least-32-characters"
os.environ["WEBHOOK_SECRET"] = "whsec_aiopen_r2_test"
os.environ["EVAL_ENABLED"] = "true"
os.environ["WORKER_ENABLED"] = "false"
os.environ["OPENAI_API_KEY"] = ""

from app.db import pool, redis  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def event_loop_policy():
    return asyncio.WindowsSelectorEventLoopPolicy() if sys.platform == "win32" else asyncio.DefaultEventLoopPolicy()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def running_app():
    assert os.environ["DATABASE_URL"].split("?")[0].endswith("_test"), "Tests require a dedicated *_test database"
    assert os.environ["REDIS_URL"].endswith("/15"), "Tests require dedicated Redis DB 15"
    async with app.router.lifespan_context(app):
        yield app


@pytest_asyncio.fixture(loop_scope="session")
async def client(running_app):
    async with pool.connection() as conn:
        await conn.execute("TRUNCATE actors,orders,offers,dispatch_jobs,payment_events,order_events RESTART IDENTITY CASCADE")
    await redis.flushdb()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=running_app), base_url="http://test") as client:
        yield client

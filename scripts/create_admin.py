"""Run on the server: python -m scripts.create_admin. Treat the printed token as a secret."""
import asyncio
import sys
from uuid import uuid4

from app.auth import token_for
from app.db import migrate, one, pool


async def main():
    await pool.open()
    await migrate()
    async with pool.connection() as conn:
        actor = await one(conn, "INSERT INTO actors(id,role,lat,lng) VALUES(%s,'admin',0,0) RETURNING *", (uuid4(),))
    print(token_for(actor))
    await pool.close()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())

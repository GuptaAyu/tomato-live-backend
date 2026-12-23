import asyncio
import logging
from uuid import uuid4

from app.auth import require_role
from app.config import settings
from app.db import all_rows, one, pool, redis
from app.errors import APIError
from app.locations import nearby, prune_offline
from app.orders import get_order, public_order, record_event

log = logging.getLogger(__name__)


async def dispatch_once():
    async with pool.connection() as conn:
        job = await one(conn, "SELECT * FROM dispatch_jobs WHERE available_at<=clock_timestamp() "
                        "ORDER BY available_at FOR UPDATE SKIP LOCKED LIMIT 1")
        if not job:
            return False
        order = await get_order(conn, job["order_id"], lock=True)
        if order["status"] != "READY" or order["rider_id"]:
            await conn.execute("DELETE FROM dispatch_jobs WHERE order_id=%s", (order["id"],))
            return True
        offer = await one(conn, "SELECT *,expires_at>clock_timestamp() AS live FROM offers "
                          "WHERE order_id=%s AND status='PENDING' FOR UPDATE", (order["id"],))
        if offer:
            if offer["live"]:
                await conn.execute("UPDATE dispatch_jobs SET available_at=%s WHERE order_id=%s",
                                   (offer["expires_at"], order["id"]))
                return True
            await conn.execute("UPDATE offers SET status='EXPIRED' WHERE id=%s", (offer["id"],))
            await conn.execute("UPDATE actors SET load=load-1 WHERE id=%s", (offer["rider_id"],))
            await record_event(conn, order["id"], "offer_expired", {"offer_id": str(offer["id"])})
        restaurant = await one(conn, "SELECT lat,lng FROM actors WHERE id=%s", (order["restaurant_id"],))
        candidates = await nearby(restaurant["lat"], restaurant["lng"], settings.dispatch_radius_km)
        recent = await all_rows(conn, "SELECT rider_id FROM offers WHERE order_id=%s "
                                "AND created_at>clock_timestamp()-interval '120 seconds'", (order["id"],))
        tried = {str(r["rider_id"]) for r in recent}
        for rider_id in candidates:
            if rider_id in tried:
                continue
            rider = await one(conn, "SELECT * FROM actors WHERE id=%s AND role='rider' AND load<capacity "
                              "FOR UPDATE SKIP LOCKED", (rider_id,))
            if not rider or not await redis.exists(f"rider:{rider_id}:location"):
                continue
            await conn.execute("UPDATE actors SET load=load+1 WHERE id=%s", (rider_id,))
            offer = await one(conn, "INSERT INTO offers(id,order_id,rider_id,status,expires_at) "
                              "VALUES(%s,%s,%s,'PENDING',clock_timestamp()+%s*interval '1 second') RETURNING *",
                              (uuid4(), order["id"], rider_id, settings.offer_seconds))
            await conn.execute("UPDATE dispatch_jobs SET available_at=%s,attempts=attempts+1 WHERE order_id=%s",
                               (offer["expires_at"], order["id"]))
            await record_event(conn, order["id"], "offer_created", {"offer_id": str(offer["id"])})
            return True
        await conn.execute("UPDATE dispatch_jobs SET available_at=clock_timestamp()+interval '2 seconds',"
                           "attempts=attempts+1 WHERE order_id=%s", (order["id"],))
        return True


async def accept_offer(actor, rider_id, offer_id):
    require_role(actor, "rider")
    if actor["id"] != rider_id:
        raise APIError(403, "FORBIDDEN", "Cannot accept another rider's offer")
    async with pool.connection() as conn:
        ref = await one(conn, "SELECT order_id FROM offers WHERE id=%s AND rider_id=%s", (offer_id, rider_id))
        if not ref:
            raise APIError(404, "OFFER_NOT_FOUND", "Offer not found")
        order = await get_order(conn, ref["order_id"], lock=True)
        offer = await one(conn, "SELECT *,expires_at>clock_timestamp() AS live FROM offers WHERE id=%s "
                          "FOR UPDATE", (offer_id,))
        if offer["status"] == "ACCEPTED" and order["rider_id"] == rider_id:
            return public_order(order)
        if offer["status"] != "PENDING" or not offer["live"]:
            raise APIError(409, "OFFER_EXPIRED", "Offer has expired or is no longer available")
        if order["status"] != "READY" or order["rider_id"]:
            raise APIError(409, "ORDER_UNAVAILABLE", "Order cannot be assigned")
        if not await redis.exists(f"rider:{rider_id}:location"):
            raise APIError(409, "RIDER_OFFLINE", "Send a fresh location before accepting")
        # The slot was reserved by the worker; accepting does not increment it again.
        await conn.execute("UPDATE offers SET status='ACCEPTED' WHERE id=%s", (offer_id,))
        row = await one(conn, "UPDATE orders SET rider_id=%s,updated_at=clock_timestamp() WHERE id=%s RETURNING *",
                        (rider_id, order["id"]))
        await record_event(conn, order["id"], "assigned", {"rider_id": str(rider_id)})
    return public_order(row)


async def worker_loop():
    while True:
        try:
            await prune_offline()
            # Multiple worker loops/processes can consume this durable queue safely.
            for _ in range(100):
                if not await dispatch_once():
                    break
            await redis.set("worker:heartbeat", "ok", ex=30)
            await asyncio.sleep(0.25)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Dispatch tick failed; transaction rolled back and will be retried")
            await asyncio.sleep(1)


async def run():
    from app.db import migrate
    await pool.open()
    await migrate()
    try:
        await worker_loop()
    finally:
        await pool.close()
        await redis.aclose()


if __name__ == "__main__":
    import sys
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run())

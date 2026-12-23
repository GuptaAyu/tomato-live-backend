import hashlib
import json
from uuid import uuid4

from psycopg.types.json import Jsonb

from app.auth import authorize_order, require_role
from app.db import all_rows, one, pool
from app.errors import APIError
from app.locations import eta_seconds, location


async def get_order(conn, order_id, lock=False):
    order = await one(conn, "SELECT * FROM orders WHERE id=%s" + (" FOR UPDATE" if lock else ""),
                      (order_id,))
    if not order:
        raise APIError(404, "ORDER_NOT_FOUND", "Order not found")
    return order


async def record_event(conn, order_id, kind, data):
    await conn.execute("INSERT INTO order_events(order_id,kind,data) VALUES(%s,%s,%s)",
                       (order_id, kind, Jsonb(data)))


async def create_order(actor, body, key):
    require_role(actor, "customer")
    digest = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    async with pool.connection() as conn:
        restaurant = await one(conn, "SELECT id FROM actors WHERE id=%s AND role='restaurant'",
                               (body.restaurant_id,))
        if not restaurant:
            raise APIError(404, "RESTAURANT_NOT_FOUND", "Restaurant not found")
        row = await one(conn, """INSERT INTO orders
          (id,customer_id,restaurant_id,total,drop_lat,drop_lng,idempotency_key,request_hash)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(customer_id,idempotency_key) DO NOTHING RETURNING *""",
                        (uuid4(), actor["id"], body.restaurant_id, body.total, body.delivery_location.lat,
                         body.delivery_location.lng, key, digest))
        if row:
            await record_event(conn, row["id"], "status", {"status": "PLACED"})
        else:
            row = await one(conn, "SELECT * FROM orders WHERE customer_id=%s AND idempotency_key=%s",
                            (actor["id"], key))
            if row["request_hash"] != digest:
                raise APIError(409, "IDEMPOTENCY_CONFLICT", "Key was already used for a different request")
    return public_order(row)


def public_order(row):
    return {k: v for k, v in row.items() if k not in ("idempotency_key", "request_hash")}


async def snapshot(actor, order_id):
    async with pool.connection() as conn:
        order = await get_order(conn, order_id)
        authorize_order(actor, order)
        restaurant = await one(conn, "SELECT lat,lng FROM actors WHERE id=%s", (order["restaurant_id"],))
    ping = await location(order["rider_id"])
    return {**public_order(order), "rider_location": ping, "rider_online": ping is not None,
            "eta_seconds": eta_seconds(order, ping, restaurant)}


async def change_status(actor, order_id, target):
    async with pool.connection() as conn:
        order = await get_order(conn, order_id, lock=True)
        authorize_order(actor, order)
        allowed = {"ACCEPTED": ("restaurant", "admin"), "READY": ("restaurant", "admin"),
                   "PICKED_UP": ("rider", "admin"), "DELIVERED": ("rider", "admin"),
                   "CANCELLED": ("customer", "restaurant", "admin")}
        require_role(actor, *allowed[target])
        if order["status"] == target:
            return public_order(order)
        legal = {"PLACED": {"ACCEPTED", "CANCELLED"}, "ACCEPTED": {"READY", "CANCELLED"},
                 "READY": {"PICKED_UP", "CANCELLED"}, "PICKED_UP": {"DELIVERED"}}
        if target not in legal.get(order["status"], set()):
            raise APIError(409, "ILLEGAL_TRANSITION", f"Cannot move {order['status']} to {target}")
        if target == "CANCELLED" and actor["role"] == "customer" and order["status"] != "PLACED":
            raise APIError(409, "CANCELLATION_NOT_ALLOWED", "Customers may cancel only before acceptance")
        if target == "ACCEPTED" and not order["paid"]:
            raise APIError(409, "PAYMENT_REQUIRED", "Successful payment is required before acceptance")
        if target == "PICKED_UP" and not order["rider_id"]:
            raise APIError(409, "RIDER_REQUIRED", "A rider must accept an offer before pickup")
        if target in ("CANCELLED", "DELIVERED"):
            offers = await all_rows(conn, "SELECT * FROM offers WHERE order_id=%s AND status IN "
                                    "('PENDING','ACCEPTED') FOR UPDATE", (order_id,))
            for offer in offers:
                await conn.execute("UPDATE actors SET load=load-1 WHERE id=%s", (offer["rider_id"],))
            await conn.execute("UPDATE offers SET status=%s WHERE order_id=%s AND status IN "
                               "('PENDING','ACCEPTED')", ("COMPLETED" if target == "DELIVERED" else "CANCELLED",
                                                         order_id))
            # Worker always locks job before order. Do not lock/delete its job here;
            # worker observes the terminal order and removes the job on its next pass.
        row = await one(conn, "UPDATE orders SET status=%s,updated_at=clock_timestamp(),"
                        "ready_at=CASE WHEN %s='READY' THEN clock_timestamp() ELSE ready_at END "
                        "WHERE id=%s RETURNING *", (target, target, order_id))
        if target == "READY":
            await conn.execute("INSERT INTO dispatch_jobs(order_id) VALUES(%s) ON CONFLICT DO NOTHING",
                               (order_id,))
        await record_event(conn, order_id, "status", {"status": target})
    return public_order(row)


async def event_stream(request, actor, order_id, last_id):
    from fastapi.encoders import jsonable_encoder
    cursor = last_id
    previous_ping = None
    while not await request.is_disconnected():
        if actor.get("stream_expires", 0) <= __import__('time').time():
            return
        view = await snapshot(actor, order_id)
        async with pool.connection() as conn:
            events = await all_rows(conn, "SELECT * FROM order_events WHERE order_id=%s AND id>%s "
                                    "ORDER BY id LIMIT 100", (order_id, cursor))
        for event in events:
            cursor = event["id"]
            yield f"id: {cursor}\nevent: {event['kind']}\ndata: {json.dumps(jsonable_encoder(event))}\n\n"
        ping = view["rider_location"]
        marker = json.dumps(ping)
        if previous_ping != marker or events:
            previous_ping = marker
            yield f"event: tracking\ndata: {json.dumps(jsonable_encoder(view))}\n\n"
        if view["status"] in ("DELIVERED", "CANCELLED") and len(events) < 100:
            return
        yield ": heartbeat\n\n"
        await __import__('asyncio').sleep(1)

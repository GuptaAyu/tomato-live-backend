import hashlib
import hmac
import json
import time

from pydantic import ValidationError

from app.config import settings
from app.db import one, pool
from app.errors import APIError
from app.models import PaymentEvent
from app.orders import get_order, record_event


async def mock_payment(order):
    """Evaluation-only provider. Secret stays on the server; use the real verification path."""
    raw = json.dumps({"id": f"demo-payment-{order['id']}", "type": "payment.succeeded",
                      "data": {"order_id": str(order["id"]), "amount": order["total"]}},
                     separators=(",", ":")).encode()
    timestamp = str(int(time.time()))
    signature = hmac.new(settings.webhook_secret.encode(), timestamp.encode()+b"."+raw,
                         hashlib.sha256).hexdigest()
    return await payment_webhook(raw, f"t={timestamp},v1={signature}")


async def payment_webhook(raw, signature):
    try:
        parts = dict(part.split("=", 1) for part in signature.split(","))
        timestamp = int(parts["t"])
        expected = hmac.new(settings.webhook_secret.encode(),
                            parts["t"].encode() + b"." + raw, hashlib.sha256).hexdigest()
        if abs(time.time()-timestamp) > 300 or not hmac.compare_digest(expected, parts["v1"]):
            raise ValueError()
    except (ValueError, KeyError, AttributeError):
        raise APIError(401, "INVALID_SIGNATURE", "Webhook signature is invalid or expired")
    try:
        event = PaymentEvent.model_validate_json(raw)
    except ValidationError:
        raise APIError(422, "VALIDATION_ERROR", "Invalid payment event")
    digest = hashlib.sha256(raw).hexdigest()
    async with pool.connection() as conn:
        # Serialize events for this order, including repeated event IDs and alternate IDs.
        order = await get_order(conn, event.data.order_id, lock=True)
        previous = await one(conn, "SELECT * FROM payment_events WHERE id=%s", (event.id,))
        if previous:
            if previous["body_hash"] != digest:
                raise APIError(409, "EVENT_CONFLICT", "Event ID already used for different content")
            return {"received": True, "duplicate": True}
        if event.data.amount != order["total"]:
            raise APIError(409, "AMOUNT_MISMATCH", "Payment amount must equal the order total")
        if order["status"] == "CANCELLED":
            raise APIError(409, "ORDER_CANCELLED", "Cancelled orders cannot receive payment")
        inserted = await one(conn, "INSERT INTO payment_events(id,order_id,body_hash) VALUES(%s,%s,%s) "
                             "ON CONFLICT DO NOTHING RETURNING id", (event.id, order["id"], digest))
        if not inserted:
            raise APIError(409, "EVENT_CONFLICT", "Event ID already used for another order")
        if not order["paid"]:
            await conn.execute("UPDATE orders SET paid=TRUE,updated_at=clock_timestamp() WHERE id=%s", (order["id"],))
            await record_event(conn, order["id"], "payment", {"paid": True})
    return {"received": True, "duplicate": False}

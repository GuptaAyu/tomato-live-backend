import json
import logging
from datetime import datetime, timezone

import httpx

from app.config import settings
from app.orders import snapshot

log = logging.getLogger(__name__)


def classify_delay(order):
    late = datetime.now(timezone.utc) > order["promised_at"]
    if order["status"] in ("DELIVERED", "CANCELLED"):
        reason = "NONE"
    elif not order["paid"]:
        reason = "PAYMENT_PENDING"
    elif order["status"] == "PLACED":
        reason = "RESTAURANT_ACCEPTANCE_PENDING"
    elif order["status"] == "ACCEPTED":
        reason = "RESTAURANT_PREPARATION"
    elif order["status"] == "READY" and not order["rider_id"]:
        reason = "AWAITING_RIDER"
    elif not order["rider_online"]:
        reason = "RIDER_LOCATION_STALE"
    elif order["status"] == "READY":
        reason = "AWAITING_PICKUP"
    else:
        reason = "IN_TRANSIT"
    return {"is_late": late and order["status"] not in ("DELIVERED", "CANCELLED"),
            "reason": reason, "basis": "Observed order state; traffic and kitchen causes are unverified"}


async def ask_support(actor, body):
    # Authorize before any provider call. Model has no ability to select other orders.
    order = await snapshot(actor, body.order_id)
    engine = "deterministic-tools"
    tool_name = "explain_delay" if any(w in body.question.lower() for w in ("late", "delay", "why")) else "get_order"
    if settings.openai_api_key:
        try:
            async with httpx.AsyncClient(timeout=12) as client:
                response = await client.post("https://api.openai.com/v1/responses",
                    headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                    json={"model": settings.openai_model,
                          "instructions": "Select get_order for location/status or explain_delay for delays. "
                                          "You can only access the already authorized order.",
                          "input": body.question, "tool_choice": "required",
                          "parallel_tool_calls": False,
                          "tools": [{"type": "function", "name": name, "description": description,
                                     "strict": True, "parameters": {"type": "object", "properties": {},
                                                                      "required": [], "additionalProperties": False}}
                                    for name, description in [("get_order", "Get current order and ETA"),
                                                              ("explain_delay", "Classify observed order delay")]]})
                response.raise_for_status()
                calls = [item for item in response.json().get("output", []) if item.get("type") == "function_call"]
                if calls and calls[0]["name"] in ("get_order", "explain_delay"):
                    tool_name = calls[0]["name"]
                    engine = "openai-tools"
        except (httpx.HTTPError, ValueError, KeyError):
            log.warning("Support provider unavailable; using grounded local tool routing")
    # Execute the selected tool against fresh state, then render facts directly.
    order = await snapshot(actor, body.order_id)
    delay = classify_delay(order)
    facts = {"order_id": str(order["id"]), "status": order["status"], "paid": order["paid"],
             "eta_seconds": order["eta_seconds"], "rider_online": order["rider_online"], "delay": delay}
    answer = f"Your order is {order['status']}. "
    if order["eta_seconds"] is not None:
        answer += f"Estimated arrival in {max(0, round(order['eta_seconds']/60))} minutes. "
    elif order["status"] not in ("DELIVERED", "CANCELLED"):
        answer += "A reliable live ETA is currently unavailable. "
    if tool_name == "explain_delay":
        answer += f"Observed reason: {delay['reason'].replace('_', ' ').lower()}. "
        if order["status"] in ("DELIVERED", "CANCELLED"):
            answer += "This order is no longer active."
        else:
            answer += "The promised time has passed." if delay["is_late"] else "The promised time has not been exceeded."
    return {"answer": answer.strip(), "facts": facts, "engine": engine,
            "tool_calls": [{"name": tool_name, "arguments": {"order_id": str(body.order_id)},
                            "result": json.loads(json.dumps(facts))}]}

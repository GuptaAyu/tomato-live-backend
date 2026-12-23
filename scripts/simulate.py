"""Public API simulator: 200 orders, 100 moving riders by default. No direct database access."""
import argparse
import asyncio
import hashlib
import hmac
import json
import math
import os
import time
from uuid import uuid4

import httpx


async def run(args):
    started = time.monotonic()
    semaphore = asyncio.Semaphore(25)
    failures = []
    assignment = {}
    active = {}
    completed = set()
    latencies = []
    ready_at = {}
    near = {"lat": 28.6139, "lng": 77.2090}
    async with httpx.AsyncClient(base_url=args.base_url.rstrip("/"), timeout=30,
                                 limits=httpx.Limits(max_connections=50)) as client:
        async def call(method, path, actor=None, **kwargs):
            headers = kwargs.pop("headers", {})
            if actor:
                headers["Authorization"] = f"Bearer {actor['token']}"
            async with semaphore:
                response = await client.request(method, path, headers=headers, **kwargs)
            if response.is_error:
                raise RuntimeError(f"{method} {path}: {response.status_code} {response.text[:300]}")
            return response.json()

        a = await call("POST", "/api/eval/actors", json={"riders": args.riders, "restaurants": 5,
                       "customers": 10, "near": near, "rider_capacity": 2})
        async def create(i):
            restaurant, customer = a["restaurants"][i % 5], a["customers"][i % 10]
            o = await call("POST", "/api/orders", customer, headers={"Idempotency-Key": f"sim-{uuid4()}"},
                           json={"restaurant_id": restaurant["id"], "total": 15000,
                                 "delivery_location": {"lat": near["lat"]+.01, "lng": near["lng"]+.01}})
            raw = json.dumps({"id": str(uuid4()), "type": "payment.succeeded",
                              "data": {"order_id": o["id"], "amount": o["total"]}}, separators=(",", ":")).encode()
            timestamp = str(int(time.time()))
            sig = hmac.new(args.webhook_secret.encode(), timestamp.encode()+b"."+raw, hashlib.sha256).hexdigest()
            await call("POST", "/api/payments/webhook", content=raw,
                       headers={"X-Signature": f"t={timestamp},v1={sig}", "Content-Type": "application/json"})
            for state in ("ACCEPTED", "READY"):
                await call("POST", f"/api/orders/{o['id']}/status", restaurant, json={"status": state})
            ready_at[o["id"]] = time.monotonic()
            return o, customer

        async def rider_step(rider, tick):
            rid = rider["id"]
            if tick % 5 == 0:
                await call("POST", f"/api/riders/{rid}/location", rider,
                           json={"lat": near["lat"]+.005*math.sin(tick/10), "lng": near["lng"]+.005*math.cos(tick/10)})
            for oid, accepted in list(active.get(rid, {}).items()):
                if time.monotonic()-accepted >= 5:
                    await call("POST", f"/api/orders/{oid}/status", rider, json={"status": "DELIVERED"})
                    del active[rid][oid]
                    completed.add(oid)
            pending = (await call("GET", f"/api/riders/{rid}/offers", rider))["offers"]
            for offer in pending:
                oid = offer["order_id"]
                await call("POST", f"/api/riders/{rid}/offers/{offer['offer_id']}/accept", rider)
                if oid in assignment and assignment[oid] != rid:
                    failures.append(f"Double assignment: {oid}")
                assignment[oid] = rid
                active.setdefault(rid, {})[oid] = time.monotonic()
                latencies.append(time.monotonic()-ready_at.get(oid, started))
                if len(active[rid]) > rider["capacity"]:
                    failures.append(f"Capacity exceeded: {rid}")
                await call("POST", f"/api/orders/{oid}/status", rider, json={"status": "PICKED_UP"})

        creating = asyncio.gather(*(create(i) for i in range(args.orders)))
        tick = 0
        while time.monotonic()-started < args.timeout:
            results = await asyncio.gather(*(rider_step(r, tick) for r in a["riders"]), return_exceptions=True)
            failures.extend(str(r) for r in results if isinstance(r, Exception))
            if creating.done() and len(completed) == args.orders:
                break
            tick += 1
            await asyncio.sleep(1)
        orders = await creating
        # Verify final server state, not just client-side counters.
        views = await asyncio.gather(*(call("GET", f"/api/orders/{o['id']}", c) for o, c in orders))
        for view in views:
            if view["rider_id"] != assignment.get(view["id"]) or view["status"] != "DELIVERED":
                failures.append(f"Unexpected final state: {view['id']} {view['status']}")
    latencies.sort()
    report = {"orders": args.orders, "riders": args.riders, "assigned": len(assignment),
              "delivered": len(completed), "duration_seconds": round(time.monotonic()-started, 2),
              "assignment_p95_seconds": round(latencies[min(len(latencies)-1, int(len(latencies)*.95))], 2) if latencies else None,
              "failures": failures}
    print(json.dumps(report, indent=2))
    if failures or len(completed) != args.orders:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--orders", type=int, default=200)
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--webhook-secret", default=os.getenv("WEBHOOK_SECRET", "whsec_aiopen_r2_test"))
    asyncio.run(run(parser.parse_args()))

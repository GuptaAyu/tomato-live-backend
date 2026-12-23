"""Verify a real HTTP SSE stream receives live movement and a changed ETA."""
import argparse
import asyncio
import hashlib
import hmac
import json
import time
from uuid import uuid4

import httpx


async def main(base_url):
    async with httpx.AsyncClient(base_url=base_url, timeout=20) as client:
        async def call(method, path, actor=None, **kwargs):
            headers = kwargs.pop("headers", {})
            if actor:
                headers["Authorization"] = "Bearer " + actor["token"]
            r = await client.request(method, path, headers=headers, **kwargs)
            r.raise_for_status()
            return r.json()
        a = await call("POST", "/api/eval/actors", json={"riders": 1, "restaurants": 1, "customers": 1,
                       "near": {"lat": 19.076, "lng": 72.8777}, "rider_capacity": 1})
        customer, restaurant, rider = a["customers"][0], a["restaurants"][0], a["riders"][0]
        o = await call("POST", "/api/orders", customer, headers={"Idempotency-Key": str(uuid4())},
                       json={"restaurant_id": restaurant["id"], "total": 100,
                             "delivery_location": {"lat": 19.086, "lng": 72.8877}})
        raw = json.dumps({"id": str(uuid4()), "type": "payment.succeeded",
                          "data": {"order_id": o["id"], "amount": 100}}).encode()
        t = str(int(time.time()))
        sig = hmac.new(b"whsec_aiopen_r2_test", t.encode()+b"."+raw, hashlib.sha256).hexdigest()
        await call("POST", "/api/payments/webhook", content=raw,
                   headers={"X-Signature": f"t={t},v1={sig}", "Content-Type": "application/json"})
        for state in ("ACCEPTED", "READY"):
            await call("POST", f"/api/orders/{o['id']}/status", restaurant, json={"status": state})
        for _ in range(40):
            offers = (await call("GET", f"/api/riders/{rider['id']}/offers", rider))["offers"]
            if offers:
                break
            await asyncio.sleep(.25)
        assert offers, "No offer received"
        await call("POST", f"/api/riders/{rider['id']}/offers/{offers[0]['offer_id']}/accept", rider)
        await call("POST", f"/api/orders/{o['id']}/status", rider, json={"status": "PICKED_UP"})
        initial = None
        async with client.stream("GET", f"/api/orders/{o['id']}/track",
                                 headers={"Authorization": "Bearer "+customer["token"]}) as response:
            assert response.status_code == 200
            event = ""
            async with asyncio.timeout(10):
                async for line in response.aiter_lines():
                    if line.startswith("event: "):
                        event = line[7:]
                    if event == "tracking" and line.startswith("data: "):
                        view = json.loads(line[6:])
                        if initial is None:
                            initial = view["eta_seconds"]
                            await call("POST", f"/api/riders/{rider['id']}/location", rider,
                                       json={"lat": 19.086, "lng": 72.8877})
                        elif view["eta_seconds"] < initial:
                            print(json.dumps({"sse": "passed", "initial_eta": initial,
                                              "updated_eta": view["eta_seconds"]}))
                            break
                else:
                    raise AssertionError("SSE ended before location update")
        await call("POST", f"/api/orders/{o['id']}/status", rider, json={"status": "DELIVERED"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8000")
    asyncio.run(main(parser.parse_args().base_url))

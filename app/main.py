import asyncio
import contextlib
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from app.auth import authorize_order, current_actor, require_role, token_for
from app.config import settings
from app.db import all_rows, migrate, one, pool, redis
from app.dispatch import accept_offer, worker_loop
from app.errors import APIError
from app.locations import put_location
from app.models import ActorsRequest, CreateOrder, Point, StatusRequest, SupportRequest
from app.orders import change_status, create_order, event_stream, get_order, public_order, snapshot
from app.payments import mock_payment, payment_webhook
from app.support import ask_support, classify_delay

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("tomato")


@asynccontextmanager
async def lifespan(app):
    await pool.open()
    await pool.wait()
    await migrate()
    await redis.ping()
    tasks = [asyncio.create_task(worker_loop()) for _ in range(4)] if settings.worker_enabled else []
    yield
    for task in tasks:
        task.cancel()
    for task in tasks:
        with contextlib.suppress(asyncio.CancelledError):
            await task
    await redis.aclose()
    await pool.close()


app = FastAPI(title="Tomato Live", version="1.0.0", lifespan=lifespan,
              description="Order dispatch, live tracking and grounded support. Amounts are integer paise.",
              responses={401: {"description": "Invalid authentication"},
                         403: {"description": "Role or ownership violation"},
                         409: {"description": "State, capacity or idempotency conflict"},
                         422: {"description": "Invalid request"}})


def error_response(request, status, code, message, details=None):
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message,
                        "details": details, "request_id": getattr(request.state, "request_id", None)}})


@app.exception_handler(APIError)
async def domain_error(request, exc):
    return error_response(request, exc.status, exc.code, exc.message)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    return error_response(request, 422, "VALIDATION_ERROR", "Request validation failed",
                          [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in exc.errors()])


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    return error_response(request, exc.status_code, "HTTP_ERROR", str(exc.detail))


@app.middleware("http")
async def request_context(request, call_next):
    request.state.request_id = str(uuid4())
    try:
        if request.method == "POST":
            raw = await request.body()
            if len(raw) > 65536:
                return error_response(request, 413, "BODY_TOO_LARGE", "Maximum request body is 64 KiB")
            # Shared Redis counter is atomic across replicas. Do not trust forwarded headers here.
            ip = request.client.host if request.client else "unknown"
            bucket = f"rate:{ip}:{int(time.time()//60)}"
            count = await redis.eval("local n=redis.call('INCR',KEYS[1]); "
                                     "if n==1 then redis.call('EXPIRE',KEYS[1],61) end; return n", 1, bucket)
            if count > 10000:
                return error_response(request, 429, "RATE_LIMITED", "Too many requests; retry next minute")
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response
    except Exception:
        log.exception("Request failed request_id=%s", request.state.request_id)
        return error_response(request, 503, "SERVICE_UNAVAILABLE", "Service temporarily unavailable")


STATIC = Path(__file__).with_name("static")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
async def home():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/ui/config", tags=["Dashboard"])
async def ui_config():
    return {"demo_enabled": settings.eval_enabled}


@app.get("/api/orders", tags=["Orders"])
async def orders_list(actor=Depends(current_actor), limit: int = Query(default=100, ge=1, le=200)):
    # Column comes only from this fixed role mapping, never user input.
    columns = {"customer": "customer_id", "restaurant": "restaurant_id", "rider": "rider_id"}
    where = "" if actor["role"] == "admin" else f"WHERE {columns[actor['role']]}=%s"
    params = (limit,) if actor["role"] == "admin" else (actor["id"], limit)
    async with pool.connection() as conn:
        rows = await all_rows(conn, f"SELECT * FROM orders {where} ORDER BY created_at DESC LIMIT %s", params)
    return {"orders": [public_order(row) for row in rows]}


@app.post("/api/eval/orders/{order_id}/pay", tags=["Evaluation"])
async def eval_payment(order_id: UUID, actor=Depends(current_actor)):
    if not settings.eval_enabled:
        raise APIError(404, "NOT_FOUND", "Evaluation hooks are disabled")
    require_role(actor, "customer")
    async with pool.connection() as conn:
        order = await get_order(conn, order_id)
        authorize_order(actor, order)
    return await mock_payment(order)


@app.get("/health", tags=["Operations"])
async def health():
    async with pool.connection() as conn:
        await conn.execute("SELECT 1")
    await redis.ping()
    worker = await redis.exists("worker:heartbeat")
    return JSONResponse(status_code=200 if worker else 503,
                        content={"status": "ok" if worker else "degraded", "database": "ok",
                                 "redis": "ok", "dispatch_worker": "ok" if worker else "unavailable"})


@app.post("/api/eval/actors", tags=["Evaluation"], status_code=201)
async def eval_actors(body: ActorsRequest):
    if not settings.eval_enabled:
        raise APIError(404, "NOT_FOUND", "Evaluation hooks are disabled")
    result = {"riders": [], "restaurants": [], "customers": []}
    pings = []
    async with pool.connection() as conn:
        for plural, role in [("riders", "rider"), ("restaurants", "restaurant"), ("customers", "customer")]:
            for _ in range(getattr(body, plural)):
                actor = await one(conn, "INSERT INTO actors(id,role,capacity,lat,lng) VALUES(%s,%s,%s,%s,%s) "
                                  "RETURNING *", (uuid4(), role, body.rider_capacity, body.near.lat, body.near.lng))
                item = {"id": actor["id"], "token": token_for(actor)}
                if role == "rider":
                    item["capacity"] = actor["capacity"]
                    pings.append(actor["id"])
                result[plural].append(item)
    for rid in pings:
        await put_location(rid, body.near.model_dump())
    return result


@app.post("/api/orders", tags=["Orders"], status_code=201)
async def orders_create(body: CreateOrder, actor=Depends(current_actor),
                        idempotency_key: str = Header(min_length=1, max_length=200)):
    return await create_order(actor, body, idempotency_key)


@app.post("/api/orders/{order_id}/status", tags=["Orders"])
async def orders_status(order_id: UUID, body: StatusRequest, actor=Depends(current_actor)):
    return await change_status(actor, order_id, body.status)


@app.get("/api/orders/{order_id}", tags=["Orders"])
async def orders_get(order_id: UUID, actor=Depends(current_actor)):
    return await snapshot(actor, order_id)


@app.get("/api/orders/{order_id}/track", tags=["Tracking"], response_class=StreamingResponse,
         responses={200: {"content": {"text/event-stream": {}}, "description": "SSE status and tracking events"}})
async def orders_track(order_id: UUID, request: Request, actor=Depends(current_actor),
                       last_event_id: int = Header(default=0, ge=0)):
    require_role(actor, "customer", "admin")
    await snapshot(actor, order_id)
    return StreamingResponse(event_stream(request, actor, order_id, last_event_id), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/riders/{rider_id}/location", tags=["Riders"])
async def rider_location(rider_id: UUID, body: Point, actor=Depends(current_actor)):
    require_role(actor, "rider")
    if actor["id"] != rider_id:
        raise APIError(403, "FORBIDDEN", "Cannot update another rider's location")
    return {"online": True, "location": await put_location(rider_id, body.model_dump())}


@app.get("/api/riders/{rider_id}/offers", tags=["Riders"])
async def rider_offers(rider_id: UUID, actor=Depends(current_actor)):
    require_role(actor, "rider")
    if actor["id"] != rider_id:
        raise APIError(403, "FORBIDDEN", "Cannot read another rider's offers")
    async with pool.connection() as conn:
        offers = await all_rows(conn, "SELECT id AS offer_id,order_id,expires_at FROM offers WHERE rider_id=%s "
                                "AND status='PENDING' AND expires_at>clock_timestamp() ORDER BY created_at",
                                (rider_id,))
    return {"offers": offers}


@app.post("/api/riders/{rider_id}/offers/{offer_id}/accept", tags=["Riders"])
async def rider_accept(rider_id: UUID, offer_id: UUID, actor=Depends(current_actor)):
    return await accept_offer(actor, rider_id, offer_id)


@app.post("/api/payments/webhook", tags=["Payments"])
async def webhook(request: Request, x_signature: str = Header(default="")):
    return await payment_webhook(await request.body(), x_signature)


@app.post("/api/support/ask", tags=["Support"])
async def support(body: SupportRequest, actor=Depends(current_actor)):
    return await ask_support(actor, body)


@app.get("/api/ops/delays", tags=["Operations"])
async def ops_delays(actor=Depends(current_actor)):
    require_role(actor, "admin")
    async with pool.connection() as conn:
        rows = await all_rows(conn, "SELECT id FROM orders WHERE status NOT IN ('DELIVERED','CANCELLED') "
                               "ORDER BY created_at LIMIT 200")
    return {"orders": [{"order_id": str(row["id"]), **classify_delay(await snapshot(actor, row["id"]))}
                       for row in rows]}

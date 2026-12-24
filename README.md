# Tomato Live

Order dispatch and live tracking with an interactive delivery dashboard, built with FastAPI, PostgreSQL and Redis.

[Live API](https://tomato-live-backend-neg5.onrender.com) · [API docs](https://tomato-live-backend-neg5.onrender.com/docs) · [API source](https://github.com/GuptaAyu/tomato-live-backend) · [CI](https://github.com/GuptaAyu/tomato-live-backend/actions) · [Deploy on Render](https://render.com/deploy?repo=https://github.com/GuptaAyu/tomato-live-backend)

**Submission URLs:** Repository: `https://github.com/GuptaAyu/tomato-live-backend`; working solution: `https://tomato-live-backend-neg5.onrender.com`. Hosted on Render Free in Singapore. If asleep, allow about a minute for the first request to wake it and check `/health` before evaluating. The free PostgreSQL instance has a 30-day lifetime from 23 December 2026.

Public API, payment/dispatch lifecycle and SSE checks passed. The hosted 300-order / 100-rider test encountered gateway errors and did not pass the full two-minute target; the local benchmark passed. See [measured results and limitations](docs/VALIDATION.md).

## Start locally

The homepage is a responsive delivery workspace. Click **Start demo**, then **Create order**. Use the stage buttons for a manual walkthrough, or **Run delivery** to complete mock payment, restaurant acceptance, asynchronous dispatch, offer acceptance, pickup and simulated rider movement through the real API. The simulation takes approximately 40 seconds once a rider is available. **Stop simulation** leaves the order at its current stage; run it again to resume.

The order board supports filtering and search; rider cards show live offers and capacity in this session; activity streams through authenticated SSE; **Ask support** reads the selected order's real data. Rider heartbeats run every five seconds while the browser tab is visible. Disabling heartbeats lets riders become offline after 60 seconds. The map is a locally rendered schematic of actual coordinates, not a road map or traffic service. Demo names and addresses are illustrative. Metrics cover this session's latest 100 orders, not the whole city.

Demo actor tokens are held in `sessionStorage` (this browser tab only). **End session** clears them without deleting backend orders. Expired sessions need a fresh demo. The frontend has no build step or third-party runtime/CDN; FastAPI serves `app/static` from the same origin. It deliberately provides an evaluation workspace rather than production user registration.

Additional dashboard endpoints:

- `GET /api/orders?limit=100`: authenticated, role-scoped list (customer's own orders, restaurant's orders, or rider's assignments; admin can list all). Maximum limit 200.
- `GET /api/ui/config`: exposes only whether demo hooks are enabled.
- `POST /api/eval/orders/{id}/pay`: evaluation-only mock provider, authenticated to the owning customer. Signs the deterministic event on the server and runs the same webhook verification/idempotency path. No payment secret is shipped to the browser. Disabled with `EVAL_ENABLED=false`.

Requires Docker Desktop / Docker Compose. Commands work in PowerShell and Bash.

```sh
docker compose up --build -d
```

- API: http://localhost:8000
- Interactive OpenAPI: http://localhost:8000/docs
- OpenAPI JSON: http://localhost:8000/openapi.json
- Readiness: http://localhost:8000/health (checks PostgreSQL, Redis and worker heartbeat)

The compose file supplies local credentials. For custom settings, copy `.env.example` to `.env` and change values. Never commit `.env`. PostgreSQL and Redis data persist in Docker volumes. Stop with `docker compose down` (keeps data).

## Evaluation contract

Amounts are **integer minor units (paise)**; for example `12000` means INR 120. Actor IDs and order IDs are UUIDs. Every authenticated request uses `Authorization: Bearer <token>`.

1. Create test actors; enabled only when `EVAL_ENABLED=true`:

```http
POST /api/eval/actors
Content-Type: application/json

{"riders":2,"restaurants":1,"customers":1,"near":{"lat":28.6139,"lng":77.209},"rider_capacity":2}
```

Returns `{"riders":[{"id":"...","token":"...","capacity":2}],"restaurants":[{"id":"...","token":"..."}],"customers":[{"id":"...","token":"..."}]}`. Riders start online at `near`. JWTs last 24 hours. There is deliberately no public endpoint to mint admin tokens. To provision an admin on your own server, run `python -m scripts.create_admin` inside its container and keep the output private.

2. Create an order using a customer token:

```http
POST /api/orders
Authorization: Bearer <customer token>
Idempotency-Key: checkout-001
Content-Type: application/json

{"restaurant_id":"<restaurant UUID>","total":12000,"delivery_location":{"lat":28.62,"lng":77.22}}
```

Response includes `id`, `status: "PLACED"`, `total`, `paid`, ownership, timestamps and delivery coordinates. Same customer + same key + same normalized body returns the same order; changing the body returns `409 IDEMPOTENCY_CONFLICT`. Keys are scoped to customers and retained with the order. The mock provider's amount must match the stored total. In this challenge API the caller supplies the total; a commercial version should derive it from a restaurant menu and server-side pricing.

3. Pay through `POST /api/payments/webhook`. The deployment uses the required evaluation secret `whsec_aiopen_r2_test`. This is a public test fixture, not a production payment secret.

```python
import hashlib, hmac, json, time, httpx
raw = json.dumps({"id": "evt-001", "type": "payment.succeeded",
                  "data": {"order_id": "<order UUID>", "amount": 12000}},
                 separators=(",", ":")).encode()
t = str(int(time.time()))
sig = hmac.new(b"whsec_aiopen_r2_test", t.encode()+b"."+raw, hashlib.sha256).hexdigest()
r = httpx.post("http://localhost:8000/api/payments/webhook", content=raw,
               headers={"Content-Type": "application/json", "X-Signature": f"t={t},v1={sig}"})
print(r.status_code, r.json())
```

Signature verification uses the **raw body**, constant-time comparison and a ±300-second timestamp window. Invalid/stale signatures return `401`. An exact authenticated retry returns `200` with `duplicate:true` and makes no second change. Reusing an event ID with different content returns `409`. This distinguishes rejected stale replays from harmless provider retries. Payment marks `paid=true`; the owning restaurant must still accept the order.

4. The owning restaurant posts `{"status":"ACCEPTED"}`, then `{"status":"READY"}` to `/api/orders/<id>/status`. Acceptance before payment returns `409 PAYMENT_REQUIRED`. READY atomically inserts a persistent dispatch job; assignment never runs in the HTTP handler.

5. Riders send `POST /api/riders/<id>/location` with `{"lat":28.614,"lng":77.210}` every five seconds. `GET /api/riders/<id>/offers` returns `{"offers":[{"offer_id":"...","order_id":"...","expires_at":"..."}]}`. Accept with `POST /api/riders/<id>/offers/<offerId>/accept` (no body). Offers expire after 30 seconds.

6. The assigned rider posts `PICKED_UP`, then `DELIVERED` to the status endpoint. Delivery releases capacity. Customers fetch `GET /api/orders/<id>` and subscribe to tracking as below.

## State machine and permissions

```text
PLACED --paid + restaurant--> ACCEPTED --> READY --assigned rider--> PICKED_UP --> DELIVERED
   \                            \           \
    +----------------------------+-----------+--> CANCELLED
```

| Action | Allowed actor |
|---|---|
| Create an order | Customer |
| Accept / mark READY | Owning restaurant or admin |
| Pick up / deliver | Assigned rider or admin; assignment required |
| Cancel PLACED | Owning customer, owning restaurant or admin |
| Cancel ACCEPTED / READY | Owning restaurant or admin |
| Cancel PICKED_UP / DELIVERED | Never |
| Read an order / ask support | Owning customer/restaurant, assigned rider or admin |
| Subscribe to SSE | Owning customer or admin |
| Location / offers / accept | The rider identified by the route |
| Ops delay report | Admin |

Repeating the current status is idempotent after permission checks. All other illegal transitions return `409`. Cancellation after payment is represented as cancellation; this mock backend does not implement refunds.

Errors consistently have this shape, including validation failures:

```json
{"error":{"code":"ILLEGAL_TRANSITION","message":"Cannot move PLACED to READY","details":null,"request_id":"..."}}
```

## Architecture and concurrency walkthrough

```mermaid
flowchart LR
  C[Customer / restaurant / rider] --> API[FastAPI modules]
  API --> PG[(PostgreSQL orders, offers, events)]
  API --> GEO[(Redis GEO + 60 second location TTL)]
  API --> Q[(PostgreSQL durable dispatch_jobs queue)]
  Q --> W[Async dispatch workers]
  W --> GEO
  W --> PG
  PG --> SSE[SSE gateway]
  GEO --> SSE
  SSE --> Customer
  AI[Support tool router] --> API
```

One deployable starts four asynchronous queue consumers during application lifespan. The HTTP READY transaction only inserts a job. You can deploy separate workers with `python -m app.dispatch` and set `WORKER_ENABLED=false` on the API. A PostgreSQL queue avoids a distributed transaction between order creation and a separate broker.

**Preventing double assignment:** workers claim due jobs with `FOR UPDATE SKIP LOCKED`, lock the order, then lock a candidate rider. A unique partial index permits only one PENDING/ACCEPTED offer per order. The rider row stores a checked `load` counter. Creating an offer increments it inside the same transaction, reserving capacity *before* acceptance. Database `CHECK (0 <= load AND load <= capacity)` provides a further guard. Accepting converts a reservation to an assignment without incrementing load. Delivery/cancellation/expiry releases it exactly once under the order lock. No process-local mutex is relied upon.

**Accepting after timeout:** acceptance locks the order and offer and compares `expires_at` with PostgreSQL `clock_timestamp()`. An expired offer returns `409` even if the worker has not processed its expiry yet. The worker releases the old slot, excludes recently attempted riders for 120 seconds, and offers to the next nearby free rider. Customers cannot see a second active assignment. The queue job stays durable until assignment or a terminal order; process failure rolls back an incomplete transaction. A committed pending offer is recovered when its deadline becomes due. Queue locks are never acquired by the acceptance or cancellation path, avoiding an inverted lock order.

**Location scaling:** pings perform a Redis transaction with GEOADD, a latest-location key with a 60-second TTL, heartbeat ZADD and publication. There is no SQL location-history write. GEOSEARCH returns distance-sorted candidates inside a configurable radius (default 5 km). TTL existence is checked even if the periodic GEO cleanup has not run. Offline riders cannot accept new work. At 100 riders this is about 20 pings/second; 10,000 active riders imply about 2,000 pings/second. Auth still performs a small indexed SQL actor lookup per request; caching actor authorization is a future optimization. Redis interruption stops new assignment rather than bypassing availability checks.

**Capacity two:** one rider may hold two reservations/active orders. This is capacity batching, not optimized multi-stop route planning. Surge scoring and route optimization are not implemented; strict nearest-available selection is used.

## Tracking and ETA

```sh
curl -N -H "Authorization: Bearer <customer token>" http://localhost:8000/api/orders/<id>/track
```

Events: `status`, `payment`, `offer_created`, `offer_expired`, `assigned`, and `tracking`. Durable events have numeric SSE IDs; resume with `Last-Event-ID: <id>`. Tracking events contain the current order, `rider_location`, `rider_online`, and `eta_seconds`. Location frames are current snapshots and intentionally have no durable event ID; intermediate location history is not retained. The gateway samples SQL event rows and Redis latest location every second, emits updates on change, and sends a heartbeat. Thus normal update latency is up to about one second. Streams close on terminal status, disconnect, or JWT expiry.

For browser clients use `fetch` streaming with the Authorization header (native EventSource cannot set it). Tokens are not accepted in query strings. SSE responses disable proxy buffering and caching.

ETA uses great-circle distance × 1.3 road factor at an assumed 20 km/h, with handling time. Before pickup it includes rider → restaurant → customer. After pickup it uses rider → customer. It is a heuristic, not traffic/road-routing data. ETA is `null` before assignment or while rider location is stale, and `0` on delivery. No stale coordinate is presented as live. Large SSE fan-out would benefit from multiplexed Redis pub/sub and shared snapshots; the current 1-second per-subscriber polling trades some database reads for durable recovery and simple operation.

## Grounded support and operations

```http
POST /api/support/ask
Authorization: Bearer <customer token>
Content-Type: application/json

{"order_id":"<order UUID>","question":"Why is my order late?"}
```

Response includes `answer`, `facts`, `engine` and an auditable `tool_calls` trace. Tools `get_order` and `explain_delay` read authorized live data. With `OPENAI_API_KEY`, the OpenAI Responses API chooses a tool using strict function schemas; it cannot choose a different order. Status/ETA text is rendered from the tool result rather than trusting generated claims. `OPENAI_MODEL` defaults to `gpt-4.1-mini` and is configurable. Without a key or when the provider fails, the same tools run through an explicitly identified deterministic router (`engine: deterministic-tools`). **Set an API key to demonstrate actual model-based tool selection for M7.** The fallback is not presented as an LLM.

Delay codes: `PAYMENT_PENDING`, `RESTAURANT_ACCEPTANCE_PENDING`, `RESTAURANT_PREPARATION`, `AWAITING_RIDER`, `RIDER_LOCATION_STALE`, `AWAITING_PICKUP`, `IN_TRANSIT`, `NONE`. The 30-minute promised window determines `is_late`; codes describe observed blockers, not invented traffic/weather causes. Admins can view up to 200 active orders with `GET /api/ops/delays`.

## Tests and simulation

Integration tests use real PostgreSQL and Redis, not in-memory substitutes:

```sh
docker compose up -d postgres redis
docker compose exec -T postgres createdb -U tomato tomato_test
docker compose run --build --rm test
```

Run `createdb` only once; an existing-database error on subsequent runs is harmless. Tests refuse to run against a database whose name does not end in `_test` or a Redis URL not ending in `/15`. They truncate only the dedicated test database and flush only Redis DB 15. GitHub Actions runs lint and these tests on pushes and pull requests.

```sh
docker compose exec -T api python -m scripts.simulate
docker compose exec -T api python -m scripts.simulate --orders 300 --riders 100
```

The default is **200 orders and 100 moving riders**. It creates actors, posts signed payments, marks orders ready, polls and accepts offers, moves riders, picks up/delivers orders, checks capacity and assignment uniqueness, and reads final server state. Exit code 1 means failure. Use `--base-url https://<your-render-host>` to test a deployment. Run in an isolated evaluation environment because it creates persistent orders.

Verify live movement and changing ETA over an actual HTTP SSE connection:

```sh
docker compose exec -T api python -m scripts.smoke_tracking
```

Local verification (Docker Desktop, 23 December 2026): **11 integration tests passed**; 300 orders / 100 riders delivered in **27.67 seconds**, zero simulator failures; default 200 / 100 workload delivered in **19.35 seconds**, zero failures. Assignment p95 was 13.12 seconds for the overloaded 300-order run and 5.51 seconds for the 200-order run, including capacity wait and client polling. SSE movement changed ETA from 418 to 60 seconds. These are local observations, not a hosted throughput guarantee. Full details: [validation report](docs/VALIDATION.md).

## Deploy to Render

`render.yaml` provisions the Docker API, managed PostgreSQL and managed Redis-compatible Key Value on **free plans** for evaluation. Render sleeps free web services after 15 minutes without inbound traffic; the next request can take about a minute to wake them. The embedded dispatch worker pauses while the service sleeps. Free PostgreSQL expires after 30 days, and free Key Value does not persist data across restarts. Open `/health` and wait for a healthy response before running an evaluation. See [Render's free-plan limits](https://render.com/docs/free).

1. Open the **Deploy on Render** link above and connect this public GitHub repo.
2. Review `tomato-live-backend`, `tomato-live-db`, and `tomato-live-redis` in the same region.
3. Optionally add `OPENAI_API_KEY` in the web service's Environment settings for model-backed support. Without it, support uses the documented grounded fallback. OpenAI usage is separate from free Render hosting.
4. Confirm all three resources show the Free plan and deploy. The blueprint generates a JWT secret and sets `EVAL_ENABLED=true`, `WORKER_ENABLED=true`, and `WEBHOOK_SECRET=whsec_aiopen_r2_test`.
5. Wait for `/health` to return `200` and verify `/docs`; run the simulator against the actual assigned HTTPS URL.
6. Submit the **public GitHub URL** and the **verified Render HTTPS base URL** (the docs are at `<base URL>/docs`). Do not submit localhost or the Render dashboard URL.

For a manual Web Service use the repository Dockerfile, with `DATABASE_URL`, `REDIS_URL`, `JWT_SECRET` (at least 32 random characters), and `WEBHOOK_SECRET` required. Render supplies `PORT`. Keep the database/Redis internal; migrations run at startup under a PostgreSQL advisory lock. The current schema is a single bootstrap migration; future schema changes should add versioned migrations.

## Operational scope

- Global Redis-backed limit: 10,000 POST requests per direct client IP per minute. Forwarded IP headers are not trusted; behind a proxy this can group clients. Use provider edge limits for a production deployment.
- The evaluation actor factory is intentionally unauthenticated when enabled. Disable it outside evaluation. It is not a production onboarding system.
- The mock webhook secret in the brief is public. Use separate real secrets and a real provider for production.
- No GPS history, refunds, real traffic feed, push notifications, or optimized route batching are claimed.
- The worker retries failed transactions without dropping queue jobs. No-rider jobs retry after two seconds. Worker heartbeat is exposed in readiness.
- Source modules: `orders`, `dispatch`, `locations`, `payments`, `auth`, `support`; database constraints live in `app/schema.sql`.

Reference documentation: [FastAPI containers](https://fastapi.tiangolo.com/deployment/docker/), [Redis GEOSEARCH](https://redis.io/docs/latest/commands/geosearch/), [Render Blueprints](https://render.com/docs/blueprint-spec), [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling).

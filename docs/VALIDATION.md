# Verification report

## Dashboard update — 24 December 2026

- Ruff and JavaScript syntax checks passed; **14 integration tests passed in 8.29 seconds** against local PostgreSQL and Redis.
- Added tests for role-scoped order lists, mock payment ownership/idempotency/disabled evaluation hooks, and local static asset delivery without secrets.
- Microsoft Edge desktop walkthrough: created a demo session and order, completed mock payment, ran asynchronous dispatch, accepted the offer, picked up, streamed changing rider coordinates/ETA, and reached DELIVERED. Rider capacity returned to 0/2. Grounded support reported the real DELIVERED status.
- Responsive inspection at a 400-pixel viewport: navigation, metric cards, rider cards, order board and search worked. Tables scroll within their panel on narrow screens.
- Frontend is an evaluation dashboard with simulated rider movement, a schematic map, and real API/SSE data. It does not change the hosted load-test limitations documented below.

## Initial backend verification

Date: 23 December 2026. Environment: Docker Desktop, Python 3.12 Linux container, PostgreSQL 16, Redis 7. Real SQL transactions and Redis operations; no mocked database or in-memory queue.

| Check | Observed result |
|---|---|
| Ruff | Passed |
| Integration suite | 11 passed in 3.71 seconds |
| 300 orders / 100 riders | All 300 assigned and delivered; 27.67 seconds; no reported failures |
| Assignment p95 for 300-order run | 13.12 seconds (includes capacity wait and rider polling) |
| Default 200 orders / 100 riders | All 200 assigned and delivered; 19.35 seconds; no reported failures |
| Assignment p95 for 200-order run | 5.51 seconds |
| Real HTTP SSE | Movement event received; ETA changed from 418 seconds to 60 seconds |
| Repository visibility | Public, confirmed via GitHub API |
| GitHub Actions | [Passed for commit 886d4c5](https://github.com/GuptaAyu/tomato-live-backend/actions/runs/51317727792) |
| Repository created_at | 2026-12-23T09:28:21Z; compare with organizer unlock time, which was not supplied |
| Actual OpenAI provider call | Not exercised without a user-provided API key; grounded fallback exercised |
| Render public deployment | [Live API](https://tomato-live-backend-neg5.onrender.com) on Free plans in Singapore; deployed commit cdaf096 |
| Public HTTPS readiness and docs | `/health` returned 200 with database, Redis and worker all `ok`; `/docs` returned 200 |
| Public HTTP SSE and order lifecycle | Passed: actor creation, signed payment, restaurant transitions, asynchronous offer, rider acceptance, pickup, live movement and delivery; ETA changed from 418 to 60 seconds |
| Public Render Free workload: 300 orders / 100 riders | Did not pass: 300 assigned, 294 delivered in 128.45 seconds; assignment p95 70.09 seconds; HTTP 502 responses and expired offers occurred |

Tests cover concurrent idempotent creation (20 requests), authentication and ownership, payment-gated transitions, webhook verification/stale timestamps/idempotent retries, 12 competing dispatch consumers, concurrent acceptance retries, rider capacity reservations, nearest/online selection, expired-offer reassignment and rejection, cancellation and delivery capacity release, ETA, grounded support, durable SSE cursors, admin access, OpenAPI docs, durable queue recovery, and cancellation racing acceptance.

The 300-order workload exceeds immediate capacity (100 × 2). The simulator delivers accepted orders after at least five seconds to free slots, then serves the remaining backlog. The report reflects that queueing, HTTP processing and rider polling. It does not claim every order was immediately assignable.

The simulator uses HTTP only and reads final server order state; database race tests separately inspect reservation counts and uniqueness. Both suites are reproducible with the commands in the README. Performance on Render depends on instance size, network latency and other load and should be measured after deployment.

The hosted workload is separate from the passing local benchmarks. Public readiness, docs, a complete order lifecycle and live SSE passed, but the free deployment has not met the full two-minute evaluation target. The Render application-log search showed no matching `ERROR` entries during the test window, and subsequent health checks remained healthy; this does not establish the root cause of the observed gateway errors. The simulator also does not recover a failed pickup call before its next delivery attempt, so six orders remained READY after transient pickup failures. Treat the free deployment as a working demonstration, not a verified full-load deployment.

Native Windows pytest encountered an asynchronous database connection timeout in this environment. The complete integration suite was therefore verified in the same Linux container environment used for deployment; Docker Compose is the supported local test command.

# Verification report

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
| Render public deployment | Blueprint form prepared in signed-in account; Render requires billing details before paid resource creation. Not deployed yet. |

Tests cover concurrent idempotent creation (20 requests), authentication and ownership, payment-gated transitions, webhook verification/stale timestamps/idempotent retries, 12 competing dispatch consumers, concurrent acceptance retries, rider capacity reservations, nearest/online selection, expired-offer reassignment and rejection, cancellation and delivery capacity release, ETA, grounded support, durable SSE cursors, admin access, OpenAPI docs, durable queue recovery, and cancellation racing acceptance.

The 300-order workload exceeds immediate capacity (100 × 2). The simulator delivers accepted orders after at least five seconds to free slots, then serves the remaining backlog. The report reflects that queueing, HTTP processing and rider polling. It does not claim every order was immediately assignable.

The simulator uses HTTP only and reads final server order state; database race tests separately inspect reservation counts and uniqueness. Both suites are reproducible with the commands in the README. Performance on Render depends on instance size, network latency and other load and should be measured after deployment.

Native Windows pytest encountered an asynchronous database connection timeout in this environment. The complete integration suite was therefore verified in the same Linux container environment used for deployment; Docker Compose is the supported local test command.

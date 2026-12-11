# Progress

Living status document. A future contributor or agent should be able to resume
from here. Nothing below is listed as done unless it was run and verified.

## Environment notes (development machine used so far)

* Windows, PowerShell. No Docker and no system Python.
* Python 3.12 is managed by `uv`. The venv is at `agent-flight-recorder/.venv`
  and has no `pip.exe`. `sdk` and `backend` are installed editable.
* Local PostgreSQL 16 without Docker: `scripts/dev_postgres.py` uses the
  `pgserver` wheel, keeps its data in `.data/pg`, and prints a SQLAlchemy URL.
  The port can change between starts.
* On Windows, never pipe the output of `pg_ctl start`. Postgres inherits the
  pipe and the call hangs.
* Tests start their own throwaway PostgreSQL in the OS temp dir. If you set
  `AFR_TEST_DATABASE_URL`, its database name must contain `test`, because the
  suite drops the `public` schema. `conftest.py` enforces this.
* npm on PowerShell: use `npm.cmd` / `npx.cmd`. The `.ps1` shims are blocked by
  execution policy.

## Phase status

| Phase | State | Verified by |
|-------|-------|-------------|
| 0 Design docs | done | architecture.md, event-schema.md, security-model.md, implementation-plan.md, ADR 0001-0004 |
| 1 Foundation | done | `/health`, `/ready` tests; stack started locally (pgserver + uvicorn serving the built frontend) |
| 2 Event schema + ingestion | done | test_schema_redaction.py, test_api.py (idempotency, out-of-order, limits, unknown types) |
| 3 Python SDK | done | sdk/tests (31), backend test_sdk_e2e.py (real HTTP + PG, backend restart mid-run) |
| 4 Reconstruction | done | test_reconstruction.py; Playwright "interrupted run" |
| 5 Dashboard (11 pages, SSE) | done | Vitest (19), Playwright (6), screenshots in docs/screenshots |
| 6 Failure detection (10 rules) | done | test_detection.py; analyze and suppression API tests; Playwright alerts |
| 7 Cost accounting | done | test_costs.py; pricing recompute test; Playwright costs page |
| 8 Approval observability | done (informational only) | test_approval_states; overview E2E |
| 9 Deterministic search | done; RAG **not implemented** | test_search_filters_and_pagination |
| 10 Read-only replay | done | timeline ordering test; Playwright replay steps |
| 11 Checkpoint observability | done (discovery and display; no restore) | API listing; Run detail and Agent pages |
| 12 Integrations | SDK + JSONL; Hermes/VPS/Cursor **bridges** (not in-process framework adapters) | connectors/; see integrations.md, crown-counsel.md |
| HQ Registry + chat + Floor | done (local) | backend/tests/test_crown_counsel.py (5); Floor/Inbox/Registry UI |
| 13 Security | done | auth/scope/rate-limit/redaction/size tests; DB-error 503 test |
| 14 Performance | done (measured) | `scripts/load_test.py`; docs/performance.md |
| 15 Demo agents (5 synthetic) + real example | done | `scripts/run_demo.py`; `examples/simple_agent.py` run with backend up and down |
| 16 Testing | done for the scope above | see Test results |
| 17 Documentation | done | README + docs/*.md |

## Verified functionality

* Ingestion: single and batch, idempotent by `event_id`, out-of-order, and
  missing parents (recorded as anomalies, never invented). Size and batch
  limits, plus clear error codes.
* SDK:
  * context managers, async, decorators, explicit emit, and nested spans;
  * retries, sampling, background batching, and a bounded queue (`drop_new` /
    `drop_oldest` / `block`);
  * redaction on by default;
  * graceful flush, including on shutdown.
  * Backend down: the agent keeps running and the events are counted as
    dropped. Verified with `examples/simple_agent.py`: 36 events dropped, and
    the agent completed.
* Reconstruction: completed / failed / interrupted / running / unknown. A stale
  heartbeat is shown as "unknown", never as "crashed". Gaps and duplicates are
  surfaced.
* Ten deterministic detection rules. Each detection carries evidence event ids,
  severity, an explanation, and a suggested investigation. Thresholds are
  configurable and suppression is supported.
* Pricing registry with effective dates. Usage source is provider_reported,
  estimated, or unknown. Everything is labelled as an estimate.
* Dashboard:
  * live updates over SSE, sent with fetch streaming so the key is never in
    the URL;
  * paginated queries;
  * recorded HTML is shown as inert text (E2E-tested).
* DB outage: `/ready` returns 503, then 200 after recovery. Requests fail with
  503 `database_unavailable` and `Retry-After`. The SDK retried, dropped 0
  events, and persisted 64/64.

## Test results (latest run)

| Suite | Command (from the folder shown) | Result |
|-------|------------------|--------|
| Backend (unit + PostgreSQL integration + SDK e2e + Crown Counsel) | `backend/`: `..\.venv\Scripts\python.exe -m pytest -p no:warnings` | **83 passed** (macOS, 2026-04-11; includes test_crown_counsel.py) |
| SDK | `sdk/`: `..\.venv\Scripts\python.exe -m pytest -q` | **31 passed** |
| Frontend unit | `frontend/`: `npx.cmd vitest run` | **19 passed** |
| Frontend build | `frontend/`: `npm.cmd run build` | OK |
| E2E (live server + demo data) | `frontend/`: `npx.cmd playwright test` with `AFR_E2E_API_KEY`, `AFR_E2E_WRITE_KEY` | **6 passed** |

The E2E helper `openRun` now filters `/runs` by the demo agent id. Before that,
load-test data in the same database pushed the demo runs off page one and two
tests failed. This was a test-data dependency, not an application bug.

## Measured performance (scale 1.0; details in docs/performance.md)

Single uvicorn worker and local PostgreSQL on a Windows dev laptop:

* Burst ingest: ~1,518 events/s; p50 batch latency ~1,035 ms.
* Duplicate ingest: ~1,558 events/s; all 20k duplicates detected.
* Out-of-order: 0 gaps, 0 anomalies.
* Large trace (10k events, 4,999 spans): tree 1,131 ms, timeline 935 ms,
  events page 22 ms.
* SDK agents: 4,820 events in 3.5 s, 0 dropped.
* DB interruption: observed outage 45 s (planned 4 s; `/ready` probes were slow
  while the DB was down). 0 events dropped.

## Technical decisions made during the build

* `sequence_number` is counted per (producer, run). See ADR-0001.
* Redaction fails closed. Any key containing a `token`/`tokens` segment is
  secret, except numeric values under token-*count* keys. A string under such
  a key is still redacted.
* Run status is derived at read time. `AGENT_STARTED` from a new producer
  marks that agent's open runs from other producers as interrupted and records
  the evidence event id.
* Ingest uses a Core `executemany` INSERT … ON CONFLICT DO NOTHING RETURNING.
  This replaced a multi-row VALUES statement; the 200-event ingest time dropped
  from ~518 ms to 80–160 ms.
* `DBAPIError` connection failures map to 503 `database_unavailable` with
  `Retry-After: 2`. Driver details are not leaked. The SDK treats 503 as
  retryable.
* Costs are 6-decimal strings with `is_estimate: true`. Only demo-model prices
  are shipped.
* SSE messages contain ids only. The client re-fetches through authenticated
  APIs.

## Known limitations

* **Docker / docker-compose are untested** (Docker is not available on the
  build machine). The GitHub Actions workflow **has run and passes** (backend
  pytest against a Postgres service; frontend build + Vitest on Node 24).
* **`.env.example` was not created.** Writing it is blocked by the
  organization's content-exclusion policy. All settings are documented in
  docs/api.md (configuration reference) instead.
* No framework adapters exist: LangGraph, AutoGen, CrewAI, MCP, and Hermes are
  all missing. Hermes is not installed here and was not inspected.
* RAG / natural-language investigation is not implemented.
* Single-instance design:
  * detection runs in-process on an interval;
  * rate limiting is in memory and per process;
  * SSE fan-out is per process.
* Cross-producer ordering is heuristic and flagged as such.
* Event loss is possible when the SDK buffer fills or the backend stays down
  longer than the retry budget. It is counted, and documented in sdk.md.
* The dev database contains load-test and demo data. Demo runs are flagged
  (`runs.is_demo`, `metadata.demo`).

## Exact next steps

1. Run `docker compose up` on a machine with Docker and fix any issues.
2. Implement a first framework adapter, preferably LangGraph callbacks. Use
   documented hooks, add tests against the real package, and update
   integrations.md.
3. Hermes: inspect the installed version and its documented hooks or log
   formats. Map them via the JSONL adapter if there are no hooks.
4. Optional RAG over retrieved events that cites event ids. Keep it local or
   explicitly opt-in.
5. Multi-worker readiness: move detection to a separate worker, and move rate
   limits and SSE fan-out to a shared store (Postgres LISTEN/NOTIFY or Redis).

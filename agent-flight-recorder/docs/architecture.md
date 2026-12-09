# Architecture

## Overview

```
 ┌───────────────────────┐        HTTPS/HTTP (localhost by default)
 │  Instrumented agent   │   POST /api/events/batch  (write-scoped API key)
 │  ┌─────────────────┐  │ ───────────────────────────────────────────────┐
 │  │ flight_recorder │  │                                                │
 │  │ SDK (bounded    │  │                                                ▼
 │  │ queue, batcher, │  │   ┌───────────────────────── backend (FastAPI) ─────────────────────────┐
 │  │ redaction)      │  │   │ auth + rate limit + size limit ─► validation (Pydantic, registry)   │
 │  └─────────────────┘  │   │      │                                                               │
 └───────────────────────┘   │      ▼                                                               │
 ┌───────────────────────┐   │ ingestion: INSERT … ON CONFLICT DO NOTHING (idempotent)             │
 │ JSONL log file        │──►│   + incremental run summary upsert + SSE notification              │
 │ (log adapter / CLI)   │   │      │                                                               │
 └───────────────────────┘   │      ▼                    background (asyncio, off request path)     │
                             │ PostgreSQL ◄──────────── detection rules · retention · pricing      │
                             │   events, runs, detections, suppressions, pricing, api_keys, audit  │
                             │      │                                                               │
                             │      ▼                                                               │
                             │ read API: reconstruction · search · costs · approvals · replay      │
                             │ SSE: GET /api/stream (notifications only, no payloads)              │
                             └──────────────────────────────┬──────────────────────────────────────┘
                                                            │ read-scoped API key
                                                            ▼
                                              React dashboard (Vite build, served by
                                              the backend or by the Vite dev server)
```

## Components

| # | Component | Location | Responsibility |
|---|---|---|---|
| 1 | Instrumentation SDK | `sdk/flight_recorder` | Context managers/decorators that emit events; contextvar-based span propagation; redaction; bounded queue + background batch sender; never raises into the agent. Zero runtime dependencies. |
| 2 | Ingestion API | `backend/app/api/events.py` | `POST /api/events`, `POST /api/events/batch`; write scope. |
| 3 | Validation | `backend/app/schemas/events.py`, `backend/app/event_types.py` | Versioned schema, central event-type registry, size/depth limits. |
| 4 | Persistence | `backend/app/ingestion.py`, `models.py`, Alembic | Append-only `events` table; idempotent insert by `event_id`; incremental `runs` projection. |
| 5 | Reconstruction | `backend/app/reconstruction.py` | Pure function: events → ordered list + span tree with explicit gaps, missing parents, open spans. |
| 6 | Failure detection | `backend/app/detection.py` | Deterministic rules over a run's events; evidence = event IDs; suppressions; periodic background job. |
| 7 | Cost accounting | `backend/app/costs.py` | Pricing registry with effective dates; per-event computed estimate; aggregates. |
| 8 | Approval tracking | `backend/app/approvals.py` | Derive approval state per `approval_id`. Read-only. |
| 9 | Search | `backend/app/api/read.py` | Filtered, cursor-paginated event search. |
| 10 | Dashboard | `frontend/` | React + TS + Tailwind; React Query; SSE-triggered refetch; replay player. |

## Key design choices

* **Events are the source of truth.** The `runs` table is a projection maintained
  incrementally from *newly inserted* rows only, so duplicates never double count.
* **Ingestion is cheap.** It validates, inserts, upserts the run projection and
  publishes an in-process notification. Rule evaluation is periodic and off the
  request path.
* **Derived status is computed at read time** from the projection and configured
  timeouts (`running` / `completed` / `failed` / `interrupted` / `unknown`), so
  changing a timeout does not require rewriting data.
* **Reconstruction never invents events.** Missing parents become explicit
  placeholder nodes (`missing: true`); spans without an end event are `running`,
  `interrupted` or `unknown` depending on evidence.
* **Sync SQLAlchemy + threadpool** for request handlers (simple, robust pooling);
  asyncio only for SSE and background loops.
* **Single process** is the supported deployment for v1. SSE fan-out is
  in-process; running several backend workers would require a shared broker
  (Postgres `LISTEN/NOTIFY` or Redis) — documented limitation.

## Run status derivation

| Status | Rule |
|---|---|
| `completed` | A `RUN_COMPLETED` event exists (latest terminal wins). |
| `failed` | A `RUN_FAILED` event exists without `metadata.interrupted = true`. |
| `interrupted` | `RUN_FAILED` with `metadata.interrupted = true` (SDK reports `KeyboardInterrupt`/`SystemExit`/cancellation), **or** the same agent emitted `AGENT_STARTED` from a different producer after this run's last activity (restart evidence). |
| `running` | No terminal event and last activity (any event incl. heartbeat) within `AFR_RUN_STALE_AFTER_S`. |
| `unknown` | No terminal event and no activity for longer than `AFR_RUN_STALE_AFTER_S`. Shown as "no recent activity" — **not** as crashed. |

## Data flow for one batch

1. Auth: API key hash lookup (scope `write`), token-bucket rate limit.
2. Body size check (`AFR_MAX_REQUEST_BYTES`) before parsing; batch length check.
3. Per-event validation; invalid events are reported individually
   (`results[i].status = "rejected"`), valid events still ingested.
4. Server-side redaction of `metadata` and `error_message`.
5. `INSERT … ON CONFLICT (event_id) DO NOTHING RETURNING`; existing ids with a
   different payload hash are reported as `conflict`, identical ones as
   `duplicate`.
6. Run projection upsert with increments from inserted rows.
7. Restart evidence: `AGENT_STARTED` marks older open runs of that agent from
   other producers as interrupted (with the evidence event id).
8. SSE notification `{run_ids, count}`.

## Deployment

* Local development: `scripts/dev_postgres.py` (embedded PostgreSQL 16 via the
  `pgserver` wheel; no Docker required) + `uvicorn` + Vite.
* Docker Compose: `docker-compose.yml` (postgres + backend serving the built
  frontend), bound to `127.0.0.1`.
* Resource needs: see `docs/performance.md`.

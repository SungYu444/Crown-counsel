# Performance and reliability

All numbers here were **measured** with `scripts/load_test.py` on one development
machine. They are not projections. Rerun the script on your own hardware before
sizing a deployment.

## Test environment

| Item | Value |
|------|-------|
| CPU | Intel Xeon W-11855M, 6 cores / 12 threads |
| RAM | 31.7 GB |
| OS | Windows 11 Enterprise |
| Backend | 1 uvicorn worker (no `--workers`), Python 3.12, SQLAlchemy pool 10 + 10 overflow |
| Database | PostgreSQL 16.2 (embedded `pgserver` build), same machine, default config |
| Client | `httpx`, same machine (loopback) |

The client, API, and database all run on one machine, so they compete for CPU.
Each process also shares the host with other workloads.

## How to reproduce

```powershell
# backend running on 127.0.0.1:8000; keys from `afr-admin create-key`
$env:AFR_API_KEY  = "<write key>"
$env:AFR_READ_KEY = "<read key>"
.venv\Scripts\python.exe scripts\load_test.py --scale 1.0 --json load.json
.venv\Scripts\python.exe scripts\load_test.py --db-interrupt-only   # stops/starts the dev PG
```

Use `--scale` to multiply all event counts. At scale 1.0 the ingestion scenarios
send 20k + 20k + 2k + 10k events. The load test tags all of its agent ids with
`demo-load-*`; delete them before production use (see `docs/troubleshooting.md`).

## Results (scale 1.0)

### Ingestion

| Scenario | Events | Batching | Throughput | Batch latency p50 / p95 / p99 |
|----------|-------:|----------|-----------:|---------------------|
| Burst (new events) | 20,000 | 100 × 200, 8 concurrent | **1,518 events/s** | 1,035 / 1,327 / 1,546 ms |
| Duplicate re-send of the same 20,000 | 20,000 | 100 × 200, 8 concurrent | 1,558 events/s | 999 / 1,288 / 1,355 ms |
| Out-of-order (shuffled run) | 2,000 | 20 × 100, 4 concurrent | 1,359 events/s | 274 / 372 / 431 ms |
| Large trace (one run) | 10,000 | 20 × 500, 2 concurrent | 1,554 events/s | 658 / 731 / 874 ms |

Correctness checks in the same run:

* All 20,000 re-sent events were reported as `duplicates`. None were stored
  twice and there were 0 conflicts.
* After shuffled delivery the out-of-order run reconstructed with `0` ordering
  gaps, `0` span anomalies, status `completed`, and ordering method
  `producer_sequence`.
* There were 0 HTTP 429 responses and 0 HTTP errors. The default rate limit is
  50 req/s with a burst of 200 per key, and 200-event batches stay well under it.

### Ingestion optimization: before and after

The first measurement at scale 0.1 gave **~540 events/s** with p50 2.8 s per
200-event batch. Profiling showed most of the time went to SQLAlchemy compiling
one multi-row `INSERT ... VALUES (...), (...)` statement per batch, with about
14k compiler visits per batch. Switching to a Core `executemany` insert
("insertmanyvalues", compiled once and cached) cut the in-process ingest time for
200 events from ~518 ms to 80–160 ms. End-to-end throughput rose to the
~1,500 events/s above. All 78 backend tests pass with the change.

The remaining batch latency under 8 concurrent clients mostly comes from one
Python process serializing validation and JSON work under the GIL. The next
steps to try are running more uvicorn workers or a gunicorn deployment, and
deferring redaction. Rate limiting and SSE are per process today (see
Limitations).

### Reconstruction and queries (10,000-event, 4,999-span run)

| Operation | Median |
|-----------|-------:|
| `GET /api/runs/{id}/tree` (full reconstruction) | 1,131 ms |
| `GET /api/runs/{id}/timeline` (first page) | 935 ms |
| `GET /api/events?run_id=...` (search page) | 22 ms |

At scale 0.1 (1,000 events, 499 spans) the same operations took 83, 86, and
12.6 ms. Reconstruction cost grows roughly linearly with run size.
`AFR_MAX_RECONSTRUCT_EVENTS` (default 20,000) caps memory. A larger run is
reconstructed from its first N events and flagged with `ordering.truncated:
true`; it is never silently cut. The timeline endpoint currently reconstructs
the run before paging, which is why it costs about as much as `/tree`. Caching
reconstruction results is on the roadmap.

### Concurrent SDK agents

There were 10 agent threads, each with its own `Recorder`, running 20 runs × 10
tool calls. That produced **4,820 events in 3.5 s**: 4,820 sent, 0 dropped,
0 failed send attempts.

### Database interruption

One SDK agent emitted events while the script stopped PostgreSQL (`pg_ctl stop
-m fast`) and started it again.

| Observation | Value |
|-------------|-------|
| Actual outage | 45 s. The planned outage was 4 s; each `/ready` probe was slow while PG was down, so the scripted loop ran longer. |
| `/ready` during the outage | `503` (then `200` after restart) |
| Ingestion response during the outage | `503 database_unavailable` with `Retry-After: 2`. Before this fix it was a generic 500. |
| SDK failed send attempts (retried) | 8 |
| SDK events dropped | **0** |
| Events persisted for the run | 64 / 64, run status `completed` |
| Backend restart required | No. The connection pool recovered by itself (`pool_pre_ping`). |

Delivery depends on the outage being shorter than the SDK retry budget. With
the default `max_retries=4` and exponential backoff, the budget is a few
seconds; the test used `max_retries=8`. A longer outage drops events, the SDK
counts them in `stats()["dropped_send_failed"]`, and the agent keeps working.
See "Event loss" in `docs/sdk.md`.

### Backend restarts

`backend/tests/test_sdk_e2e.py` restarts the uvicorn process in the middle of a
run. The SDK keeps the buffered events, retries, and all events arrive. This
runs on every `pytest` run.

## Resource requirements

Measured on the machine above while idle after the load test:

* uvicorn process: about **90 MB** working set.
* PostgreSQL: the `events` table holds **41,837 events in 35 MB including
  indexes**, about 0.9 KB per event. The whole database is 43 MB. The data
  directory is 145 MB because it includes WAL and the cluster catalog. Size
  `AFR_RETENTION_DAYS` from the per-event figure and your event rate.
* Frontend: static files served by the backend (`AFR_FRONTEND_DIST`). There is
  no Node.js runtime in production.

A machine with 2 vCPU, 2 GB RAM, and 10 GB disk is a reasonable starting point
for a few agents emitting hundreds of events per minute. That figure is an
extrapolation, not a measurement; rerun `load_test.py` on the target machine.

## Memory bounds

* The SDK queue is bounded (`max_queue`, default 10,000 events) with a
  configurable overflow policy.
* Server request bodies are capped by `AFR_MAX_REQUEST_BYTES` (1 MiB) and
  batches by `AFR_MAX_BATCH_EVENTS` (500).
* Query pages are capped by `AFR_MAX_QUERY_LIMIT` (500), and reconstruction by
  `AFR_MAX_RECONSTRUCT_EVENTS`.
* SSE carries ids only, with at most `AFR_SSE_MAX_CLIENTS` (50) streams. Each
  stream has a bounded queue. When a slow client's queue fills, the queue is
  replaced with a single `resync` message, and the dashboard refetches.
* The dashboard never loads unbounded event lists. Every list is paginated.

## Limitations

* One worker process was measured. Multi-worker throughput has not been
  measured.
* Rate limiting, the SSE broker, and the detection scheduler are in-process.
  With several workers, each worker enforces its own limits and runs detection.
  That is safe because detection is idempotent, but it is redundant.
* No measurements exist yet for Linux or for PostgreSQL on separate hardware.

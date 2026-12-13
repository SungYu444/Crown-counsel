# Crown Counsel / AI Agent Flight Recorder

**Crown Counsel** is the Agent HQ built on this codebase: a live **Agent Floor**,
unified **Inbox**, **registry**, and connectors for Hermes / VPS / Cursor, on top
of the Flight Recorder telemetry core. See [docs/crown-counsel.md](docs/crown-counsel.md)
and [docs/orchestration.md](docs/orchestration.md).

The telemetry core remains an observability, debugging, and execution-analysis
platform for autonomous AI agents. It is self-hosted, works with any agent
framework and any LLM provider, and the **event stream is still observation-first**
(chat/control is a separate plane).

![Overview](docs/screenshots/overview.png)

## Why

Long-running agents fail in ways ordinary logs don't explain:

* a tool fails silently five times in a row;
* a run stops without ever emitting "failed";
* the context window grows until costs spike;
* an approval request sits unanswered for an hour.

The Flight Recorder captures a structured, ordered event stream from your
agents. It then reconstructs each run as a tree of tasks, tool calls, and model
calls, and answers these questions with evidence:

* What did the agent do, in what order, and why did it stop?
* Which tools failed, how often, and with which errors? Is it retrying in a
  loop?
* How long did each step take, and how many tokens did it use? What is the
  **estimated** cost?
* Which actions requested human approval, and what was decided?
* Which checkpoints exist for an interrupted run?

It never invents missing events. Missing data is shown as `unknown`,
`interrupted`, gaps, or anomalies.

## Architecture

```
 ┌──────────── your agent process ────────────┐
 │ agent code ─► flight_recorder SDK          │   no network I/O on agent threads
 │   (redact → bounded queue → batch sender)  │   backend down ⇒ agent unaffected
 └──────────────────────┬─────────────────────┘
                        │ HTTPS/HTTP  POST /api/events/batch  (write-scoped key)
                        ▼                         ▲ JSONL import (log adapter)
 ┌──────────────────── backend (FastAPI) ───────────────────────────┐
 │ auth+rate limit → validate (schema v1) → redact → idempotent insert│
 │   → run projection (upsert) → SSE notify (ids only)                │
 │ reconstruction · failure-detection rules · cost registry · retention│
 └──────────────┬────────────────────────────────────┬──────────────┘
                ▼                                    ▼ read-scoped key
        PostgreSQL (events = source of truth)   React dashboard (served by API)
```

Events are immutable and ordered by `(producer_id, sequence_number)`, not by
wall clock. Run status is *derived* from events at read time. See
[docs/architecture.md](docs/architecture.md),
[docs/event-schema.md](docs/event-schema.md), and the ADRs in
[docs/decisions/](docs/decisions/).

## Quick start (verified on Windows 11, no Docker)

Prerequisites: [uv](https://docs.astral.sh/uv/) (or Python 3.12+) and Node.js 22.19+ (CI uses 24).
The development database is an embedded PostgreSQL 16 (`pgserver`). Nothing
listens on a public interface.

```powershell
cd agent-flight-recorder

# 1. Python environment (backend + SDK)
uv venv .venv --python 3.12
uv pip install --python .venv -e "backend[dev]" -e "sdk[dev]"

# 2. Database: starts embedded PostgreSQL in .data/pg and prints its URL
$env:AFR_DATABASE_URL = (.venv\Scripts\python.exe scripts\dev_postgres.py)
cd backend
..\.venv\Scripts\alembic.exe upgrade head

# 3. API keys (printed once; only hashes are kept). One pair per deployment.
#    Dashboard key goes in the browser. The write key below is for telemetry.
#    Inbox poll/reply needs a separate write key per agent, after it is registered:
#    afr-admin create-key --name <agent_id> --scopes write --agent-id <agent_id>
..\.venv\Scripts\afr-admin.exe create-key --name agents    --scopes write
..\.venv\Scripts\afr-admin.exe create-key --name dashboard --scopes read,chat,admin

# 4. Dashboard build
cd ..\frontend
npm.cmd ci
npm.cmd run build

# 5. Run the API (serves the dashboard too) on localhost only
cd ..\backend
$env:AFR_FRONTEND_DIST = (Resolve-Path ..\frontend\dist).Path
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000> and paste the **dashboard** key. The key is kept in
`sessionStorage` and cleared when the tab closes. Health checks:
`GET /health` (process) and `GET /ready` (database plus migrations).

To run your own copy on another machine, copy `.env.example` to `.env` and
create new keys there. Do not reuse someone else's `.env`, database, or keys.
Details: [docs/crown-counsel.md](docs/crown-counsel.md).

On Linux or macOS, use `.venv/bin/...` and `npm`. For frontend development,
`npm run dev` serves on `127.0.0.1:5173` and proxies `/api` to the backend.

### Demo data (synthetic, clearly labelled)

In a second terminal:

```powershell
$env:AFR_API_KEY   = "<write key>"
$env:AFR_ADMIN_KEY = "<read,admin key>"   # loads synthetic demo prices
$env:AFR_READ_KEY  = "<read,admin key>"   # runs detection immediately
.venv\Scripts\python.exe scripts\run_demo.py
```

This creates five scenarios: a successful research workflow, repeated tool
failures, an interrupted execution (a real child-process crash followed by a
restart), approvals (granted, expired, and still pending), and high token
usage. All agent ids start with `demo-`, every event is marked `demo`, and the
dashboard shows a **DEMO** badge. Turn off "Include demo data" to hide them.

### Docker Compose (untested)

`docker-compose.yml` and `Dockerfile` are provided but **have not been built or
run**, because Docker was not available on the development machine. Ports are
published on `127.0.0.1` only, and the database is not published at all.

## Instrumenting an agent

```python
from flight_recorder import Recorder

recorder = Recorder(endpoint="http://127.0.0.1:8000", api_key=os.environ["AFR_API_KEY"],
                    agent_id="research-agent", heartbeat_interval_s=30)

with recorder.run(task="Investigate repository"):
    with recorder.tool_call("git_search"):
        results = search_repository()
    with recorder.model_call("my-model", provider="my-provider") as call:
        answer = llm(results)
        call.set_usage(input_tokens=1200, output_tokens=150)   # if the provider reports it

recorder.shutdown()
```

The SDK also provides async context managers, decorators
(`@recorder.traced_tool()`), explicit events, retries, approvals, checkpoints,
sampling, and W3C `traceparent` propagation. See
[examples/simple_agent.py](examples/simple_agent.py) for a complete runnable
agent and [docs/sdk.md](docs/sdk.md) for the full guide.

## Dashboard

| Page | Shows |
|------|-------|
| Overview | Active agents and runs, completed and failed runs, recent errors, pending approvals, tokens, estimated cost, open detections |
| Agents / Agent detail | Per-agent runs, status, last activity, and checkpoints |
| Sessions, Runs | Filterable and paginated, with derived status |
| Run detail | Execution tree (nested spans, retries grouped), Gantt timing, tool and model calls, errors and retries, approvals and checkpoints, alerts, ordering gaps and anomalies |
| Replay (tab of Run detail) | Read-only, step-through replay: play, pause, step, jump, filter, search. Nothing is re-executed. |
| Search | Event search by agent, run, session, type, tool, model, status, error type, and time range |
| Tool calls | Per-tool volume, failure rate, and latency |
| Errors | Failures by type, with links to the exact events |
| Approvals | Approval records and states (informational only) |
| Costs | Cost per run, agent, model, and day; token trends; unpriced and unknown usage called out |
| Settings | API key, effective thresholds, rule catalogue, pricing registry |

Updates arrive live over Server-Sent Events. Every list is paginated.

| Run tree | Replay |
|---|---|
| ![Run tree](docs/screenshots/run-tree.png) | ![Replay](docs/screenshots/replay.png) |
| ![Timeline](docs/screenshots/timeline.png) | ![Costs](docs/screenshots/costs.png) |

![Errors](docs/screenshots/errors.png)

## Failure detection

There are ten deterministic rules, with configurable thresholds and
suppressions:

* repeated identical tool failures;
* excessive retries;
* tool timeouts;
* long-running operations;
* missing heartbeats;
* high error rate;
* repeated authentication failures;
* rapid token growth;
* approvals waiting too long;
* long idle gaps.

Every detection records the rule id, the evidence event ids, the severity, an
explanation, and a suggested investigation. A single slow operation is never
reported as "stuck". There is no automatic remediation.

## Security model (summary)

* **Captured by default:** event types, ids, ordering, timestamps, durations,
  status, tool and model names, token counts, error types, redacted and
  truncated error messages, and metadata you pass explicitly (redacted).
* **Never captured by default:** environment variables, API keys and auth
  headers, prompts, model responses, tool arguments and results (opt-in only),
  file contents, and serialized agent state.
* Redaction fails closed and runs **in the SDK and again on the server**.
* API keys are stored hashed. Each deployment creates its own. Scopes are
  separated: `write` for agents, `read` and `chat` for the dashboard, `admin`
  for the registry, pricing, suppressions, and audit. The `write` key is not
  pasted into the browser. Requests are rate-limited and size-limited. Admin
  changes are audit-logged.
* The server binds to localhost by default. A strict CSP is set; the UI renders
  all recorded content as inert text. Event payloads are never executed, and
  nothing is sent to external AI services.
* **Observation only:** approval records are informational and cannot approve
  anything. Replay never re-executes tools or models. Checkpoints are metadata
  only and are never deserialized.

See [docs/security-model.md](docs/security-model.md).

## Testing

| Suite | Command | Result (latest run) |
|-------|---------|------------------|
| Backend: unit, PostgreSQL integration, SDK↔API end-to-end | `cd backend; ..\.venv\Scripts\python.exe -m pytest` | 78 passed |
| SDK | `cd sdk; ..\.venv\Scripts\python.exe -m pytest` | 31 passed |
| Frontend unit (Vitest) | `cd frontend; npx.cmd vitest run` | 19 passed |
| Dashboard E2E (Playwright, against the running stack) | `cd frontend; $env:AFR_E2E_API_KEY="<read>"; $env:AFR_E2E_WRITE_KEY="<write>"; npx.cmd playwright test` | 6 passed |
| Load and resilience | `scripts\load_test.py` | see [docs/performance.md](docs/performance.md) |

CI (`.github/workflows/agent-flight-recorder.yml`) runs the backend, SDK, and
frontend unit suites.

## Performance (measured, single worker, one laptop)

* About 1,500 events/s ingested in 200-event batches with 8 concurrent clients.
* Re-sent duplicates are detected 100% of the time.
* Shuffled delivery is reconstructed with no ordering errors.
* A 45 s database outage lost 0 events.

See [docs/performance.md](docs/performance.md) for the full method, numbers,
and limits. **Resource needs:** about 90 MB RAM for the API process, plus
PostgreSQL. Events use about 0.9 KB each on disk, including indexes.

## Limitations

* Python SDK only. Other languages can use the HTTP API directly.
* **No framework adapters are implemented yet** (LangGraph, Hermes, AutoGen,
  CrewAI, MCP). The generic SDK and the JSONL log adapter are the supported
  paths. See [docs/integrations.md](docs/integrations.md).
* Events can be lost if the backend is down longer than the SDK retry budget
  or if the process is killed before flushing. Loss is counted in
  `recorder.stats()`. See [docs/sdk.md](docs/sdk.md).
* Cost figures are estimates from an operator-maintained pricing registry. They
  are not billing data. Only synthetic demo prices are shipped.
* Rate limiting, SSE fan-out, and detection scheduling are per process. One
  worker is the tested configuration.
* Ordering across producers is heuristic and flagged as such.
* Docker Compose and the CI workflow have not been executed. There is no
  built-in TLS; put a reverse proxy in front before any non-local exposure.
* RAG / natural-language investigation is not implemented. Search is
  deterministic.

## Roadmap

1. A LangGraph callback adapter, tested against a pinned version.
2. Hermes inspection, and then a hook-based or log-based adapter.
3. An OTLP exporter and receiver.
4. Caching reconstruction results for very large runs; multi-worker support
   (shared rate limit, leader-elected detection).
5. Optional citation-backed natural-language investigation over recorded
   events, opt-in and local-model friendly.
6. OIDC login for the dashboard.

## Documentation

[architecture](docs/architecture.md) ·
[event schema](docs/event-schema.md) ·
[SDK](docs/sdk.md) ·
[API and configuration](docs/api.md) ·
[security model](docs/security-model.md) ·
[integrations](docs/integrations.md) ·
[performance](docs/performance.md) ·
[troubleshooting](docs/troubleshooting.md) ·
[progress](docs/progress.md) ·
[crown counsel](docs/crown-counsel.md) ·
[orchestration](docs/orchestration.md)

License: Apache-2.0 (as declared in the package metadata).

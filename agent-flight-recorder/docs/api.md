# HTTP API

The base URL defaults to `http://127.0.0.1:8000`. The server generates OpenAPI
docs at `/docs` and `/openapi.json`. This document summarises the stable
surface.

## Authentication and scopes

Send the key as `Authorization: Bearer afr_...` or `X-API-Key: afr_...`. Keys
are created with the CLI and stored only as SHA-256 hashes.

```powershell
cd backend
afr-admin create-key --name agents    --scopes write                 # telemetry on agent hosts
afr-admin create-key --name hermes-vps --scopes write --agent-id hermes-vps  # that agent's inbox
afr-admin create-key --name dashboard --scopes read,chat,admin       # the browser
afr-admin list-keys
afr-admin revoke-key <id>
```

Create these in each deployment's own database. Do not commit the secrets.
See [crown-counsel.md](crown-counsel.md).

| Scope | Allows |
|-------|--------|
| `write` | `POST /api/events`, `POST /api/events/batch`. `GET /api/chat/agent/pending` and `POST /api/chat/agent/reply` only for the registered agent passed as `--agent-id` when the key was created. The request `agent_id` must match that binding. An unbound write key cannot poll or reply. It cannot read the dashboard. |
| `read` | All `GET /api/*`, `GET /api/stream`, and `POST /api/runs/{id}/analyze` (re-runs read-only analysis). |
| `chat` | `POST /api/chat/send`. `admin` may also send. |
| `admin` | `/api/admin/*` and the agent registry. Every admin change is written to the audit log. |

`/health` and `/ready` need no authentication and reveal no data.

## Errors

Every error uses one envelope:

```json
{"error": {"code": "validation_error", "message": "request validation failed", "details": [...]}}
```

Validation details include the field location and message but **never echo the
submitted value**, because it may contain secrets.

| Status | Code examples |
|--------|---------------|
| 400 | `bad_request`, `malformed_json`, `invalid_cursor`, `invalid_limit`, `unknown_rule` |
| 401 / 403 | `unauthenticated`, `forbidden` (missing scope) |
| 404 | `not_found` |
| 413 | `payload_too_large`, `batch_too_large` |
| 415 | `unsupported_media_type` |
| 422 | `validation_error`, or a batch where every event was rejected |
| 429 | `rate_limited`, with a `Retry-After` header |
| 503 | `not_ready`, `database_unavailable` (with `Retry-After`), `too_many_streams` |

## Ingestion

### `POST /api/events` and `POST /api/events/batch`

The single endpoint takes one event object. The batch endpoint takes
`{"events": [...]}` with at most `AFR_MAX_BATCH_EVENTS` (500) events and a body
of at most `AFR_MAX_REQUEST_BYTES` (1 MiB). `docs/event-schema.md` defines the
event format.

Response (status `200`; `207` if some events were rejected; `422` if all were):

```json
{"accepted": 198, "duplicates": 1, "conflicts": 0, "rejected": 1,
 "results": [{"index": 0, "event_id": "...", "status": "accepted"},
             {"index": 7, "event_id": "...", "status": "duplicate"},
             {"index": 9, "event_id": "...", "status": "rejected", "errors": [{"loc": [...], "msg": "..."}]}]}
```

* **Idempotent**: deduplication uses `event_id`. A byte-identical re-send is a
  `duplicate`. The same `event_id` with different content is a `conflict`; the
  original is kept and the conflict is reported, never silently overwritten.
* **Order-independent**: events may arrive in any order. Ordering comes from
  `(producer_id, sequence_number)`, not wall-clock time (ADR-0001).
* **Missing parents are accepted.** Reconstruction reports them as anomalies.
* **Unknown event types** are stored with their raw type and shown as unknown,
  provided the `schema_version` major version is supported.
* Redaction runs on the server before storage, even if the SDK already
  redacted.
* Expensive analysis is not done inline. Failure detection runs on a schedule
  (`AFR_DETECTION_INTERVAL_S`) or on demand.

## Read API (scope `read`)

Lists are cursor-paginated: pass `limit` (≤ `AFR_MAX_QUERY_LIMIT`) and the
returned `next_cursor` as `cursor`.

| Endpoint | Purpose and main filters |
|----------|--------------------------|
| `GET /api/overview` | Counts by derived status, recent errors, pending approvals, tokens, estimated cost |
| `GET /api/agents`, `GET /api/agents/{id}` | Agents with run counts, last activity, and recent runs |
| `GET /api/sessions` | `agent_id` |
| `GET /api/runs` | `agent_id`, `session_id`, `status` (running/completed/failed/interrupted/unknown), `include_demo` |
| `GET /api/runs/{id}` | Run summary: derived status and its evidence, `event_count`, cost, tokens |
| `GET /api/runs/{id}/tree` | Reconstructed span tree, `ordering` (method, gaps, truncated), `anomalies` |
| `GET /api/runs/{id}/timeline` | Replay sequence: `offset`, `limit`, `event_type` (repeatable), `q` |
| `POST /api/runs/{id}/analyze` | Run the detection rules for this run now. Read-only with respect to agents. |
| `GET /api/events` | Search: `agent_id`, `run_id`, `session_id`, `event_type`, `tool_name`, `model_name`, `status`, `error_type`, `since`, `until`, `q` |
| `GET /api/events/{event_id}` | One event, including stored (redacted) metadata |
| `GET /api/tool-calls` | Per-tool counts, failures, and latency: `agent_id`, `since_hours` |
| `GET /api/errors` | Failed events grouped by error type |
| `GET /api/detections`, `GET /api/rules` | Failure-detection results with evidence event ids; the rule catalogue with thresholds |
| `GET /api/costs` | Cost by run, agent, model, and day: `since_days`, `agent_id` |
| `GET /api/pricing` | Pricing registry |
| `GET /api/approvals` | Approval records: state PENDING/APPROVED/DENIED/EXPIRED/CANCELLED |
| `GET /api/checkpoints` | Checkpoint metadata. The recorder never stores or loads the state itself. |
| `GET /api/meta/event-types`, `GET /api/settings` | Event type registry; effective non-secret settings |

### Realtime: `GET /api/stream`

This is a Server-Sent Events stream of **ids only**, for example
`{"type":"events","count":3,"run_ids":[...]}` or `{"type":"resync"}`. Clients refetch
through the normal authorized endpoints. The dashboard reads the stream with
`fetch()` so the API key stays in a header and never appears in a URL. At most
`AFR_SSE_MAX_CLIENTS` streams are allowed, with keep-alives every
`AFR_SSE_KEEPALIVE_S`.

## Admin API (scope `admin`)

| Endpoint | Body |
|----------|------|
| `POST /api/admin/pricing` | `{"prices": [{"provider", "model", "currency", "effective_from", "input_per_mtok", "output_per_mtok", "cached_input_per_mtok"?, "source"?}]}`. Costs of affected events are recomputed. |
| `POST /api/admin/suppressions` | `{"rule_id", "agent_id"?, "tool_name"?, "reason", "expires_at"?}`. Matching detections are marked as suppressed, not deleted. |
| `DELETE /api/admin/suppressions/{id}` | |
| `GET /api/admin/audit` | `limit` |

The `afr-admin` CLI also supports `load-pricing <yaml>`, `analyze`, and
`retention`.

## Configuration reference

All settings are environment variables with the `AFR_` prefix. They can also
be placed in a `.env` file in the backend working directory. They are validated
at startup, and the server refuses to start on invalid values.

| Variable | Default | |
|----------|---------|---|
| `AFR_DATABASE_URL` | required | `postgresql+psycopg://user:pass@host:5432/db` |
| `AFR_ENVIRONMENT` | `development` | `development`, `test`, or `production` |
| `AFR_LOG_LEVEL` | `INFO` | |
| `AFR_FRONTEND_DIST` | unset | Path to the built dashboard (`frontend/dist`). When set, the API serves it. |
| `AFR_CORS_ORIGINS` | empty | Comma-separated browser origins. Leave empty when the page and API share one origin. |
| `AFR_MAX_REQUEST_BYTES` | `1048576` | Request body limit |
| `AFR_MAX_BATCH_EVENTS` | `500` | |
| `AFR_MAX_METADATA_BYTES` | `16384` | Per-event metadata limit |
| `AFR_MAX_QUERY_LIMIT` | `500` | Maximum page size |
| `AFR_MAX_RECONSTRUCT_EVENTS` | `20000` | Larger runs are reconstructed partially and flagged `truncated` |
| `AFR_RATE_LIMIT_PER_SECOND` / `AFR_RATE_LIMIT_BURST` | `50` / `200` | Token bucket per API key, per process |
| `AFR_RUN_STALE_AFTER_S` | `300` | No activity for this long makes a run `unknown`. That is never shown as a crash. |
| `AFR_HEARTBEAT_TIMEOUT_S` | `180` | `missing_heartbeat` rule |
| `AFR_DETECTION_ENABLED` / `AFR_DETECTION_INTERVAL_S` / `AFR_DETECTION_LOOKBACK_HOURS` | `true` / `30` / `24` | |
| `AFR_REPEATED_FAILURE_THRESHOLD` | `3` | |
| `AFR_EXCESSIVE_RETRY_THRESHOLD` | `5` | |
| `AFR_TOOL_TIMEOUT_S` / `AFR_LONG_OPERATION_S` | `120` / `600` | |
| `AFR_ERROR_RATE_THRESHOLD` / `AFR_ERROR_RATE_MIN_OPERATIONS` | `0.5` / `10` | |
| `AFR_AUTH_FAILURE_THRESHOLD` | `3` | |
| `AFR_TOKEN_GROWTH_RATIO` / `AFR_TOKEN_GROWTH_MIN_CALLS` / `AFR_RUN_TOKEN_BUDGET` | `3.0` / `5` / `200000` | |
| `AFR_APPROVAL_WAIT_S` / `AFR_IDLE_GAP_S` | `900` / `900` | |
| `AFR_RETENTION_DAYS` / `AFR_RETENTION_INTERVAL_S` | `30` / `3600` | Runs whose last event is older than this are deleted with their events and detections, along with old run-less lifecycle events |
| `AFR_SSE_KEEPALIVE_S` / `AFR_SSE_MAX_CLIENTS` | `15` / `50` | |

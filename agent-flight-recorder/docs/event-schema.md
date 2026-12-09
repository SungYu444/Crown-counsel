# Event Schema (v1)

The event is the only unit of data the flight recorder ingests. Everything else
(runs, execution trees, detections, costs, approvals, checkpoints) is **derived**
from stored events. The authoritative implementation is
`backend/app/schemas/events.py` and `backend/app/event_types.py`; the SDK mirrors
it in `sdk/flight_recorder/`.

## Domain model

| Concept | Definition | Identifier |
|---|---|---|
| **Agent** | A named autonomous program (e.g. `research-agent`). Not registered up front; it exists once it emits events. | `agent_id` (caller-chosen string) |
| **Session** | A user-meaningful grouping of runs (a conversation, a job, a day of work). One session has many runs. | `session_id` (string, SDK default UUID4) |
| **Run** | One end-to-end execution of an agent toward a goal. Root of an execution tree. One run belongs to exactly one agent and one session. | `run_id` (string, SDK default UUID4) |
| **Trace** | The W3C/OpenTelemetry-compatible trace that groups all spans of a run. Normally 1 run = 1 trace. | `trace_id` (32 lowercase hex) |
| **Span** | One timed operation with a start and (ideally) an end: the run itself, a task, a tool call, a model call. | `span_id` (16 lowercase hex) |
| **Task** | A span of kind `task`: a logical step the agent decided to take ("plan", "summarize"). Tasks nest. | span |
| **Tool call** | A span of kind `tool_call` representing an invocation of an external capability. | span + `tool_name` |
| **Model call** | A span of kind `model_call` representing an LLM request. Carries token usage. | span + `model_name` |
| **Event** | An immutable record that something happened at a point in time. Spans are represented by a *start* event and an *end* event that share a `span_id`. | `event_id` (UUID) |
| **Error** | Not a separate entity: the `error_type`/`error_message` fields on `*_FAILED` (or `WARNING`) events. | event |
| **Approval request** | A human-in-the-loop decision point. `APPROVAL_REQUESTED` opens it, `APPROVAL_GRANTED`/`APPROVAL_DENIED` close it. | `approval_id` |
| **Checkpoint** | Metadata describing persisted agent state (reference + hash, never the state itself). | `checkpoint_id` |

Relationships:

```
Agent 1──* Run *──1 Session
Run 1──1 Trace 1──* Span (tree via parent_span_id)
Span 1──* Event (start, end, and point events emitted inside it)
Run 1──* Approval (approval_id) ; Run 1──* Checkpoint (checkpoint_id)
```

### Parent / child operations

Every event carries the `span_id` of the span it belongs to and the
`parent_span_id` of that span's parent. The run span is the root
(`parent_span_id = null`). A tool call inside a task inside a run:

```
RUN_STARTED        span=A parent=null
TASK_STARTED       span=B parent=A
TOOL_CALL_STARTED  span=C parent=B
TOOL_CALL_FAILED   span=C parent=B
TASK_COMPLETED     span=B parent=A
RUN_COMPLETED      span=A parent=null
```

Point events (`HEARTBEAT`, `WARNING`, `RETRY_SCHEDULED`, `APPROVAL_*`,
`CHECKPOINT_CREATED`) use the `span_id` of the span that was active when they
were emitted; they do not create spans.

### Retries

A retry is a **new span** for the new attempt (a new `span_id`) with the same
parent and the same `tool_name`/`model_name`. Optional fields link attempts:

* `attempt` – 1-based attempt number of this span.
* `retry_of_span_id` – the span of the failed previous attempt.
* `RETRY_SCHEDULED` – optional point event emitted between attempts with
  `metadata.delay_ms` and `metadata.reason`.

This keeps every attempt's timing/outcome observable and never rewrites history.

## Ordering

Wall-clock timestamps are **not** trusted for ordering (clock skew, NTP jumps,
multiple hosts, coarse clocks). Ordering uses:

1. `producer_id` – UUID of the emitting SDK instance (one per process/recorder).
2. `sequence_number` – strictly increasing integer per (producer, run),
   starting at 0 for each run and assigned at emission time under a lock
   (monotonic even if the wall clock goes backwards). Counting per run makes a
   gap inside a run meaningful: an event of *that run* is missing.

Within one (producer, run), `sequence_number` is the total order. A run normally has a
single producer. If a run has several producers (e.g. the agent restarted and
resumed the run), producers are ordered by the earliest timestamp each
reported, then by `sequence_number` within each producer. This cross-producer
order is a best-effort heuristic and is flagged in the reconstruction
(`ordering.multi_producer = true`). The server additionally stores an
`ingest_seq` (database serial) and `ingested_at` for diagnostics but never uses
ingestion order as execution order.

Gaps in a producer's `sequence_number` within a run are reported as
`ordering.gaps` (possible event loss, sampling, or events still in flight).

## Wire format

`schema_version` is `"MAJOR.MINOR"`. The server accepts major version `1` with
any minor version. Unknown **optional** fields are rejected (to catch typos);
newer minor versions must only add fields under `metadata` or be released
together with a server upgrade. Unknown major versions are rejected with a
`422` and code `unsupported_schema_version`.

### Required fields

| Field | Type | Notes |
|---|---|---|
| `event_id` | UUID string | Idempotency key. |
| `schema_version` | string | `^1\.\d+$` |
| `agent_id` | string 1–200 | Printable, no control characters. |
| `session_id` | string 1–200 | |
| `run_id` | string 1–200 | |
| `trace_id` | 32 lowercase hex | Not all zeros. |
| `span_id` | 16 lowercase hex | Not all zeros. |
| `parent_span_id` | 16 lowercase hex or `null` | Must differ from `span_id`. |
| `event_type` | string | Known type (below) **or** any `^[A-Z][A-Z0-9_]{0,63}$` (stored as unknown). |
| `timestamp` | RFC 3339 with timezone | Occurrence time reported by producer. |
| `sequence_number` | integer ≥ 0 | |
| `status` | enum | `started`, `succeeded`, `failed`, `pending`, `info` |
| `metadata` | object | ≤ 16 KiB serialized, depth ≤ 6. Free-form, redacted server-side. |

### Optional fields

| Field | Type | Notes |
|---|---|---|
| `producer_id` | UUID | Strongly recommended; SDK always sets it. |
| `name` | string ≤ 200 | Human label of the span (task name, run task). |
| `duration_ms` | number ≥ 0 | On end events. |
| `error_type` | string ≤ 200 | Exception class / error code. |
| `error_message` | string ≤ 2000 | Redacted server-side. |
| `tool_name` | string ≤ 200 | |
| `model_name` | string ≤ 200 | |
| `provider` | string ≤ 100 | Model provider (`openai`, `anthropic`, `local`...). |
| `token_usage` | object | `input_tokens`, `output_tokens`, `cached_tokens` (ints ≥ 0, optional), `source`: `provider_reported` \| `estimated` \| `unknown` (default `unknown`). |
| `estimated_cost` | object | `amount` (decimal ≥ 0), `currency` (ISO 4217, 3 letters). Producer-side estimate; the server computes its own from the pricing registry. |
| `approval_id` | string ≤ 200 | Required on `APPROVAL_*`. |
| `checkpoint_id` | string ≤ 200 | Required on `CHECKPOINT_CREATED`. |
| `attempt` | integer ≥ 1 | Retry attempt number. |
| `retry_of_span_id` | 16 hex | Previous attempt's span. |

### Event types

| Type | Kind | Phase | Expected status |
|---|---|---|---|
| `AGENT_STARTED` / `AGENT_STOPPED` | agent | point | `info` |
| `RUN_STARTED` / `RUN_COMPLETED` / `RUN_FAILED` | run | start / end / end | `started` / `succeeded` / `failed` |
| `TASK_STARTED` / `TASK_COMPLETED` / `TASK_FAILED` | task | start / end / end | same pattern |
| `TOOL_CALL_STARTED` / `_COMPLETED` / `_FAILED` | tool_call | start / end / end | same pattern |
| `MODEL_CALL_STARTED` / `_COMPLETED` / `_FAILED` | model_call | start / end / end | same pattern |
| `RETRY_SCHEDULED` | retry | point | `info` |
| `APPROVAL_REQUESTED` | approval | point | `pending` |
| `APPROVAL_GRANTED` / `APPROVAL_DENIED` | approval | point | `succeeded` / `failed` |
| `CHECKPOINT_CREATED` | checkpoint | point | `succeeded` |
| `HEARTBEAT` | heartbeat | point | `info` |
| `WARNING` | warning | point | `info` |

Semantics live in one registry (`EVENT_TYPE_SPECS`); application code asks the
registry (`spec.kind`, `spec.phase`, `spec.outcome`) instead of comparing
strings. Unknown event types are stored with `is_known_type = false`, shown as
generic point events, and ignored by rules that need semantics.

Status/type mismatches (e.g. `TOOL_CALL_FAILED` with `status=succeeded`) are
**rejected** — the type determines the outcome; status exists for consumers that
don't know the type.

### Approval states

Derived from events per `approval_id`: `PENDING` (requested, no decision),
`APPROVED` (`APPROVAL_GRANTED`), `DENIED` (`APPROVAL_DENIED`), `EXPIRED`
(`APPROVAL_DENIED` with `metadata.reason = "expired"`), `CANCELLED`
(`APPROVAL_DENIED` with `metadata.reason = "cancelled"`). These are records of
what the agent reported; the recorder never grants or denies anything.

### Checkpoint metadata

`CHECKPOINT_CREATED.metadata` may contain `storage_ref` (opaque string),
`state_version`, `integrity_hash` (`sha256:<hex>`), `size_bytes`. Serialized
state must not be sent; the server never deserializes checkpoint content.

## Example

```json
{
  "event_id": "6f1c1a52-5c84-4b8e-9f43-2d7f0f6f3a10",
  "schema_version": "1.0",
  "agent_id": "research-agent",
  "session_id": "8d2b...",
  "run_id": "c0f1...",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "span_id": "00f067aa0ba902b7",
  "parent_span_id": "a3ce929d0e0e4736",
  "event_type": "TOOL_CALL_FAILED",
  "timestamp": "2026-12-09T18:30:00.123Z",
  "sequence_number": 42,
  "producer_id": "0b8a...",
  "status": "failed",
  "tool_name": "git_search",
  "duration_ms": 812.4,
  "error_type": "TimeoutError",
  "error_message": "search timed out after 800ms",
  "attempt": 2,
  "metadata": {}
}
```

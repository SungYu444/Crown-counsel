# Python SDK guide

`flight-recorder-sdk` (`sdk/flight_recorder`) instruments any Python 3.10+ agent.
It has no runtime dependencies and makes no assumptions about the agent
framework or the LLM provider.

```powershell
pip install -e sdk          # from the repository root
```

## Quick example

```python
from flight_recorder import Recorder

recorder = Recorder(endpoint="http://127.0.0.1:8000", api_key=os.environ["AFR_API_KEY"],
                    agent_id="research-agent")

with recorder.run(task="Investigate repository"):
    with recorder.task("search"):
        with recorder.tool_call("git_search"):
            results = search_repository()
        with recorder.model_call("gpt-x", provider="example") as call:
            reply = llm(...)
            call.set_usage(input_tokens=1200, output_tokens=180)   # provider-reported

recorder.shutdown()      # flush and emit AGENT_STOPPED
```

`examples/simple_agent.py` is a complete runnable agent. It does real directory
scanning with retries, a checkpoint, and heartbeats.

## The API key

Use a **write-scoped** key created with `afr-admin create-key --scopes write`.
The SDK sends it only in the `Authorization` header. It is never logged and never
placed inside events. Read it from an environment variable or a secret store;
do not hard-code it.

## Instrumentation styles

| Style | Example |
|-------|---------|
| Context manager | `with recorder.tool_call("search") as span: ...` |
| Async context manager | `async with recorder.tool_call("search"): ...` |
| Decorator (sync or async) | `@recorder.traced_tool()`, `@recorder.traced_task()`, `@recorder.traced_model("m")`, `@recorder.traced_run(task=...)` |
| Explicit events | `recorder.emit(EventType.WARNING, metadata={...})`, `heartbeat()`, `warning()`, `retry_scheduled()`, `approval_requested/granted/denied()`, `checkpoint()` |

Nesting is tracked with `contextvars`, so parent and child spans are correct
across threads (each thread has its own stack) and across `asyncio` tasks.
`recorder.run()` opens a run span and a root task span.

An exception that leaves a span is recorded as `*_FAILED` with `error_type` set
to the exception class name, and then **re-raised**. The SDK never swallows
agent errors. Call `span.fail("ErrorType", "message")` to record a failure
without raising.

### Span methods

* `set_metadata(**kv)`: small, non-sensitive metadata. It is redacted and
  size-capped.
* `set_usage(input_tokens=, output_tokens=, cached_tokens=, source="provider_reported")`:
  token usage. `source` is `provider_reported`, `estimated`, or `unknown`. If
  you never call it, the usage is recorded as unknown.
* `set_reported_cost(amount, currency)`: cost reported by the provider, if any.
* `set_args(...)` / `set_result(...)`: **recorded only when
  `capture_payloads=True`**, and still redacted and truncated.
* `fail(error_type, message=None)`.

### Retries

```python
for attempt in range(1, 4):
    with recorder.tool_call("fetch", attempt=attempt) as span:
        try:
            return fetch()
        except TimeoutError:
            if attempt < 3:
                recorder.retry_scheduled(attempt=attempt + 1, delay_s=2, tool_name="fetch",
                                         retry_of=span)
```

Each attempt is its own span with `attempt` and `retry_of` set. The dashboard
groups attempts and the `excessive_retries` rule counts them.

### Approvals and checkpoints (observability only)

```python
recorder.approval_requested("appr-1", action="delete branch")   # extra kwargs become metadata
# ... your real approval mechanism decides ...
recorder.approval_granted("appr-1", decided_by="alice")
# or: recorder.approval_denied("appr-1", reason="expired")  # denied | expired | cancelled
recorder.checkpoint("ckpt-7", storage_ref="s3://bucket/key", state_version="3",
                    integrity_hash="sha256:...")
```

These calls *record* what your own approval and checkpoint mechanisms did. The
Flight Recorder never grants approvals, never stores agent state, and never
restores from checkpoints.

### Trace propagation

`recorder.traceparent()` returns a W3C `traceparent` string for the current
span. Pass it to downstream services to correlate traces with OpenTelemetry
tooling.

## Configuration

| Parameter | Default | Meaning |
|-----------|---------|---------|
| `endpoint` | `None` | Backend URL. With `None` and no `transport`, the recorder is disabled and every call is a no-op. |
| `api_key` | `None` | Write-scoped key. |
| `agent_id` | `"agent"` | Default agent id. |
| `session_id` | random | Group several runs under one session. |
| `sample_rate` | `1.0` | Fraction of runs recorded. Decided once per run, so a sampled run is always complete. |
| `capture_payloads` | `False` | Opt in to `set_args`/`set_result` content. |
| `capture_error_messages` | `True` | Include exception messages, redacted and truncated to `max_payload_chars`. Set `False` to keep only the error type. |
| `redactor` | built-in | A custom `Redactor` with extra key or regex rules. |
| `max_queue` | `10000` | Bounded in-memory buffer, measured in events. |
| `overflow` | `drop_oldest` | `drop_oldest`, `drop_newest`, or `block` (waits up to `block_timeout_s`, then drops). |
| `batch_size` / `flush_interval_s` | `200` / `1.0` | Automatic batching. |
| `max_retries` / `timeout_s` | `4` / `5.0` | Per-batch HTTP retries with jittered exponential backoff (0.25 s doubling, capped at 10 s). |
| `heartbeat_interval_s` | `None` | Emit `HEARTBEAT` for active runs. Recommended for long-running agents. |
| `transport` | HTTP | `FileTransport(path)` writes JSON Lines instead of HTTP (see `docs/integrations.md`). |
| `demo` | `False` | Marks all events as synthetic demonstration data. |
| `register_atexit` | `True` | Flush at interpreter exit. |

## What is captured

The table below is the authoritative list. `docs/security-model.md` covers the
reasoning.

**Captured by default:** event type, ids (agent, session, run, trace, span,
parent), the producer's sequence number and timestamps, status, durations, tool
and model names, provider, token counts, error *type*, the error message
(redacted and truncated; can be disabled), retry attempt numbers, approval and
checkpoint ids and metadata you pass explicitly, and metadata you pass via
`set_metadata` (redacted).

**Never captured automatically:** environment variables, API keys, auth
headers, prompts, model responses, tool arguments and results (unless
`capture_payloads=True`), file contents, stack-frame locals, and serialized
agent state.

**Redaction:** this always runs, including on opted-in payloads. Keys that look
secret (`password`, `secret`, `token`, `api_key`, `authorization`, `cookie`,
and similar) are replaced with `[REDACTED]`. Values matching common credential
patterns (bearer tokens, JWTs, `sk-...`/`ghp_...`/`github_pat_...`/Slack/AWS
keys, Flight Recorder `afr_...` keys, `password=...`-style assignments,
private-key blocks, and credentials embedded in URLs) are masked. The one exception is a
numeric value under a token-*count* key such as `input_tokens`, which is kept.
The server applies the same rules again as defense in depth.

## Failure isolation and event loss

The SDK is designed to **never break the agent**:

* All network I/O happens on a background thread. Instrumentation calls only
  enqueue.
* Internal SDK errors are caught and counted in `stats()["internal_errors"]`.
* If the backend is down, batches are retried. After `max_retries` the batch is
  dropped and counted in `dropped_send_failed`, and a rate-limited warning is
  logged.

**Events can be lost.** This is a deliberate trade-off: the agent's progress is
never blocked on observability. Loss happens when:

1. the backend is unreachable for longer than the retry budget
   (about 2–4 s of backoff with the defaults);
2. the queue overflows (`dropped_queue_full`);
3. the process is killed before `flush()`/`shutdown()` runs, e.g. `SIGKILL`
   or `os._exit`;
4. the server rejects an event as invalid (`rejected_by_server`).

Check `recorder.stats()` to see whether this happened. For runs where loss is
not acceptable, increase `max_retries` and `max_queue`, use
`overflow="block"`, or write to a `FileTransport` and import the file later.
Re-imports are safe because ingestion is idempotent on `event_id`.

The server marks missing information explicitly. For example, a span that
started but never ended is shown as `interrupted` or `unknown`. Missing events
are never invented.

## Tested behaviour

`sdk/tests/test_recorder.py` (31 tests) and `backend/tests/test_sdk_e2e.py`
cover the following, all run in CI:

* nesting across threads and async tasks;
* decorators;
* redaction;
* sampling;
* overflow policies;
* the backend being down;
* a backend restart in the middle of a run, with real uvicorn and PostgreSQL;
* schema compatibility with the server.

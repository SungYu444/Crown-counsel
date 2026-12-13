# Integrations

The Flight Recorder does not depend on any agent framework. This page lists
what is **implemented and tested** today and what is only designed. No
compatibility is claimed without tests.

| Integration | Status | Evidence |
|-------------|--------|----------|
| Generic Python SDK (custom agents) | **Implemented, tested** | `sdk/tests` (31), `backend/tests/test_sdk_e2e.py`, `examples/simple_agent.py`, `scripts/run_demo.py` |
| JSON Lines log adapter (`FileTransport` + `flight-recorder-import`) | **Implemented, tested** | `sdk/tests/test_recorder.py` (file transport and import round trip) |
| Push API for any language (HTTP + JSON) | **Implemented, tested** | `backend/tests/test_api.py` |
| OpenTelemetry trace context (`traceparent` propagation) | Implemented in SDK, IDs compatible | Ids use W3C sizes (32-hex trace, 16-hex span). No OTLP exporter or receiver yet. |
| LangGraph | **Not implemented** | Design notes below |
| Hermes | **Bridge shipped** | [`connectors/hermes_bridge.py`](../connectors/hermes_bridge.py) polls chat + optional local Hermes HTTP; register via `/api/registry` with `runtime: hermes`. Inspect your Hermes hooks and set `HERMES_CHAT_URL`. |
| AutoGen, CrewAI | **Not implemented** | |
| MCP-based workflows | **Not implemented** | Design notes below |

## Custom Python agents

Use the SDK directly; see `docs/sdk.md`. This is the supported path for every
framework today. Wrap your tool and model functions with `@recorder.traced_tool()`
/ `@recorder.traced_model()`, or with context managers.

## JSON Lines log adapter

This adapter suits agents that must not make network calls, run in sandboxes,
or already write structured logs.

```python
from flight_recorder import Recorder, FileTransport
rec = Recorder(transport=FileTransport("agent-events.jsonl"), agent_id="sandboxed-agent")
```

Import later, from a machine that can reach the backend:

```powershell
$env:AFR_API_KEY = "<write key>"     # read from env, never a CLI argument
flight-recorder-import agent-events.jsonl --endpoint http://127.0.0.1:8000
```

Each line must be one schema-1.x event (see `docs/event-schema.md`). An external
system can write this format directly. The server validates and redacts each
line; invalid lines are reported and skipped. Re-importing is safe because
ingestion is idempotent on `event_id`.

## Planned adapters: design constraints

Every adapter must:

1. Use only **documented** framework hooks, such as callbacks, event streams,
   or tracing interfaces. It must not patch framework internals.
2. Map lifecycle hooks to existing event types. Anything that cannot be mapped
   is listed as unsupported, not approximated.
3. Keep the SDK's defaults: no prompts, arguments, or responses unless the
   operator opts in.
4. Leave the framework's security controls and approval gates unchanged.
   Approval events are recorded as observations only.
5. Ship with tests against a pinned framework version, covering nesting,
   errors, and retries, before it is listed as supported here.

### LangGraph (proposed first adapter)

LangGraph and LangChain expose a callback interface (`BaseCallbackHandler`)
with hooks such as `on_chain_start/end/error`, `on_tool_start/end/error`, and
`on_llm_start/end/error`. The proposed mapping is: chain/node → TASK_*,
tool → TOOL_CALL_*, LLM → MODEL_CALL_* (with token usage when the provider
reports it), and checkpointer writes → CHECKPOINT_CREATED (metadata only).
This mapping is **unverified**; it must be checked against the installed
LangGraph version's documentation and tested before release.

### Hermes

Crown Counsel ships a **VPS bridge** that does not patch Hermes internals:

1. Register the agent: `runtime: hermes` via `/api/registry/agents`.
2. Run [`connectors/hermes_bridge.py`](../connectors/hermes_bridge.py) with
   `AFR_ENDPOINT`, `AFR_API_KEY` (write), `AFR_AGENT_ID`.
3. Set `HERMES_CHAT_URL` to a local Hermes chat/webhook if available; otherwise
   the bridge returns stub replies so you can verify HQ ↔ agent wiring.
4. For telemetry, wrap Hermes tool/model calls with the Flight Recorder SDK, or
   emit heartbeats from the bridge (included). JSONL import remains available.

Do not patch Hermes internals or weaken its approval gates. See
[crown-counsel.md](crown-counsel.md).

### MCP-based workflows

MCP tool invocations map naturally to TOOL_CALL_* events, using the MCP tool
name as `tool_name`. A client-side wrapper around the MCP session's tool-call
method is the least invasive approach. Tool arguments and results stay out of
events by default.

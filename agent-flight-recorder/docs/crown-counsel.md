# Crown Counsel (Agent HQ)

Crown Counsel evolves the Agent Flight Recorder into a single place to **see**,
**talk to**, and (later) **orchestrate** your agents.

## What was added

| Capability | API / UI |
|------------|----------|
| Agent registry | `GET/POST/PATCH/DELETE /api/registry/agents`, page `/registry` |
| Live Floor | `GET /api/registry/floor`, home page `/` |
| Unified Inbox | `POST /api/chat/send`, threads/messages, page `/inbox` |
| Agent poll / reply | `GET /api/chat/agent/pending`, `POST /api/chat/agent/reply` |
| Orchestration fields | `parent_agent_id`, `parent_run_id`, `orchestration_id`, `role` on runs |
| Connectors | [`connectors/`](../connectors/) — Hermes, VPS worker, Cursor stub |

Ops pages (runs, errors, costs, replay) remain under **Ops overview** and the
rest of the nav. Telemetry is still event-sourced and redacted by default; chat
bodies live in `chat_messages`, not in unredacted event payloads.

## API key scopes

| Scope | Use |
|-------|-----|
| `read` | Dashboard, Floor, Inbox read |
| `chat` | Send messages from HQ (`admin` also allowed) |
| `write` | Agents: events, poll pending, post replies |
| `admin` | Register/update agents, pricing, etc. |

```bash
afr-admin create-key --name dashboard --scopes read,chat,admin
afr-admin create-key --name agents    --scopes write
```

## Wire Hermes on a VPS

1. Deploy Crown Counsel (API + built frontend) behind TLS.
2. Register the agent (`runtime: hermes`).
3. Run [`connectors/hermes_bridge.py`](../connectors/hermes_bridge.py) next to Hermes:

```bash
export AFR_ENDPOINT=https://your-host
export AFR_API_KEY=afr_…   # write
export AFR_AGENT_ID=hermes-vps
export HERMES_CHAT_URL=http://127.0.0.1:PORT/chat   # if Hermes exposes one
python connectors/hermes_bridge.py
```

If Hermes has no HTTP chat yet, leave `HERMES_CHAT_URL` unset to verify the
poll/reply loop with stub replies, then point it at your Hermes hook.

## More agents

* **VPS:** [`connectors/vps_agent_worker.py`](../connectors/vps_agent_worker.py) + Flight Recorder SDK for telemetry.
* **Cursor:** register `runtime: cursor`, run [`connectors/cursor_bridge_stub.py`](../connectors/cursor_bridge_stub.py). Chat is limited until a stable Cursor remote API is wired; messages are queued locally.

## Orchestration

See [orchestration.md](orchestration.md).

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

## Your own setup

Someone else can clone this repo and run it against their own agents, domain,
and database. The repository is the program. A deployment is whatever that
person creates locally and does not commit.

Copy [`../.env.example`](../.env.example) to `.env` and set a database password.
Create keys after migrate, in that database:

```bash
afr-admin create-key --name dashboard --scopes read,chat,admin
afr-admin create-key --name agents    --scopes write
# After the agent is registered, mint a write key bound to that agent_id.
# Inbox poll and reply accept only this key for that agent.
afr-admin create-key --name hermes-vps --scopes write --agent-id hermes-vps
```

| Keep out of git | Why |
|-----------------|-----|
| `.env` | Database password and any host-specific settings |
| API keys | Printed once. Only a hash is stored, in that person's database |
| `.data/` | Local Postgres, including their agents and chat |
| `frontend/dist/` | A production build can be pointed at one hostname |
| `.cursor-counsel-queue.jsonl` | Local Cursor connector queue |

[`.gitignore`](../.gitignore) already excludes those. `.env.example` is the file
that belongs in git.

Serve the page and the API from the same origin (the API process, or a TLS
reverse proxy in front of it). Leave `AFR_CORS_ORIGINS` empty in that case.
Set it only when a browser on a different site must call the API.

## Authentication

The browser API key is the login. It does not need to be replaced for other
people to run their own copy.

Each deployment has its own keys. The dashboard key is a password for the
person operating that copy. They paste it into the page. The browser keeps it
in `sessionStorage` for that tab only. Write keys are separate secrets, with
only the `write` scope, and each one stays on the machine that runs that agent.
They are never pasted into the browser.

A shared write key with no `--agent-id` can still submit telemetry. It cannot
poll another agent's queue or post a reply under that agent's name. Each agent
host holds the write key minted for its own `agent_id`.

That split is what makes the source safe to share:

* Cloning the repo does not open anyone's Floor, Inbox, or agents.
* A dashboard key from one deployment is useless against another deployment.
* A public hostname is fine. The page still asks for the key. `/health` and
  `/ready` stay open and return no data.

User accounts are the wrong next step while one person runs one deployment.
Add them only when several people must share one server and be revoked
independently. Until then, revoke a leaked dashboard key with
`afr-admin revoke-key` and create a new one. Everyone who held the old key
loses access together, which matches a single operator.

## API key scopes

| Scope | Use |
|-------|-----|
| `read` | Dashboard, Floor, Inbox read |
| `chat` | Send messages from HQ (`admin` also allowed) |
| `write` | Agents: events. Poll and reply only when the key is bound with `--agent-id`. Not for the browser |
| `admin` | Register/update agents, pricing, etc. |

```bash
afr-admin create-key --name dashboard --scopes read,chat,admin
afr-admin create-key --name agents    --scopes write
# After the agent is registered, mint a write key bound to that agent_id.
# Inbox poll and reply accept only this key for that agent.
afr-admin create-key --name hermes-vps --scopes write --agent-id hermes-vps
```

## Wire Hermes on a VPS

1. Deploy Crown Counsel (API + built frontend) behind TLS.
2. Register the agent (`runtime: hermes`).
3. Run [`connectors/hermes_bridge.py`](../connectors/hermes_bridge.py) next to Hermes:

```bash
export AFR_ENDPOINT=https://your-host
export AFR_API_KEY=afr_…   # write key created with --agent-id hermes-vps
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

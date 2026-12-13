# Security Model

The flight recorder is an **observability** system. It records what agents
report. It never executes captured tool calls, never re-runs model calls,
never restores checkpoints, and never acts as an authorization authority.

## Threat model (summary)

| Threat | Mitigation |
|---|---|
| Secrets leak into telemetry (API keys in errors, prompts, tool args) | SDK captures no payloads by default; SDK + server redaction pipelines (key- and pattern-based); error messages truncated. |
| Unauthenticated ingestion / data poisoning | Write-scoped API keys required for ingestion; read-scoped keys for dashboard/API; admin scope for config. |
| One write key impersonates another agent on the inbox | `GET /api/chat/agent/pending` and `POST /api/chat/agent/reply` act only as the registered agent stored on that key (`afr-admin create-key --agent-id`). An unbound key, or a request whose `agent_id` differs from the key, is rejected and does not acknowledge the queue. |
| Stolen database dump reveals keys | API keys stored as SHA-256 hashes of 256-bit random secrets (salting unnecessary for high-entropy keys); only an 8-char prefix is stored in clear for identification. |
| Abuse / resource exhaustion | Request body limit, batch size limit, metadata size/depth limits, per-key token-bucket rate limits, bounded queries and pagination, bounded SSE queues. |
| Stored XSS / prompt injection via recorded content | All recorded content treated as untrusted data; React escapes text by default; no `dangerouslySetInnerHTML`; strict CSP (`default-src 'self'`); metadata rendered as text JSON. Recorded content is never sent to an LLM. |
| Dashboard used to bypass agent approvals | No endpoint changes approval state. Approval records are informational only. |
| Exposure to the internet | Backend binds `127.0.0.1` by default; Compose publishes on `127.0.0.1` only. A public hostname needs a TLS reverse proxy in front. The dashboard still requires an API key. |
| Log leakage | Structured logs never include request bodies, headers, or API keys; only key prefix/ids. |
| Unbounded retention | `AFR_RETENTION_DAYS` (default 30) enforced by background job. |
| Admin changes unnoticed | Admin actions (key create/revoke, pricing, suppressions) written to `audit_log`. |
| Untrusted checkpoint data | Only checkpoint *metadata* is accepted; the server has no deserialization path. |

## Scopes

| Scope | Allows |
|---|---|
| `write` | `POST /api/events` and `POST /api/events/batch`. Agent chat poll and reply only when the key was created with `--agent-id` for that registered agent. The key stays on that agent's host, not in the browser. |
| `read` | All `GET /api/*` dashboard/query endpoints and `/api/stream` |
| `chat` | Send Inbox messages (`admin` may also send) |
| `admin` | Registry changes, pricing, suppressions, audit log read (implies nothing else; give keys multiple scopes explicitly) |

Keys are created with the CLI (`afr-admin create-key`), which prints the secret
once. Only a SHA-256 hash is stored. `/health` and `/ready` are unauthenticated
and reveal no data.

Other people run their own deployment. They copy `.env.example` to `.env`,
choose their own database password, and create their own keys. Those files and
keys are gitignored. A browser key is the right login for one operator per
deployment: it is a password for that copy of Crown Counsel, not a credential
shipped with the source. User accounts are only needed when several people
share one server and must be revoked separately. See
[crown-counsel.md](crown-counsel.md).

## Captured by default (SDK)

* Identifiers (agent, session, run, trace, span, producer), event type, status,
  timestamps, sequence numbers, durations.
* Span names you pass (task names, tool names, model names, provider).
* Exception **class name** and a redacted, truncated (500 chars) exception message.
* Token counts you report; retry attempt numbers; approval ids and the action
  *description* you pass; checkpoint references/hashes you pass.
* Metadata you explicitly attach (redacted).

## Never captured by default

* Environment variables, API keys, authentication headers, cookies.
* Full prompts, full model responses, tool arguments, tool results.
* File contents, stack-local variables.
* Tracebacks (opt-in: `capture_tracebacks=True`, still redacted).

Payload capture (`capture_payloads=True`) is opt-in and still redacted and
size-limited.

## Redaction

Both the SDK (`flight_recorder.redaction`) and the server
(`app.redaction`) apply:

* **Key-based** (fail closed): values under keys whose name contains a
  sensitive segment — `password`, `secret`, `token(s)`, `auth`,
  `authorization`, `cookie`, `credential(s)`, `api_key`/`apiKey`,
  `private_key`, `access_key`, `session_key`, `client_secret`, `jwt`,
  `bearer`, `signature`, `passphrase` (snake_case, kebab-case and camelCase
  are all handled) — become `"[REDACTED]"`, including nested objects and lists.
  The single exception: **numeric** values under token-*count* keys
  (`input_tokens`, `totalTokenCount`, `max_tokens`…) are kept because they are
  usage counters. A string or object under the same key is still redacted.
* **Pattern-based** on strings: bearer tokens, `sk-…`/`sk-ant-…` style keys,
  AWS access key ids, GitHub tokens (`ghp_`, `github_pat_`…), Slack tokens,
  JWTs, PEM private key blocks, `password=…`/`token=…` assignments, and
  URL credentials (`scheme://user:pass@`).

Redaction is best-effort: it cannot recognise every secret or personal datum.
Do not opt in to payload capture for workloads handling regulated data without
reviewing the pipeline and adding custom redactors.

## Known limitations

* No built-in TLS; put a reverse proxy in front for any non-localhost use.
  The proxy should serve the dashboard and the API on one origin so the
  browser key is not sent cross-origin. Leave `AFR_CORS_ORIGINS` empty then.
* No user accounts/SSO. API keys are the login, one set per deployment.
  The dashboard key (`read`, plus `chat` and `admin` for the operator) is held
  in `sessionStorage` and cleared when the tab closes. An XSS bug could read
  it, which the CSP mitigates but cannot rule out. The `write` key must not
  be the key pasted into the browser.
* Rate limiting is in-process (single worker deployment).
* Event loss is possible by design (bounded SDK buffer) — see `docs/sdk.md`.

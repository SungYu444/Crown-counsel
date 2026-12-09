# Implementation Plan

Guiding rule: a fully working, verified MVP beats a large partially working
system. Each phase ends with: run the app, run tests, verify behavior, update
`docs/progress.md`.

| Order | Phase | Deliverable | Verification |
|---|---|---|---|
| 0 | Inspection & design | `docs/architecture.md`, `event-schema.md`, `security-model.md`, ADRs | Review |
| 1 | Foundation | FastAPI app, config validation, JSON logging, error handling, `/health`, `/ready`, Alembic, embedded Postgres dev script | pytest + manual curl |
| 2 | Event schema & ingestion | Pydantic schema, registry, idempotent single/batch ingestion, limits, auth | pytest against real Postgres |
| 3 | SDK | Recorder, contexts, decorators, async, batching, redaction, sampling, failure isolation | pytest incl. backend-down tests |
| 4 | Reconstruction | Ordered events + span tree, gaps, open spans, status derivation | unit tests on edge cases |
| 6 | Failure detection | 10 rules with evidence, thresholds, suppressions, background job | unit + integration tests |
| 7 | Cost accounting | Pricing registry with effective dates, cost aggregates | unit + API tests |
| 8/11 | Approvals & checkpoints | Derived approval state, checkpoint listing | unit + API tests |
| 9/10 | Search & replay | Filtered search API, replay ordering API + UI player | API + Vitest + Playwright |
| 5 | Dashboard | All pages, SSE live updates | Vitest + Playwright |
| 13 | Security hardening | Scopes, hashing, rate limit, CSP, audit log, retention | tests |
| 15 | Demo agents | 5 labelled synthetic scenarios + populate script | run script, view dashboard |
| 14 | Performance | Load test script, measured numbers | recorded in `docs/performance.md` |
| 12 | Integrations | JSONL log adapter; LangGraph adapter only if it can be tested for real | tests |
| 17 | Docs | README with real screenshots, all docs | review |

Deferred (not in MVP): RAG question answering, WebSockets, Redis,
Prometheus/Grafana, OTel collector export, multi-worker SSE fan-out, resume
support.

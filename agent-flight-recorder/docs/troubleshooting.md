# Troubleshooting

## The backend will not start

| Symptom | Cause and fix |
|---------|---------------|
| `ValidationError ... database_url` | `AFR_DATABASE_URL` is missing or not a PostgreSQL URL. Use `postgresql+psycopg://...`. |
| `AFR_FRONTEND_DIST=... has no index.html` | Build the dashboard first (`cd frontend; npm run build`) or unset the variable. |
| `/ready` returns 503 `not_ready` | The database is unreachable or migrations have not run. Run `cd backend; alembic upgrade head`. |
| `npm : ... running scripts is disabled` (Windows) | PowerShell execution policy blocks `npm.ps1`. Use `npm.cmd` / `npx.cmd`. |
| Port already in use | Another process is on 8000. Use `--port`. Keep the `--host 127.0.0.1` binding. |

## Development PostgreSQL (`scripts/dev_postgres.py`)

* The script starts an embedded PostgreSQL 16 (`pgserver`) in `.data/pg` and
  prints its URL. **The port can change** each time the script starts the
  server. If you restart PostgreSQL, set `AFR_DATABASE_URL` again from the
  script output and restart the backend.
* To stop and start it without changing the port:
  ```powershell
  $pg = ".venv\Lib\site-packages\pgserver\pginstall\bin\pg_ctl.exe"
  & $pg stop -D .data\pg -m fast
  & $pg start -D .data\pg -l .data\pg-restart.log -o "-h 127.0.0.1 -p <port>"
  ```
  Do not pipe `pg_ctl start` output (for example `| Out-Null`). On Windows the
  server inherits the pipe and the command never returns.
* The backend test suite uses its own throwaway cluster in the OS temp
  directory. If you set `AFR_TEST_DATABASE_URL`, the database name must contain
  `test`, because the suite drops the `public` schema.

## Agents emit events but nothing appears

1. Check `recorder.stats()`:
   * `dropped_send_failed > 0`: the backend was unreachable for longer than the
     retry budget. Check the endpoint and `/ready`.
   * `rejected_by_server > 0`: the events failed validation. The server's
     response lists the field locations. A common cause is a custom
     `emit(...)` with a missing required field.
   * `runs_sampled_out > 0`: `sample_rate < 1.0`.
   * `sent > 0` but the dashboard is empty: the dashboard filters, or you are
     using a different backend or database.
2. Call `recorder.shutdown()` (or `flush()`) before exit. Events still in the
   queue are lost on `SIGKILL` or `os._exit`.
3. HTTP 401 or 403 means a wrong key or scope. Agents need `write`; the
   dashboard needs `read`.
4. HTTP 429 means the rate limit was hit (50 req/s per key, burst 200 by
   default). Increase `batch_size` on the SDK or raise
   `AFR_RATE_LIMIT_PER_SECOND`.

## A run shows `unknown` or `interrupted`

This is intentional. Statuses are derived from evidence only:

* `unknown` means no terminal event, and no activity for
  `AFR_RUN_STALE_AFTER_S`. The agent may still be working (for example, one
  long tool call without heartbeats) or may have died. The recorder does not
  guess. Enable `heartbeat_interval_s` in the SDK to tell these apart.
* `interrupted` means there was positive evidence. For example, the same agent
  started again (a new `AGENT_STARTED` from a different producer) while this
  run was open. The evidence event id is shown on the run page.

## Runs show ordering gaps or anomalies

* **Gaps** are missing `sequence_number`s from one producer: events were lost
  or are still in flight. The UI shows them rather than hiding them.
* **Missing parent** means a span references a parent that never arrived. It is
  attached to the run root and flagged.
* **Multi-producer** means events came from more than one process. Ordering
  across producers is heuristic (by timestamp) and labeled as such.

## Costs show "unpriced" or "unknown usage"

* **Unpriced**: no pricing entry exists for `(provider, model)` at the time of
  the call. Load prices with `afr-admin load-pricing prices.yaml` or
  `POST /api/admin/pricing`. Existing events are recomputed.
* **Unknown usage**: the model call carried no token counts. The recorder never
  invents counts.
* All costs are **estimates**. Compare them with your provider's invoice.

## The dashboard does not update live

The dashboard uses `fetch()` streaming on `/api/stream`. Check:

* proxies that buffer responses. Disable buffering for `/api/stream`;
  the response already sends `X-Accel-Buffering: no`.
* the limit of `AFR_SSE_MAX_CLIENTS` concurrent streams. Further streams get
  503 `too_many_streams`.

## Removing demo or load-test data

The demo and load-test scripts mark runs with `is_demo` (events carry
`metadata.demo = true`), and their agent ids start with `demo-`. Filter them
out with `include_demo=false` on `/api/runs`. To delete them:

```sql
DELETE FROM detections WHERE run_id IN (SELECT run_id FROM runs WHERE is_demo);
DELETE FROM events WHERE run_id IN (SELECT run_id FROM runs WHERE is_demo)
                      OR (metadata->>'demo') = 'true';
DELETE FROM runs WHERE is_demo;
```

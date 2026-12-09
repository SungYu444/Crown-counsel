"""Load and resilience test for a running Flight Recorder backend.

Measures real numbers on *your* machine; nothing here is a published benchmark.
All generated data is synthetic and labelled demo (agent ids ``demo-load-*``,
``metadata.demo = true``).

    $env:AFR_API_KEY  = "<write key>"
    $env:AFR_READ_KEY = "<read key>"
    python scripts/load_test.py --endpoint http://127.0.0.1:8000 [--scale 1.0] [--json out.json]

Scenarios: burst ingestion (batched, concurrent), concurrent SDK agents, one
large trace (ingest + reconstruction latency), duplicate re-delivery,
out-of-order delivery. ``--db-interrupt`` additionally stops PostgreSQL for a
few seconds (dev pgserver cluster only) while an SDK agent keeps emitting.

Note: the default rate limit (AFR_RATE_LIMIT_PER_SECOND=50 requests/s per key)
applies; HTTP 429 responses are counted and reported, not hidden.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import secrets
import statistics
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]


def pct(xs: list[float], p: float) -> float:
    if not xs:
        return float("nan")
    xs = sorted(xs)
    k = min(len(xs) - 1, max(0, round(p / 100 * (len(xs) - 1))))
    return round(xs[k], 2)


def make_run(n: int, *, agent: str) -> list[dict[str, Any]]:
    """Synthetic run of exactly ``n`` events: RUN_STARTED, nested tool calls, RUN_COMPLETED."""
    run_id = f"run-load-{uuid.uuid4()}"
    trace = secrets.token_hex(16)
    root = secrets.token_hex(8)
    producer = str(uuid.uuid4())
    t0 = datetime.now(timezone.utc)
    seq = 0
    out: list[dict[str, Any]] = []

    def ev(etype: str, status: str, span: str, parent: str | None, **kw: Any) -> None:
        nonlocal seq
        out.append({"event_id": str(uuid.uuid4()), "schema_version": "1.0", "producer_id": producer,
                    "agent_id": agent, "session_id": f"demo-load-{agent}", "run_id": run_id,
                    "trace_id": trace, "span_id": span, "parent_span_id": parent,
                    "event_type": etype, "timestamp": (t0 + timedelta(milliseconds=seq)).isoformat(),
                    "sequence_number": seq, "status": status, "metadata": {"demo": True}, **kw})
        seq += 1

    ev("RUN_STARTED", "started", root, None, name="load run")
    while len(out) + 4 <= n - 1:  # task > tool call, fully closed
        task, span = secrets.token_hex(8), secrets.token_hex(8)
        ev("TASK_STARTED", "started", task, root, name="task")
        ev("TOOL_CALL_STARTED", "started", span, task, tool_name="load_tool")
        ev("TOOL_CALL_COMPLETED", "succeeded", span, task, tool_name="load_tool", duration_ms=1.0)
        ev("TASK_COMPLETED", "succeeded", task, root, name="task", duration_ms=2.0)
    while len(out) < n - 1:
        ev("HEARTBEAT", "info", root, None)
    ev("RUN_COMPLETED", "succeeded", root, None, name="load run")
    return out


class Client:
    def __init__(self, endpoint: str, write: str, read: str | None) -> None:
        limits = httpx.Limits(max_connections=32, max_keepalive_connections=32)
        self.http = httpx.Client(base_url=endpoint, timeout=60, limits=limits)
        self.w = {"Authorization": f"Bearer {write}"}
        self.r = {"Authorization": f"Bearer {read}"} if read else None
        self.lock = threading.Lock()

    def post_batch(self, events: list[dict[str, Any]], retries: int = 20) -> tuple[int, dict[str, Any], float, int]:
        """Returns (status, body, latency_ms_of_final_attempt, n_429)."""
        n429 = 0
        for _ in range(retries):
            t = time.perf_counter()
            r = self.http.post("/api/events/batch", json={"events": events}, headers=self.w)
            ms = (time.perf_counter() - t) * 1000
            if r.status_code == 429:
                n429 += 1
                time.sleep(float(r.headers.get("Retry-After", "0.2")))
                continue
            return r.status_code, (r.json() if r.content else {}), ms, n429
        return 429, {}, 0.0, n429

    def get(self, path: str, **params: Any) -> tuple[float, Any]:
        assert self.r
        t = time.perf_counter()
        r = self.http.get(path, params=params, headers=self.r)
        r.raise_for_status()
        return (time.perf_counter() - t) * 1000, r.json()


def ingest_many(c: Client, batches: list[list[dict[str, Any]]], conc: int) -> dict[str, Any]:
    lat: list[float] = []
    tot = {"accepted": 0, "duplicates": 0, "conflicts": 0, "rejected": 0, "http_429": 0, "http_errors": 0}

    def one(b: list[dict[str, Any]]) -> None:
        st, body, ms, n429 = c.post_batch(b)
        with c.lock:
            tot["http_429"] += n429
            if st >= 400 and st != 422:
                tot["http_errors"] += 1
                return
            lat.append(ms)
            for k in ("accepted", "duplicates", "conflicts", "rejected"):
                tot[k] += int(body.get(k, 0))

    t = time.perf_counter()
    with ThreadPoolExecutor(conc) as ex:
        list(ex.map(one, batches))
    wall = time.perf_counter() - t
    n = sum(len(b) for b in batches)
    return {"events": n, "batches": len(batches), "concurrency": conc, "wall_s": round(wall, 3),
            "events_per_s": round(n / wall, 1), "batch_latency_ms": {"p50": pct(lat, 50),
            "p95": pct(lat, 95), "p99": pct(lat, 99), "max": round(max(lat), 2) if lat else None},
            **tot}


def chunk(xs: list[Any], n: int) -> list[list[Any]]:
    return [xs[i:i + n] for i in range(0, len(xs), n)]


# --------------------------------------------------------------------------- scenarios

def burst(c: Client, scale: float) -> tuple[dict[str, Any], list[list[dict[str, Any]]]]:
    runs = max(1, int(100 * scale))
    events = [e for _ in range(runs) for e in make_run(200, agent="demo-load-burst")]
    batches = chunk(events, 200)
    return ingest_many(c, batches, conc=8), batches


def duplicates(c: Client, batches: list[list[dict[str, Any]]]) -> dict[str, Any]:
    res = ingest_many(c, batches, conc=8)
    res["all_reported_duplicate"] = res["duplicates"] == res["events"] and res["accepted"] == 0
    return res


def out_of_order(c: Client, scale: float) -> dict[str, Any]:
    ev = make_run(max(100, int(2000 * scale)), agent="demo-load-ooo")
    run_id = ev[0]["run_id"]
    random.Random(42).shuffle(ev)
    res = ingest_many(c, chunk(ev, 100), conc=4)
    if c.r:
        _, tree = c.get(f"/api/runs/{run_id}/tree")
        _, run = c.get(f"/api/runs/{run_id}")
        res["after_reorder"] = {"gaps": len(tree["ordering"]["gaps"]),
                                "span_anomalies": len(tree["anomalies"]),
                                "status": run.get("status"), "ordering_method": tree["ordering"]["method"]}
    return res


def large_trace(c: Client, scale: float) -> dict[str, Any]:
    n = max(500, int(10_000 * scale))
    ev = make_run(n, agent="demo-load-large")
    run_id = ev[0]["run_id"]
    res = ingest_many(c, chunk(ev, 500), conc=2)
    if c.r:
        tree_ms = [c.get(f"/api/runs/{run_id}/tree")[0] for _ in range(5)]
        tl_ms = [c.get(f"/api/runs/{run_id}/timeline", limit=200, offset=n // 2)[0] for _ in range(5)]
        ev_ms = [c.get("/api/events", run_id=run_id, limit=100)[0] for _ in range(5)]
        _, tree = c.get(f"/api/runs/{run_id}/tree")
        res["reconstruction"] = {
            "events_in_run": n, "spans": tree["span_count"], "truncated": tree["ordering"]["truncated"],
            "tree_ms": {"median": round(statistics.median(tree_ms), 1), "max": round(max(tree_ms), 1)},
            "timeline_page_ms": {"median": round(statistics.median(tl_ms), 1)},
            "event_search_page_ms": {"median": round(statistics.median(ev_ms), 1)},
        }
    return res


def sdk_agents(endpoint: str, key: str, scale: float) -> dict[str, Any]:
    sys.path.insert(0, str(ROOT / "sdk"))
    from flight_recorder import Recorder

    agents, runs, tools = 10, max(1, int(20 * scale)), 10
    stats: list[dict[str, int]] = []
    lock = threading.Lock()

    def agent(i: int) -> None:
        rec = Recorder(endpoint, key, agent_id=f"demo-load-agent-{i}", demo=True,
                       register_atexit=False)
        for _ in range(runs):
            with rec.run(task="load"):
                for _ in range(tools):
                    with rec.tool_call("noop"):
                        pass
        rec.shutdown(30)
        with lock:
            stats.append(rec.stats())

    t = time.perf_counter()
    th = [threading.Thread(target=agent, args=(i,)) for i in range(agents)]
    for x in th:
        x.start()
    for x in th:
        x.join()
    wall = time.perf_counter() - t
    agg: dict[str, int] = {}
    for s in stats:
        for k, v in s.items():
            agg[k] = agg.get(k, 0) + v
    return {"agents": agents, "runs_per_agent": runs, "tool_calls_per_run": tools,
            "wall_s": round(wall, 3), "sdk_stats": agg}


def db_interrupt(endpoint: str, key: str, read: str | None, outage_s: float) -> dict[str, Any]:
    """Stop the dev PostgreSQL cluster while an SDK agent emits; restart; verify."""
    import pgserver  # dev-only dependency
    bin_dir = Path(pgserver.__file__).parent / "pginstall" / "bin"
    data = Path(os.environ.get("AFR_PGDATA", ROOT / ".data" / "pg"))
    opts = (data / "postmaster.opts").read_text().split()
    port = opts[opts.index('"-p"') + 1].strip('"')
    pg_ctl = str(bin_dir / "pg_ctl")
    sys.path.insert(0, str(ROOT / "sdk"))
    from flight_recorder import Recorder

    rec = Recorder(endpoint, key, agent_id="demo-load-dbdown", demo=True, register_atexit=False,
                   max_retries=8, flush_interval_s=0.2)
    http = httpx.Client(base_url=endpoint, timeout=10)
    ready: list[tuple[float, int]] = []
    emitted = 0
    run_id = ""
    t0 = time.perf_counter()
    down = up = 0.0
    is_down = False

    def start_pg() -> None:
        # DEVNULL, not capture_output: postgres inherits pipe handles on Windows and
        # subprocess.run would wait forever for EOF.
        subprocess.run([pg_ctl, "start", "-D", str(data), "-w", "-l",
                        str(data.parent / "pg-restart.log"), "-o", f"-h 127.0.0.1 -p {port}"],
                       check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)

    try:
        with rec.run(task="db outage") as run:
            run_id = run.run_id or ""
            for i in range(30):
                with rec.tool_call("work"):
                    pass
                emitted += 2
                if i == 5:
                    subprocess.run([pg_ctl, "stop", "-D", str(data), "-m", "fast", "-w"],
                                   check=True, capture_output=True)
                    down, is_down = time.perf_counter(), True
                if i == 5 + int(outage_s / 0.2):
                    start_pg()
                    up, is_down = time.perf_counter(), False
                r = http.get("/ready")
                ready.append((round(time.perf_counter() - t0, 2), r.status_code))
                time.sleep(0.2)
    finally:
        if is_down:  # never leave the dev database stopped
            start_pg()
    emitted += 4  # RUN/TASK start+end
    flushed = rec.shutdown(30)
    stats = rec.stats()
    result: dict[str, Any] = {"outage_s": round(up - down, 2), "events_emitted_in_run": emitted,
                              "sdk_flushed_cleanly": flushed, "sdk_stats": stats,
                              "ready_status_codes_seen": sorted({c for _, c in ready})}
    if read:
        r = http.get(f"/api/runs/{run_id}", headers={"Authorization": f"Bearer {read}"})
        if r.status_code == 200:
            body = r.json()
            result["persisted_events_in_run"] = body.get("event_count")
            result["run_status"] = body.get("status")
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--endpoint", default=os.environ.get("AFR_ENDPOINT", "http://127.0.0.1:8000"))
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--db-interrupt", action="store_true")
    ap.add_argument("--db-interrupt-only", action="store_true")
    ap.add_argument("--outage-s", type=float, default=4.0)
    ap.add_argument("--json")
    a = ap.parse_args()
    key, read = os.environ.get("AFR_API_KEY"), os.environ.get("AFR_READ_KEY")
    if not key:
        print("Set AFR_API_KEY (write scope); AFR_READ_KEY enables read checks.", file=sys.stderr)
        return 2
    c = Client(a.endpoint, key, read)
    results: dict[str, Any] = {"endpoint": a.endpoint, "scale": a.scale,
                               "started_at": datetime.now(timezone.utc).isoformat()}
    if not a.db_interrupt_only:
        print("burst ...", flush=True)
        results["burst"], batches = burst(c, a.scale)
        print(json.dumps(results["burst"]), flush=True)
        print("duplicates ...", flush=True)
        results["duplicates"] = duplicates(c, batches)
        print(json.dumps(results["duplicates"]), flush=True)
        print("out-of-order ...", flush=True)
        results["out_of_order"] = out_of_order(c, a.scale)
        print(json.dumps(results["out_of_order"]), flush=True)
        print("large trace ...", flush=True)
        results["large_trace"] = large_trace(c, a.scale)
        print(json.dumps(results["large_trace"]), flush=True)
        print("concurrent SDK agents ...", flush=True)
        results["sdk_agents"] = sdk_agents(a.endpoint, key, a.scale)
        print(json.dumps(results["sdk_agents"]), flush=True)
    if a.db_interrupt or a.db_interrupt_only:
        print("database interruption ...", flush=True)
        results["db_interrupt"] = db_interrupt(a.endpoint, key, read, a.outage_s)
        print(json.dumps(results["db_interrupt"]), flush=True)
    if a.json:
        Path(a.json).write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

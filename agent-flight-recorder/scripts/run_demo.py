"""Populate the dashboard with SYNTHETIC demonstration runs.

Everything emitted here is labelled ``demo``: agent ids start with ``demo-``
and every event carries ``metadata.demo = true`` (``Recorder(demo=True)``), so
the dashboard shows a DEMO badge and can hide it ("Include demo data").
No real tools, models, or external services are called.

Usage (from the repository root, with the backend running):

    set AFR_API_KEY=<write key>            (PowerShell: $env:AFR_API_KEY = "...")
    python scripts/run_demo.py --endpoint http://127.0.0.1:8000

Optional: AFR_ADMIN_KEY=<admin key> uploads examples/demo_pricing.yaml so that
demo model calls get (synthetic) cost estimates. AFR_READ_KEY=<read key> runs
the detection rules immediately instead of waiting for the periodic job.
Keys are read from the environment only, never from argv.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

from flight_recorder import Recorder

ROOT = Path(__file__).resolve().parents[1]


class DemoToolError(Exception):
    """Synthetic failure raised by fake demo tools."""


class AuthenticationError(Exception):
    """Synthetic 401 raised by the fake demo API."""


def recorder(endpoint: str, key: str, agent: str, register_atexit: bool = True) -> Recorder:
    return Recorder(endpoint, key, agent_id=agent, demo=True, flush_interval_s=0.2,
                    session_id=f"demo-session-{uuid.uuid4().hex[:8]}",
                    register_atexit=register_atexit)


def model(rec: Recorder, name: str, inp: int, out: int, cached: int | None = None) -> None:
    with rec.model_call(name, provider="demo") as m:
        time.sleep(random.uniform(0.02, 0.06))
        m.set_usage(input_tokens=inp, output_tokens=out, cached_tokens=cached)


# --------------------------------------------------------------------------- scenarios

def scenario_success(endpoint: str, key: str) -> str:
    """1. Successful research workflow with nested tasks, tools, models, checkpoint."""
    with recorder(endpoint, key, "demo-research-agent") as rec:
        with rec.run(task="Investigate repository", name="research: investigate repository") as run:
            with rec.task("plan"):
                model(rec, "demo-model-small", 1200, 300)
            with rec.task("gather evidence"):
                for q in ("TODO", "def main", "import requests"):
                    with rec.tool_call("git_search", metadata={"query_kind": "code"}):
                        time.sleep(random.uniform(0.02, 0.08))
                with rec.tool_call("read_file"):
                    time.sleep(0.03)
                model(rec, "demo-model-large", 4200, 800, cached=1000)
            rec.checkpoint("demo-ckpt-1", storage_ref="file:///demo/checkpoints/1.json",
                           state_version="v1", integrity_hash="sha256:" + "ab" * 32,
                           size_bytes=2048)
            with rec.task("write report"):
                model(rec, "demo-model-large", 5000, 1500)
            return run.run_id or ""


def scenario_tool_failures(endpoint: str, key: str) -> str:
    """2. Repeated identical tool failures with retries and auth errors; run fails."""
    with recorder(endpoint, key, "demo-flaky-agent") as rec:
        try:
            with rec.run(task="Sync issues from tracker", name="flaky: sync issues") as run:
                prev = None
                for attempt in range(1, 7):
                    try:
                        with rec.tool_call("issue_tracker.fetch", attempt=attempt,
                                           retry_of=prev) as t:
                            prev = t
                            time.sleep(0.02)
                            if attempt <= 3:
                                raise AuthenticationError("401 Unauthorized from demo tracker")
                            raise DemoToolError("connection reset by demo tracker")
                    except (AuthenticationError, DemoToolError):
                        rec.retry_scheduled(attempt=attempt + 1, delay_s=0.01 * attempt,
                                            reason="tool failed", tool_name="issue_tracker.fetch",
                                            retry_of=prev)
                        time.sleep(0.01)
                rec.warning("giving up after repeated failures", tool="issue_tracker.fetch")
                raise DemoToolError("issue_tracker.fetch failed 6 times")
        except DemoToolError:
            pass
        return run.run_id or ""


def scenario_crash_child(endpoint: str, key: str) -> None:
    """3a. Runs in a child process: starts work, then the process dies abruptly."""
    rec = recorder(endpoint, key, "demo-crashy-agent")
    run = rec.run(task="Long migration", name="crashy: long migration")
    run.__enter__()
    with rec.tool_call("db.migrate_batch"):
        time.sleep(0.02)
    rec.checkpoint("demo-ckpt-before-crash", storage_ref="file:///demo/checkpoints/m1.json",
                   state_version="v1")
    tool = rec.tool_call("db.migrate_batch")
    tool.__enter__()  # never exited: the process "crashes" mid tool call
    rec.flush(5)
    print(json.dumps({"run_id": run.run_id}), flush=True)
    os._exit(137)  # simulate SIGKILL: no RUN_FAILED, no AGENT_STOPPED, no cleanup


def scenario_interrupted(endpoint: str, key: str) -> str:
    """3. Interrupted execution: child crashes, the agent restarts and resumes work."""
    out = subprocess.run([sys.executable, __file__, "--endpoint", endpoint,
                          "--only", "crash-child"], capture_output=True, text=True, timeout=60,
                         env=os.environ.copy())
    crashed = json.loads(out.stdout.strip().splitlines()[-1])["run_id"] if out.stdout else ""
    # The restarted agent is a new producer; its AGENT_STARTED is the evidence that
    # the earlier run was interrupted. The recorder does not resume anything itself.
    with recorder(endpoint, key, "demo-crashy-agent") as rec:
        with rec.run(task="Long migration (restarted)", name="crashy: restarted migration",
                     metadata={"restarted_after_run": crashed}):
            with rec.tool_call("db.migrate_batch"):
                time.sleep(0.02)
    return crashed


def scenario_approval(endpoint: str, key: str) -> str:
    """4. Pending human approval (plus granted and expired examples)."""
    with recorder(endpoint, key, "demo-approval-agent") as rec:
        with rec.run(task="Clean up cloud resources", name="approval: cleanup (decided)"):
            rec.approval_requested("demo-appr-granted", action="delete 3 unused demo volumes")
            time.sleep(0.05)
            rec.approval_granted("demo-appr-granted", decided_by="demo-reviewer")
            rec.approval_requested("demo-appr-expired", action="rotate demo credentials")
            time.sleep(0.05)
            rec.approval_denied("demo-appr-expired", reason="expired")
    rec2 = recorder(endpoint, key, "demo-approval-agent", register_atexit=False)
    run = rec2.run(task="Deploy to production", name="approval: waiting for human")
    run.__enter__()
    with rec2.task("prepare release"):
        model(rec2, "demo-model-small", 900, 200)
    rec2.approval_requested("demo-appr-pending", action="deploy demo-service v2 to production")
    rec2.heartbeat(waiting_for="approval")
    # The run is intentionally left open (the agent is "waiting"). It will show as
    # running, then as unknown once no activity is seen for AFR_RUN_STALE_AFTER_S.
    # Flush without shutdown() so no AGENT_STOPPED is emitted.
    rec2.flush(5)
    return run.run_id or ""


def scenario_tokens(endpoint: str, key: str) -> str:
    """5. High and rapidly increasing token usage (accumulating context)."""
    with recorder(endpoint, key, "demo-token-hungry-agent") as rec:
        with rec.run(task="Summarize a long thread", name="tokens: growing context") as run:
            ctx = 2_000
            for step in range(12):
                with rec.task(f"step {step + 1}"):
                    model(rec, "demo-model-large", ctx, 600)
                ctx = int(ctx * 1.45) + 1500
            with rec.model_call("demo-model-unpriced", provider="demo") as m:
                m.set_usage(input_tokens=5000, output_tokens=200, source="estimated")
            with rec.model_call("demo-model-small", provider="demo"):
                pass  # provider reported no usage: counted as unknown/unpriced
            return run.run_id or ""


SCENARIOS = {
    "success": scenario_success,
    "tool-failures": scenario_tool_failures,
    "interrupted": scenario_interrupted,
    "approval": scenario_approval,
    "tokens": scenario_tokens,
}


# --------------------------------------------------------------------------- helpers

def _post(endpoint: str, path: str, key: str, body: object | None = None) -> object:
    req = urllib.request.Request(endpoint.rstrip("/") + path, method="POST",
                                 data=json.dumps(body).encode() if body is not None else b"",
                                 headers={"Authorization": f"Bearer {key}",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 - local endpoint
        return json.loads(r.read() or b"{}")


def load_demo_pricing(endpoint: str, admin_key: str) -> None:
    import yaml  # available in the backend environment
    data = yaml.safe_load((ROOT / "examples" / "demo_pricing.yaml").read_text(encoding="utf-8"))
    res = _post(endpoint, "/api/admin/pricing", admin_key, {"prices": data["prices"]})
    print(f"demo pricing loaded: {res}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--endpoint", default=os.environ.get("AFR_ENDPOINT", "http://127.0.0.1:8000"))
    ap.add_argument("--only", choices=[*SCENARIOS, "crash-child"])
    args = ap.parse_args(argv)
    key = os.environ.get("AFR_API_KEY")
    if not key:
        print("Set AFR_API_KEY to a key with the write scope.", file=sys.stderr)
        return 2
    if args.only == "crash-child":
        scenario_crash_child(args.endpoint, key)
        return 0
    if admin := os.environ.get("AFR_ADMIN_KEY"):
        load_demo_pricing(args.endpoint, admin)
    runs: dict[str, str] = {}
    for name, fn in SCENARIOS.items():
        if args.only and name != args.only:
            continue
        runs[name] = fn(args.endpoint, key)
        print(f"[demo] {name:<14} run_id={runs[name]}")
    if read := os.environ.get("AFR_READ_KEY"):
        time.sleep(0.5)
        for name, rid in runs.items():
            if rid:
                res = _post(args.endpoint, f"/api/runs/{rid}/analyze", read)
                print(f"[demo] analyzed {name}: {res}")
    print("Demo data is synthetic and labelled 'demo' in the dashboard.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

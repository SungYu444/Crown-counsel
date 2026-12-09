"""End-to-end: real SDK -> real HTTP server (uvicorn subprocess) -> PostgreSQL.

Includes a backend restart while the agent keeps running.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("flight_recorder")
from flight_recorder import Recorder  # noqa: E402

BACKEND = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self, port: int):
        self.port = port
        self.proc: subprocess.Popen | None = None

    def start(self):
        env = dict(os.environ)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(self.port), "--log-level", "warning"],
            cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/ready", timeout=1)
                return
            except Exception:
                time.sleep(0.2)
        self.stop()
        raise RuntimeError("server did not start")

    def stop(self):
        if self.proc:
            self.proc.terminate()
            self.proc.wait(10)
            self.proc = None


@pytest.fixture()
def server(db):
    s = Server(_free_port())
    s.start()
    yield s
    s.stop()


def _get(client, path, key):
    return client.get(path, headers={"Authorization": f"Bearer {key}"}).json()


def test_sdk_to_backend_full_run(server, client, keys):
    rec = Recorder(endpoint=f"http://127.0.0.1:{server.port}", api_key=keys["write"],
                   flush_interval_s=0.05, register_atexit=False)
    with pytest.raises(ConnectionError):
        with rec.run(agent="e2e-agent", task="Investigate repository", run_id="e2e-run"):
            with rec.tool_call("git_search"):
                pass
            with rec.model_call("demo-small", provider="demo") as m:
                m.set_usage(input_tokens=100, output_tokens=20)
            for attempt in (1, 2, 3):
                with pytest.raises(ConnectionError), rec.tool_call("fetch", attempt=attempt):
                    raise ConnectionError("refused password=hunter2")
            raise ConnectionError("giving up")
    assert rec.shutdown(10)
    st = rec.stats()
    assert st["dropped_send_failed"] == 0 and st["rejected_by_server"] == 0
    run = _get(client, "/api/runs/e2e-run", keys["read"])
    assert run["status"] == "failed" and run["tool_call_count"] == 4
    tree = _get(client, "/api/runs/e2e-run/tree", keys["read"])
    task = tree["roots"][0]["children"][0]
    assert [c.get("tool_name") or c.get("model_name") for c in task["children"]] == \
        ["git_search", "demo-small", "fetch", "fetch", "fetch"]
    assert not tree["ordering"]["gaps"]
    errs = _get(client, "/api/events?run_id=e2e-run&event_type=TOOL_CALL_FAILED", keys["read"])
    assert all("hunter2" not in (e["error_message"] or "") for e in errs["items"])
    client.post("/api/runs/e2e-run/analyze", headers={"Authorization": f"Bearer {keys['read']}"})
    dets = _get(client, "/api/detections?run_id=e2e-run", keys["read"])["items"]
    assert any(d["rule_id"] == "repeated_tool_failure" for d in dets)


def test_backend_restart_during_run(server, client, keys):
    rec = Recorder(endpoint=f"http://127.0.0.1:{server.port}", api_key=keys["write"],
                   flush_interval_s=0.05, max_retries=30, timeout_s=1, register_atexit=False)
    work = 0
    with rec.run(agent="restart-agent", run_id="restart-run"):
        for i in range(5):
            with rec.tool_call("before"):
                work += 1
        rec.flush(5)
        server.stop()  # backend goes away mid-run
        t0 = time.monotonic()
        for i in range(5):
            with rec.tool_call("during_outage"):
                work += 1
        assert time.monotonic() - t0 < 1.0, "agent was blocked by the outage"
        server.start()
        for i in range(5):
            with rec.tool_call("after"):
                work += 1
    assert work == 15
    assert rec.shutdown(30)
    st = rec.stats()
    assert st["dropped_send_failed"] == 0, st
    run = _get(client, "/api/runs/restart-run", keys["read"])
    assert run["status"] == "completed" and run["tool_call_count"] == 15
    tree = _get(client, "/api/runs/restart-run/tree", keys["read"])
    assert not tree["ordering"]["gaps"]

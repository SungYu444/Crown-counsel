from __future__ import annotations

import asyncio
import json
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

from flight_recorder import FileTransport, MemoryTransport, Recorder, Redactor
from flight_recorder.adapters.jsonl import import_file
from flight_recorder.transport import BatchSender, HttpTransport, SendResult

BACKEND = Path(__file__).resolve().parents[2] / "backend"


def make(**kw):
    t = kw.pop("transport", None) or MemoryTransport()
    r = Recorder(transport=t, agent_id="test-agent", flush_interval_s=0.01,
                 register_atexit=False, **kw)
    return r, t


def drain(r, t):
    assert r.flush(5)
    return [e for e in t.events if not e["run_id"].startswith("lifecycle-")]


def types(evs):
    return [e["event_type"] for e in evs]


def test_basic_nesting_and_ordering():
    r, t = make()
    with r.run(agent="research-agent", task="Investigate repository") as run:
        with r.tool_call("git_search") as tool:
            pass
        with r.model_call("demo-small", provider="demo") as m:
            m.set_usage(input_tokens=10, output_tokens=5)
    evs = drain(r, t)
    assert types(evs) == ["RUN_STARTED", "TASK_STARTED", "TOOL_CALL_STARTED",
                          "TOOL_CALL_COMPLETED", "MODEL_CALL_STARTED", "MODEL_CALL_COMPLETED",
                          "TASK_COMPLETED", "RUN_COMPLETED"]
    assert [e["sequence_number"] for e in evs] == list(range(8))
    assert len({e["run_id"] for e in evs}) == 1 and len({e["trace_id"] for e in evs}) == 1
    run_ev, task_ev, tool_ev = evs[0], evs[1], evs[2]
    assert run_ev["parent_span_id"] is None and run_ev["span_id"] == run.span_id
    assert task_ev["parent_span_id"] == run.span_id
    assert tool_ev["parent_span_id"] == task_ev["span_id"] and tool_ev["span_id"] == tool.span_id
    assert evs[5]["token_usage"] == {"input_tokens": 10, "output_tokens": 5,
                                     "source": "provider_reported"}
    assert evs[3]["duration_ms"] >= 0
    life = [e for e in t.events if e["run_id"].startswith("lifecycle-")]
    assert types(life) == ["AGENT_STARTED"]
    r.shutdown()
    assert types([e for e in t.events if e["run_id"].startswith("lifecycle-")]) == [
        "AGENT_STARTED", "AGENT_STOPPED"]


def test_exception_recorded_and_propagated_with_redaction():
    r, t = make()
    with pytest.raises(ValueError):
        with r.run(agent="a"):
            with r.tool_call("http"):
                raise ValueError("bad key sk-abcdefghijklmnopqrstuvwx in request")
    evs = drain(r, t)
    assert types(evs) == ["RUN_STARTED", "TOOL_CALL_STARTED", "TOOL_CALL_FAILED", "RUN_FAILED"]
    assert evs[2]["error_type"] == "ValueError"
    assert "sk-abc" not in evs[2]["error_message"] and "[REDACTED]" in evs[2]["error_message"]


def test_error_messages_can_be_disabled():
    r, t = make(capture_error_messages=False)
    with pytest.raises(RuntimeError), r.run():
        raise RuntimeError("customer 12345")
    assert "error_message" not in drain(r, t)[-1]


def test_interrupt_marked():
    r, t = make()
    with pytest.raises(KeyboardInterrupt), r.run():
        raise KeyboardInterrupt
    last = drain(r, t)[-1]
    assert last["event_type"] == "RUN_FAILED" and last["metadata"]["interrupted"] is True


def test_explicit_failure_without_exception():
    r, t = make()
    with r.run(), r.tool_call("search") as s:
        s.fail("NotFound", "no results")
    evs = drain(r, t)
    assert evs[2]["event_type"] == "TOOL_CALL_FAILED" and evs[2]["error_type"] == "NotFound"


def test_no_payloads_by_default_and_opt_in_redacted():
    r, t = make()
    with r.run(), r.tool_call("db", args={"query": "select", "password": "x"}) as s:
        s.set_result("secret rows")
    assert all("args" not in e["metadata"] and "result" not in e["metadata"] for e in drain(r, t))
    r2, t2 = make(capture_payloads=True, max_payload_chars=10)
    with r2.run(), r2.tool_call("db", args={"query": "select", "password": "x"}) as s:
        s.set_result("0123456789abcdef")
    end = drain(r2, t2)[2]
    assert end["metadata"]["args"] == {"query": "select", "password": "[REDACTED]"}
    assert end["metadata"]["result"].startswith("0123456789...[truncated")


def test_metadata_redacted_and_size_bounded():
    r, t = make(max_metadata_bytes=500)
    with r.run(metadata={"api_key": "k", "input_tokens": 3, "note": "x" * 100}):
        r.warning("big", blob=["y" * 300] * 5)
    evs = drain(r, t)
    assert evs[0]["metadata"] == {"api_key": "[REDACTED]", "input_tokens": 3, "note": "x" * 100}
    assert evs[1]["metadata"]["_truncated"] is True


def test_custom_redactor():
    red = Redactor(extra_keys=["customer_id"], extra_patterns=[r"\b\d{3}-\d{2}-\d{4}\b"])
    r, t = make(redactor=red)
    with r.run(metadata={"customer_id": "c1", "note": "ssn 123-45-6789"}):
        pass
    md = drain(r, t)[0]["metadata"]
    assert md == {"customer_id": "[REDACTED]", "note": "ssn [REDACTED]"}


def test_unknown_objects_not_serialized():
    class Secretish:
        def __repr__(self):
            return "password=hunter2"
    r, t = make()
    with r.run(metadata={"obj": Secretish()}):
        pass
    assert drain(r, t)[0]["metadata"]["obj"] == "<Secretish>"


def test_async_context_managers_isolated_across_tasks():
    r, t = make()

    async def worker(i):
        async with r.task(f"t{i}"):
            await asyncio.sleep(0.01)
            async with r.tool_call(f"tool{i}"):
                await asyncio.sleep(0.01)

    async def main():
        async with r.run():
            await asyncio.gather(*(worker(i) for i in range(5)))

    asyncio.run(main())
    evs = drain(r, t)
    tasks = {e["name"]: e["span_id"] for e in evs if e["event_type"] == "TASK_STARTED"}
    for e in evs:
        if e["event_type"] == "TOOL_CALL_STARTED":
            assert e["parent_span_id"] == tasks["t" + e["tool_name"][4:]]


def test_threads_with_copied_context():
    import contextvars
    r, t = make()
    with r.run() as run:
        ctx = contextvars.copy_context()

        def work():
            with r.tool_call("in-thread"):
                pass
        th = threading.Thread(target=ctx.run, args=(work,))
        th.start()
        th.join()
    tool = next(e for e in drain(r, t) if e["event_type"] == "TOOL_CALL_STARTED")
    assert tool["parent_span_id"] == run.span_id


def test_decorators_sync_and_async():
    r, t = make()

    @r.traced_tool()
    def search(q):
        return q * 2

    @r.traced_model("demo-small")
    async def think():
        return 42

    @r.traced_run(agent="deco", task="job")
    def job():
        assert search(2) == 4
        return asyncio.run(think())

    assert job() == 42
    assert types(drain(r, t)) == ["RUN_STARTED", "TASK_STARTED", "TOOL_CALL_STARTED",
                                  "TOOL_CALL_COMPLETED", "MODEL_CALL_STARTED",
                                  "MODEL_CALL_COMPLETED", "TASK_COMPLETED", "RUN_COMPLETED"]


def test_retry_metadata():
    r, t = make()
    with r.run():
        with pytest.raises(TimeoutError), r.tool_call("api", attempt=1) as first:
            raise TimeoutError
        r.retry_scheduled(attempt=2, delay_s=0.5, reason="timeout", tool_name="api",
                          retry_of=first)
        with r.tool_call("api", attempt=2, retry_of=first):
            pass
    evs = drain(r, t)
    retry = next(e for e in evs if e["event_type"] == "RETRY_SCHEDULED")
    assert retry["attempt"] == 2 and retry["retry_of_span_id"] == first.span_id
    second = [e for e in evs if e["event_type"] == "TOOL_CALL_STARTED"][1]
    assert second["retry_of_span_id"] == first.span_id and second["attempt"] == 2


def test_approvals_checkpoints_custom_events():
    r, t = make()
    with r.run():
        r.approval_requested("ap-1", action="deploy to prod")
        r.approval_denied("ap-1", reason="expired")
        r.checkpoint("cp-1", storage_ref="s3://bucket/cp-1", state_version="3",
                     integrity_hash="sha256:abc")
        assert r.emit("PLAN_REVISED", metadata={"steps": 3}) is not None
        assert r.emit("bad type") is None
    evs = drain(r, t)
    by = {e["event_type"]: e for e in evs}
    assert by["APPROVAL_REQUESTED"]["status"] == "pending"
    assert by["APPROVAL_DENIED"]["metadata"]["reason"] == "expired"
    assert by["CHECKPOINT_CREATED"]["metadata"]["storage_ref"] == "s3://bucket/cp-1"
    assert by["PLAN_REVISED"]["status"] == "info"


def test_sampling_zero_records_no_run_events():
    r, t = make(sample_rate=0.0)
    with r.run(), r.tool_call("x"):
        pass
    assert drain(r, t) == [] and r.stats()["runs_sampled_out"] == 1


def test_outside_run_is_noop():
    r, t = make()
    with r.tool_call("orphan") as s:
        s.set_metadata(a=1)
    assert r.emit("WARNING") is None
    assert drain(r, t) == []


def test_disabled_without_endpoint():
    r = Recorder(register_atexit=False)
    assert not r.enabled
    with r.run(), r.tool_call("x"):
        pass
    assert r.shutdown()


def test_internal_errors_never_reach_agent():
    def boom(key, value):
        raise RuntimeError("redactor bug")
    r, t = make(redactor=Redactor(hooks=[boom]))
    with r.run():
        with r.tool_call("x"):
            result = 1 + 1
    assert result == 2 and r.stats()["internal_errors"] >= 2


def test_traceparent_propagation():
    r, t = make()
    tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    with r.run(traceparent=tp):
        out = r.traceparent()
    evs = drain(r, t)
    assert evs[0]["trace_id"] == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert evs[0]["metadata"]["remote_parent_span_id"] == "00f067aa0ba902b7"
    assert out.startswith("00-4bf92f3577b34da6a3ce929d0e0e4736-")


def test_nested_run_links_to_parent():
    r, t = make()
    with r.run() as outer, r.run(agent="sub") as inner:
        pass
    evs = drain(r, t)
    inner_start = next(e for e in evs if e["run_id"] == inner.run_id)
    assert inner_start["parent_span_id"] is None
    assert inner_start["metadata"]["parent_run_id"] == outer.run_id
    assert inner_start["trace_id"] == outer.trace_id


def test_heartbeats():
    r, t = make(heartbeat_interval_s=0.05)
    with r.run():
        time.sleep(0.3)
    hbs = [e for e in drain(r, t) if e["event_type"] == "HEARTBEAT"]
    assert len(hbs) >= 2 and all(h["parent_span_id"] is None for h in hbs)
    r.shutdown()


# ------------------------------------------------------------------ buffering


class GateTransport:
    """Blocks until released, to simulate a slow backend."""

    def __init__(self):
        self.gate = threading.Event()
        self.events = []

    def send(self, events):
        self.gate.wait(5)
        self.events.extend(events)
        return SendResult(True, accepted=len(events))


@pytest.mark.parametrize("policy", ["drop_oldest", "drop_newest"])
def test_bounded_queue_policies(policy):
    tr = GateTransport()
    s = BatchSender(tr, max_queue=5, batch_size=1, flush_interval_s=0.01, overflow=policy)
    s.enqueue({"i": -1})
    time.sleep(0.05)  # sender takes -1 and blocks in transport
    for i in range(10):
        s.enqueue({"i": i})
    assert s.queue_size() == 5 and s.stats["dropped_queue_full"] == 5
    tr.gate.set()
    assert s.close(5)
    got = [e["i"] for e in tr.events]
    assert got == ([-1, 5, 6, 7, 8, 9] if policy == "drop_oldest" else [-1, 0, 1, 2, 3, 4])


def test_block_policy_waits_then_drops():
    tr = GateTransport()
    s = BatchSender(tr, max_queue=1, batch_size=1, flush_interval_s=0.01, overflow="block",
                    block_timeout_s=0.1)
    s.enqueue({"i": 0})
    time.sleep(0.05)
    s.enqueue({"i": 1})
    t0 = time.monotonic()
    assert s.enqueue({"i": 2}) is False
    assert 0.08 <= time.monotonic() - t0 < 1.0
    tr.gate.set()
    s.close(5)


def test_retries_then_drops_and_counts():
    tr = MemoryTransport(fail=True)
    s = BatchSender(tr, batch_size=10, flush_interval_s=0.01, max_retries=2, max_backoff_s=0.01)
    for i in range(3):
        s.enqueue({"i": i})
    s.flush(5)
    assert tr.calls == 3 and s.stats["dropped_send_failed"] == 3
    s.close(1)


def test_recovers_when_backend_returns():
    tr = MemoryTransport(fail=True)
    s = BatchSender(tr, batch_size=10, flush_interval_s=0.01, max_retries=50, max_backoff_s=0.02)
    s.enqueue({"i": 1})
    time.sleep(0.1)
    tr.fail = False
    assert s.flush(5)
    assert tr.events == [{"i": 1}] and s.stats["dropped_send_failed"] == 0
    s.close(1)


def _closed_port() -> int:
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        return so.getsockname()[1]


def test_agent_keeps_working_when_backend_unreachable():
    r = Recorder(endpoint=f"http://127.0.0.1:{_closed_port()}", api_key="afr_test",
                 flush_interval_s=0.01, max_retries=1, timeout_s=0.5, register_atexit=False)
    t0 = time.monotonic()
    total = 0
    for i in range(50):
        with r.run(agent="resilient"), r.tool_call("work"):
            total += i
    elapsed = time.monotonic() - t0
    assert total == sum(range(50))
    assert elapsed < 2.0, f"instrumentation blocked the agent for {elapsed:.2f}s"
    r.shutdown(timeout_s=5)
    st = r.stats()
    assert st["sent"] == 0 and st["dropped_send_failed"] > 0


def test_http_transport_repr_hides_key():
    assert "afr_" not in repr(HttpTransport("http://x", "afr_secretsecretsecret"))


# ------------------------------------------------------------------ adapters & parity


def test_file_transport_and_jsonl_import(tmp_path):
    path = tmp_path / "events.jsonl"
    r, _ = make(transport=FileTransport(path))
    with r.run(), r.tool_call("x"):
        pass
    r.shutdown()
    with path.open("a") as f:
        f.write("not json\n")
    mem = MemoryTransport()
    totals = import_file(path, mem)
    assert totals["invalid_lines"] == 1 and totals["accepted"] == 6  # 4 run + 2 lifecycle
    assert {e["event_type"] for e in mem.events} >= {"RUN_STARTED", "AGENT_STOPPED"}


@pytest.fixture()
def backend_schema():
    if not BACKEND.exists():
        pytest.skip("backend not present")
    sys.path.insert(0, str(BACKEND))
    try:
        from app.schemas.events import EventIn
        from app import redaction
    except ImportError:
        pytest.skip("backend dependencies not installed")
    return EventIn, redaction


def test_every_sdk_event_validates_against_server_schema(backend_schema):
    EventIn, _ = backend_schema
    r, t = make(capture_payloads=True)
    with pytest.raises(ValueError), r.run(agent="a", task="t", metadata={"k": "v"}):
        with r.tool_call("x", args={"a": 1}, attempt=1):
            pass
        with r.model_call("m", provider="p") as m:
            m.set_usage(1, 2, 3, source="estimated").set_reported_cost("0.01")
        r.approval_requested("a1", action="x")
        r.approval_granted("a1")
        r.checkpoint("c1", integrity_hash="h")
        r.heartbeat()
        r.warning("w")
        r.retry_scheduled(attempt=2)
        r.emit("CUSTOM_THING")
        raise ValueError("boom")
    r.shutdown()
    assert len(t.events) > 15
    for e in t.events:
        EventIn.model_validate(json.loads(json.dumps(e)))


def test_redaction_rules_in_sync_with_server(backend_schema):
    _, server = backend_schema
    from flight_recorder import _redaction_rules as client
    samples = ["token", "accessToken", "input_tokens", "max_tokens", "Authorization", "cookie",
               "client_secret", "x-api-key", "totalTokenCount", "name", "tool_name",
               "privateKey", "session_key", "passphrase", "pass", "db_pass", "compass"]
    for k in samples:
        assert client.is_sensitive_key(k) == server.is_sensitive_key(k), k
        assert client.is_token_count(k, 1) == server.is_token_count(k, 1), k
    text = "Bearer abcdefghijk sk-abcdefghijklmnopqrstuvwx password=x https://u:p@h/"
    assert client.redact_text(text) == server.redact_text(text)
    assert [p.pattern for p, _ in client._VALUE_PATTERNS] == \
        [p.pattern for p, _ in server._VALUE_PATTERNS]

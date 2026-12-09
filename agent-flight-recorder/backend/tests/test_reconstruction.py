from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.event_types import Outcome
from app.reconstruction import RunFacts, RunStatus, derive_run_status, reconstruct

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
P1 = "11111111-1111-1111-1111-111111111111"
P2 = "22222222-2222-2222-2222-222222222222"
_seq = 0


def e(event_type, span, parent=None, seq=0, t=0, producer=P1, **kw):
    global _seq
    _seq += 1
    return {"event_id": uuid.uuid4(), "ingest_seq": _seq, "event_type": event_type,
            "span_id": span, "parent_span_id": parent, "sequence_number": seq,
            "occurred_at": T0 + timedelta(seconds=t), "producer_id": producer, **kw}


R, T, C, M = "r" * 16, "t" * 16, "c" * 16, "m" * 16


def nested_run():
    return [
        e("RUN_STARTED", R, seq=0, t=0, name="run"),
        e("TASK_STARTED", T, R, seq=1, t=1, name="plan"),
        e("TOOL_CALL_STARTED", C, T, seq=2, t=2, tool_name="git"),
        e("TOOL_CALL_COMPLETED", C, T, seq=3, t=3, tool_name="git", duration_ms=1000),
        e("TASK_COMPLETED", T, R, seq=4, t=4),
        e("RUN_COMPLETED", R, seq=5, t=5),
    ]


def test_nested_tree_built():
    out = reconstruct(nested_run(), RunStatus.COMPLETED, T0)
    (root,) = out["roots"]
    assert root["kind"] == "run" and root["status"] == "completed"
    (task,) = root["children"]
    assert task["name"] == "plan"
    (tool,) = task["children"]
    assert tool["tool_name"] == "git" and tool["duration_ms"] == 1000
    assert out["ordering"]["gaps"] == [] and not out["anomalies"]


def test_out_of_order_arrival_reordered_by_sequence():
    evs = nested_run()
    shuffled = list(reversed(evs))
    for i, x in enumerate(shuffled):
        x["ingest_seq"] = i  # arrival order reversed
    out = reconstruct(shuffled, RunStatus.COMPLETED, T0)
    assert out["events"] == [str(x["event_id"]) for x in evs]
    assert out["roots"][0]["children"][0]["children"][0]["status"] == "completed"


def test_wall_clock_skew_does_not_affect_order():
    evs = nested_run()
    evs[2]["occurred_at"] = T0 - timedelta(hours=1)  # clock jumped back
    out = reconstruct(evs, RunStatus.COMPLETED, T0)
    assert out["events"] == [str(x["event_id"]) for x in evs]


def test_missing_parent_is_explicit_placeholder():
    evs = [e("TOOL_CALL_STARTED", C, T, seq=3, tool_name="git")]
    out = reconstruct(evs, RunStatus.RUNNING, T0)
    (ph,) = out["roots"]
    assert ph["span_id"] == T and ph["missing"] is True
    assert ph["children"][0]["span_id"] == C
    assert {"type": "missing_parent", "span_id": T, "referenced_by": C} in out["anomalies"]


def test_open_span_status_depends_on_run_status():
    evs = nested_run()[:3]  # tool started, never completed
    tool = lambda o: o["roots"][0]["children"][0]["children"][0]  # noqa: E731
    assert tool(reconstruct(evs, RunStatus.RUNNING, T0))["status"] == "running"
    assert tool(reconstruct(evs, RunStatus.UNKNOWN, T0))["status"] == "unknown"
    assert tool(reconstruct(evs, RunStatus.INTERRUPTED, T0))["status"] == "interrupted"


def test_end_without_start_flagged_not_invented():
    evs = [e("TOOL_CALL_FAILED", C, None, seq=7, tool_name="x", error_type="E")]
    out = reconstruct(evs, RunStatus.UNKNOWN, T0)
    node = out["roots"][0]
    assert node["start_missing"] is True and node["start_event_id"] is None
    assert node["status"] == "failed"


def test_sequence_gaps_reported():
    evs = nested_run()
    del evs[3]
    out = reconstruct(evs, RunStatus.COMPLETED, T0)
    (gap,) = out["ordering"]["gaps"]
    assert gap["after_sequence"] == 2 and gap["before_sequence"] == 4 and gap["missing_count"] == 1


def test_retries_listed():
    C2 = "d" * 16
    evs = [e("RUN_STARTED", R),
           e("TOOL_CALL_STARTED", C, R, seq=1, tool_name="api", attempt=1),
           e("TOOL_CALL_FAILED", C, R, seq=2, tool_name="api", error_type="Timeout"),
           e("RETRY_SCHEDULED", R, seq=3),
           e("TOOL_CALL_STARTED", C2, R, seq=4, tool_name="api", attempt=2, retry_of_span_id=C),
           e("TOOL_CALL_COMPLETED", C2, R, seq=5, tool_name="api")]
    out = reconstruct(evs, RunStatus.RUNNING, T0)
    assert out["retries"] == [{"span_id": C2, "attempt": 2, "retry_of_span_id": C,
                               "name": "api", "status": "completed"}]
    assert len(out["roots"][0]["point_event_ids"]) == 1


def test_duplicate_start_flagged():
    evs = [e("TASK_STARTED", T, None, seq=0), e("TASK_STARTED", T, None, seq=1)]
    node = reconstruct(evs, RunStatus.RUNNING, T0)["roots"][0]
    assert node["anomalies"][0]["type"] == "duplicate_start"


def test_multi_producer_flagged_and_ordered_by_producer_first_seen():
    a = e("TASK_STARTED", T, R, seq=0, t=10, producer=P2)
    b = e("RUN_STARTED", R, None, seq=0, t=0, producer=P1)
    out = reconstruct([a, b], RunStatus.RUNNING, T0)
    assert out["ordering"]["multi_producer"] is True
    assert out["events"] == [str(b["event_id"]), str(a["event_id"])]


def test_parent_cycle_does_not_hang():
    evs = [e("TASK_STARTED", T, C, seq=0), e("TASK_STARTED", C, T, seq=1)]
    out = reconstruct(evs, RunStatus.RUNNING, T0)
    assert any(a["type"] == "parent_cycle" for a in out["anomalies"])


def test_derive_run_status():
    now = T0 + timedelta(hours=1)
    recent = RunFacts(None, False, now - timedelta(seconds=10), now - timedelta(seconds=10))
    old = RunFacts(None, False, now - timedelta(hours=1), now - timedelta(hours=1))
    assert derive_run_status(recent, now, 300) is RunStatus.RUNNING
    assert derive_run_status(old, now, 300) is RunStatus.UNKNOWN  # not "crashed"
    assert derive_run_status(RunFacts(Outcome.SUCCESS, False, now, now), now, 300) \
        is RunStatus.COMPLETED
    assert derive_run_status(RunFacts(Outcome.FAILURE, False, now, now), now, 300) \
        is RunStatus.FAILED
    assert derive_run_status(RunFacts(Outcome.FAILURE, True, now, now), now, 300) \
        is RunStatus.INTERRUPTED
    assert derive_run_status(RunFacts(None, True, now, now), now, 300) is RunStatus.INTERRUPTED
    # Producer clock in the future is bounded by ingestion time.
    future = RunFacts(None, False, now + timedelta(days=1), now - timedelta(hours=1))
    assert derive_run_status(future, now, 300) is RunStatus.UNKNOWN

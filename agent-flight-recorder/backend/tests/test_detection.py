from __future__ import annotations

from datetime import timedelta

from app.config import Settings
from app.detection import RuleContext, evaluate, suppression_matches
from app.reconstruction import RunStatus
from tests.test_reconstruction import C, R, T, T0, e

TH = Settings(database_url="postgresql://x@localhost/x").thresholds()


def run(events, status=RunStatus.RUNNING, now_offset=0, **th):
    ctx = RuleContext("run-1", "agent-1", events, status, T0 + timedelta(seconds=now_offset),
                      TH | th)
    return evaluate(ctx)


def ids(findings, rule):
    return [f for f in findings if f.rule_id == rule]


def tool_fail(i, err="ConnectionError", msg="refused", tool="search"):
    span = f"{i:016x}"
    return [e("TOOL_CALL_STARTED", span, R, seq=2 * i, t=i, tool_name=tool),
            e("TOOL_CALL_FAILED", span, R, seq=2 * i + 1, t=i, tool_name=tool, error_type=err,
              error_message=msg)]


def test_repeated_tool_failure_with_evidence():
    evs = [e("RUN_STARTED", R)] + sum((tool_fail(i) for i in range(1, 4)), [])
    (f,) = ids(run(evs), "repeated_tool_failure")
    fails = [str(x["event_id"]) for x in evs if x["event_type"] == "TOOL_CALL_FAILED"]
    assert f.evidence_event_ids == fails
    assert f.details["count"] == 3 and f.explanation and f.suggestion


def test_repeated_failure_below_threshold_silent():
    evs = [e("RUN_STARTED", R)] + sum((tool_fail(i) for i in range(1, 3)), [])
    assert not ids(run(evs), "repeated_tool_failure")


def test_different_error_types_not_grouped():
    evs = tool_fail(1, "A") + tool_fail(2, "B") + tool_fail(3, "C")
    assert not ids(run(evs), "repeated_tool_failure")


def test_excessive_retries():
    evs = [e("RETRY_SCHEDULED", R, seq=i, tool_name="api") for i in range(5)]
    assert ids(run(evs), "excessive_retries")
    assert not ids(run(evs[:4]), "excessive_retries")


def test_tool_timeout_reported_and_open():
    evs = tool_fail(1, err="TimeoutError", msg="timed out")
    assert ids(run(evs), "tool_timeout")
    open_call = [e("TOOL_CALL_STARTED", C, R, seq=1, t=0, tool_name="slow")]
    assert ids(run(open_call, now_offset=TH["tool_timeout_s"] + 1), "tool_timeout")
    assert not ids(run(open_call, now_offset=10), "tool_timeout")
    # Completed runs don't produce "open" timeouts.
    assert not ids(run(open_call, status=RunStatus.COMPLETED, now_offset=10_000), "tool_timeout")


def test_long_operation_is_info_and_not_called_stuck():
    evs = [e("TASK_STARTED", T, R, seq=0, t=0),
           e("TASK_COMPLETED", T, R, seq=1, t=TH["long_operation_s"] + 5)]
    (f,) = ids(run(evs), "long_running_operation")
    assert f.severity == "info"
    assert "not, on its own, evidence that the agent is stuck" in f.explanation


def test_missing_heartbeat_not_labelled_crash():
    evs = [e("RUN_STARTED", R), e("HEARTBEAT", R, seq=1, t=0)]
    (f,) = ids(run(evs, now_offset=TH["heartbeat_timeout_s"] + 1), "missing_heartbeat")
    assert "not a confirmed crash" in f.explanation
    assert not ids(run(evs, status=RunStatus.COMPLETED, now_offset=10_000), "missing_heartbeat")
    assert not ids(run([e("RUN_STARTED", R)], now_offset=10_000), "missing_heartbeat")


def test_high_error_rate():
    evs = sum((tool_fail(i) for i in range(1, 7)), [])
    for i in range(7, 11):
        s = f"{i:016x}"
        evs += [e("TOOL_CALL_STARTED", s, R, seq=100 + i, tool_name=f"t{i}"),
                e("TOOL_CALL_COMPLETED", s, R, seq=200 + i, tool_name=f"t{i}")]
    (f,) = ids(run(evs), "high_error_rate")
    assert f.details == {"failed": 6, "total": 10, "rate": 0.6}


def test_repeated_auth_failures():
    evs = sum((tool_fail(i, err="HTTPError", msg="401 Unauthorized", tool=f"t{i}")
               for i in range(1, 4)), [])
    (f,) = ids(run(evs), "repeated_auth_failures")
    assert f.severity == "critical"


def test_token_growth_and_budget():
    calls = []
    for i, tok in enumerate([100, 100, 120, 400, 900, 1500]):
        s = f"{i + 1:016x}"
        calls.append(e("MODEL_CALL_COMPLETED", s, R, seq=i, model_name="m", input_tokens=tok,
                       output_tokens=10))
    found = ids(run(calls), "token_usage_spike")
    assert [f.key for f in found] == ["growth"]
    found = ids(run(calls, run_token_budget=1000), "token_usage_spike")
    assert {f.key for f in found} == {"growth", "budget"}


def test_approval_wait():
    evs = [e("APPROVAL_REQUESTED", R, seq=1, t=0, approval_id="a1")]
    assert ids(run(evs, now_offset=TH["approval_wait_s"] + 1), "approval_wait")
    decided = evs + [e("APPROVAL_GRANTED", R, seq=2, t=5, approval_id="a1")]
    assert not ids(run(decided, now_offset=TH["approval_wait_s"] + 1), "approval_wait")


def test_idle_period_ignores_heartbeats():
    gap = TH["idle_gap_s"] + 60
    evs = [e("TASK_STARTED", T, R, seq=0, t=0), e("HEARTBEAT", T, seq=1, t=gap // 2),
           e("TASK_COMPLETED", T, R, seq=2, t=gap)]
    (f,) = ids(run(evs, status=RunStatus.COMPLETED), "idle_period")
    assert f.details["gap_s"] == gap and not f.details["ongoing"]


def test_clean_run_has_no_findings():
    from tests.test_reconstruction import nested_run
    assert run(nested_run(), status=RunStatus.COMPLETED) == []


def test_suppression_matching():
    evs = sum((tool_fail(i) for i in range(1, 4)), [])
    (f,) = ids(run(evs), "repeated_tool_failure")
    now = T0
    assert suppression_matches({"rule_id": "repeated_tool_failure"}, f, "agent-1", now)
    assert not suppression_matches({"rule_id": "repeated_tool_failure", "agent_id": "other"},
                                   f, "agent-1", now)
    assert suppression_matches({"rule_id": "repeated_tool_failure", "tool_name": "search"},
                               f, "agent-1", now)
    assert not suppression_matches({"rule_id": "repeated_tool_failure",
                                    "expires_at": now - timedelta(seconds=1)}, f, "agent-1", now)

"""Deterministic, rule-based failure detection.

Each rule is a pure function over one run's ordered events and returns findings
with the event IDs that triggered them. No rule claims an agent is "stuck"
based on a single long operation; wording distinguishes observations from
possible causes.
"""
from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Callable

from app.event_types import EventType, Kind, Outcome, Phase, spec_for
from app.reconstruction import RunStatus


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass
class Finding:
    rule_id: str
    severity: Severity
    title: str
    explanation: str
    suggestion: str
    evidence_event_ids: list[str]
    key: str = ""  # distinguishes multiple findings of one rule in one run
    details: dict[str, Any] = field(default_factory=dict)

    def fingerprint(self, run_id: str) -> str:
        return hashlib.sha256(f"{self.rule_id}|{run_id}|{self.key}".encode()).hexdigest()[:64]


@dataclass(frozen=True)
class RuleContext:
    run_id: str
    agent_id: str
    events: list[dict[str, Any]]  # ordered
    run_status: RunStatus
    now: datetime
    t: dict[str, Any]  # thresholds

    @property
    def run_open(self) -> bool:
        return self.run_status in (RunStatus.RUNNING, RunStatus.UNKNOWN)


Rule = Callable[[RuleContext], list[Finding]]
RULES: dict[str, tuple[str, Rule]] = {}
MAX_EVIDENCE = 25


def rule(rule_id: str, description: str):
    def deco(fn: Rule) -> Rule:
        RULES[rule_id] = (description, fn)
        return fn
    return deco


def _eid(e: dict[str, Any]) -> str:
    return str(e["event_id"])


def _spans(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """span_id -> {'start': ev|None, 'end': ev|None, 'kind': Kind}"""
    out: dict[str, dict[str, Any]] = {}
    for e in events:
        sp = spec_for(e["event_type"])
        if sp.phase is Phase.POINT:
            continue
        s = out.setdefault(e["span_id"], {"start": None, "end": None, "kind": sp.kind})
        s["start" if sp.phase is Phase.START else "end"] = s["start" if sp.phase is Phase.START
                                                             else "end"] or e
    return out


def _is_failure(e: dict[str, Any], kind: Kind | None = None) -> bool:
    sp = spec_for(e["event_type"])
    return sp.is_failure and sp.phase is Phase.END and (kind is None or sp.kind is kind)


@rule("repeated_tool_failure", "Same tool failing repeatedly with the same error type")
def repeated_tool_failure(ctx: RuleContext) -> list[Finding]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for e in ctx.events:
        if _is_failure(e, Kind.TOOL_CALL):
            groups[(e.get("tool_name") or "?", e.get("error_type") or "unknown")].append(e)
    out = []
    n = ctx.t["repeated_failure_threshold"]
    for (tool, err), evs in groups.items():
        if len(evs) >= n:
            out.append(Finding(
                "repeated_tool_failure", Severity.HIGH if len(evs) >= 2 * n else Severity.WARNING,
                f"Tool '{tool}' failed {len(evs)} times with {err}",
                f"Observed {len(evs)} TOOL_CALL_FAILED events for tool '{tool}' with error type "
                f"'{err}' in this run (threshold {n}). Repeating an identical failing call "
                "suggests the agent is not adapting to the error.",
                "Inspect the first and last failure messages; check the tool's inputs, "
                "availability and whether the agent's retry policy distinguishes permanent errors.",
                [_eid(e) for e in evs[:MAX_EVIDENCE]], key=f"{tool}|{err}",
                details={"tool_name": tool, "error_type": err, "count": len(evs)}))
    return out


@rule("excessive_retries", "Many retry attempts for the same operation")
def excessive_retries(ctx: RuleContext) -> list[Finding]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in ctx.events:
        sp = spec_for(e["event_type"])
        name = e.get("tool_name") or e.get("model_name") or e.get("name") or "?"
        if e["event_type"] == EventType.RETRY_SCHEDULED.value:
            groups[e.get("tool_name") or e.get("model_name")
                   or (e.get("metadata") or {}).get("operation") or name].append(e)
        elif sp.phase is Phase.START and ((e.get("attempt") or 1) > 1 or e.get("retry_of_span_id")):
            groups[name].append(e)
    # Count distinct retry occurrences: prefer RETRY_SCHEDULED, else retried span starts.
    out = []
    n = ctx.t["excessive_retry_threshold"]
    for op, evs in groups.items():
        sched = [e for e in evs if e["event_type"] == EventType.RETRY_SCHEDULED.value]
        count = max(len(sched), len(evs) - len(sched))
        if count >= n:
            out.append(Finding(
                "excessive_retries", Severity.WARNING,
                f"{count} retries of '{op}'",
                f"Observed {count} retry attempts for operation '{op}' (threshold {n}).",
                "Check whether the underlying error is transient. Consider a retry cap, "
                "backoff, or a circuit breaker in the agent.",
                [_eid(e) for e in evs[:MAX_EVIDENCE]], key=op,
                details={"operation": op, "retries": count}))
    return out


_TIMEOUT = re.compile(r"time[\s_-]?out|timed out|deadline", re.I)


@rule("tool_timeout", "Tool calls that timed out or have been open longer than the timeout")
def tool_timeout(ctx: RuleContext) -> list[Finding]:
    out = []
    limit = ctx.t["tool_timeout_s"]
    for sid, s in _spans(ctx.events).items():
        if s["kind"] is not Kind.TOOL_CALL:
            continue
        end, start = s["end"], s["start"]
        if end is not None and _is_failure(end) and (
                _TIMEOUT.search(end.get("error_type") or "")
                or _TIMEOUT.search(end.get("error_message") or "")):
            out.append(Finding(
                "tool_timeout", Severity.WARNING, f"Tool '{end.get('tool_name')}' timed out",
                f"TOOL_CALL_FAILED reported a timeout ({end.get('error_type')}).",
                "Check the tool's latency and the configured timeout.",
                [x for x in (start and _eid(start), _eid(end)) if x], key=sid,
                details={"tool_name": end.get("tool_name"), "kind": "reported"}))
        elif end is None and start is not None and ctx.run_open:
            open_s = (ctx.now - start["occurred_at"]).total_seconds()
            if open_s > limit:
                out.append(Finding(
                    "tool_timeout", Severity.WARNING,
                    f"Tool '{start.get('tool_name')}' open for {int(open_s)}s",
                    f"TOOL_CALL_STARTED with no completion after {int(open_s)}s (limit {limit}s). "
                    "The call may still be in progress, may have hung, or its completion event "
                    "may have been lost.",
                    "Check the tool backend and agent logs; verify the agent process is alive "
                    "(heartbeats).",
                    [_eid(start)], key=sid,
                    details={"tool_name": start.get("tool_name"), "open_s": int(open_s),
                             "kind": "open"}))
    return out


@rule("long_running_operation", "Operation duration above the configured threshold")
def long_running_operation(ctx: RuleContext) -> list[Finding]:
    out = []
    limit = ctx.t["long_operation_s"]
    for sid, s in _spans(ctx.events).items():
        if s["kind"] is Kind.RUN:
            continue
        start, end = s["start"], s["end"]
        if end is not None and end.get("duration_ms") is not None:
            dur = end["duration_ms"] / 1000
        elif start is not None and end is not None:
            dur = (end["occurred_at"] - start["occurred_at"]).total_seconds()
        elif start is not None and ctx.run_open:
            dur = (ctx.now - start["occurred_at"]).total_seconds()
        else:
            continue
        if dur > limit:
            ref = start or end
            label = ref.get("tool_name") or ref.get("model_name") or ref.get("name") or sid
            out.append(Finding(
                "long_running_operation", Severity.INFO,
                f"{s['kind'].value} '{label}' took {int(dur)}s",
                f"Duration {int(dur)}s exceeds {limit}s. A single long operation is not, on its "
                "own, evidence that the agent is stuck.",
                "Compare with typical durations for this operation; check heartbeats and "
                "subsequent progress.",
                [_eid(x) for x in (start, end) if x is not None], key=sid,
                details={"kind": s["kind"].value, "seconds": int(dur), "open": end is None}))
    return out


@rule("missing_heartbeat", "Heartbeats stopped while the run is not terminated")
def missing_heartbeat(ctx: RuleContext) -> list[Finding]:
    if not ctx.run_open:
        return []
    hbs = [e for e in ctx.events if e["event_type"] == EventType.HEARTBEAT.value]
    if not hbs:
        return []
    last = max(hbs, key=lambda e: e["occurred_at"])
    silent = (ctx.now - last["occurred_at"]).total_seconds()
    limit = ctx.t["heartbeat_timeout_s"]
    if silent <= limit:
        return []
    return [Finding(
        "missing_heartbeat", Severity.HIGH,
        f"No heartbeat for {int(silent)}s",
        f"The run emitted heartbeats but none for {int(silent)}s (timeout {limit}s) and no "
        "terminal run event was recorded. Possible causes: process crash, network partition, "
        "event loss, or a blocked heartbeat thread. This is not a confirmed crash.",
        "Check whether the agent process is alive and whether the SDK reported dropped events.",
        [_eid(last)], key="last",
        details={"seconds_since_heartbeat": int(silent)})]


@rule("high_error_rate", "High proportion of failed operations")
def high_error_rate(ctx: RuleContext) -> list[Finding]:
    ends = [e for e in ctx.events
            if spec_for(e["event_type"]).phase is Phase.END
            and spec_for(e["event_type"]).kind in (Kind.TOOL_CALL, Kind.MODEL_CALL, Kind.TASK)]
    if len(ends) < ctx.t["error_rate_min_operations"]:
        return []
    fails = [e for e in ends if _is_failure(e)]
    rate = len(fails) / len(ends)
    if rate < ctx.t["error_rate_threshold"]:
        return []
    return [Finding(
        "high_error_rate", Severity.HIGH,
        f"{rate:.0%} of operations failed",
        f"{len(fails)} of {len(ends)} completed task/tool/model operations failed "
        f"(threshold {ctx.t['error_rate_threshold']:.0%}).",
        "Group the failures by error type in the Errors view to find a common cause.",
        [_eid(e) for e in fails[:MAX_EVIDENCE]], key="run",
        details={"failed": len(fails), "total": len(ends), "rate": round(rate, 3)})]


_AUTH = re.compile(r"\b(401|403)\b|unauthori[sz]ed|forbidden|authenticat|permission denied|"
                   r"invalid[_\s-]?(api[_\s-]?key|token|credentials)|access denied", re.I)


@rule("repeated_auth_failures", "Repeated authentication/authorization failures")
def repeated_auth_failures(ctx: RuleContext) -> list[Finding]:
    hits = [e for e in ctx.events if _is_failure(e) and (
        _AUTH.search(e.get("error_type") or "") or _AUTH.search(e.get("error_message") or ""))]
    n = ctx.t["auth_failure_threshold"]
    if len(hits) < n:
        return []
    return [Finding(
        "repeated_auth_failures", Severity.CRITICAL,
        f"{len(hits)} authentication/authorization failures",
        f"{len(hits)} failed operations have error types/messages indicating authentication or "
        f"authorization failure (threshold {n}). Retrying with bad credentials can lock "
        "accounts or trigger provider abuse protections.",
        "Verify the credentials configured for the affected tools/providers (do not paste "
        "them into the recorder).",
        [_eid(e) for e in hits[:MAX_EVIDENCE]], key="run", details={"count": len(hits)})]


@rule("token_usage_spike", "Rapidly increasing token usage or run token budget exceeded")
def token_usage_spike(ctx: RuleContext) -> list[Finding]:
    calls = [e for e in ctx.events if spec_for(e["event_type"]).kind is Kind.MODEL_CALL
             and spec_for(e["event_type"]).phase is Phase.END
             and (e.get("input_tokens") is not None or e.get("output_tokens") is not None)]
    out = []
    total = sum((e.get("input_tokens") or 0) + (e.get("output_tokens") or 0)
                + (e.get("cached_tokens") or 0) for e in calls)
    budget = ctx.t["run_token_budget"]
    if total > budget:
        out.append(Finding(
            "token_usage_spike", Severity.WARNING, f"Run used {total:,} tokens",
            f"Reported token usage across {len(calls)} model calls is {total:,}, above the "
            f"configured budget of {budget:,}.",
            "Check for unbounded context growth or loops issuing similar model calls.",
            [_eid(e) for e in calls[-MAX_EVIDENCE:]], key="budget",
            details={"total_tokens": total, "budget": budget}))
    m = ctx.t["token_growth_min_calls"]
    if len(calls) >= m:
        k = max(1, len(calls) // 3)
        first = [e.get("input_tokens") or 0 for e in calls[:k]]
        last = [e.get("input_tokens") or 0 for e in calls[-k:]]
        a, b = sum(first) / k, sum(last) / k
        ratio = b / a if a > 0 else 0
        if a > 0 and ratio >= ctx.t["token_growth_ratio"]:
            out.append(Finding(
                "token_usage_spike", Severity.WARNING,
                f"Input tokens per call grew {ratio:.1f}x",
                f"Average input tokens rose from {a:,.0f} (first {k} calls) to {b:,.0f} "
                f"(last {k} calls), a {ratio:.1f}x increase (threshold "
                f"{ctx.t['token_growth_ratio']}x). Often caused by accumulating context.",
                "Inspect what is appended to the context each step; consider summarization or "
                "truncation.",
                [_eid(e) for e in calls[:k] + calls[-k:]][:MAX_EVIDENCE], key="growth",
                details={"first_avg": round(a), "last_avg": round(b), "ratio": round(ratio, 2)}))
    return out


@rule("approval_wait", "Approval request pending longer than the threshold")
def approval_wait(ctx: RuleContext) -> list[Finding]:
    req: dict[str, dict[str, Any]] = {}
    decided: set[str] = set()
    for e in ctx.events:
        sp = spec_for(e["event_type"])
        if sp.kind is not Kind.APPROVAL:
            continue
        if sp.outcome is Outcome.NONE:
            req.setdefault(e["approval_id"], e)
        else:
            decided.add(e["approval_id"])
    out = []
    limit = ctx.t["approval_wait_s"]
    for aid, e in req.items():
        if aid in decided or not ctx.run_open:
            continue
        wait = (ctx.now - e["occurred_at"]).total_seconds()
        if wait > limit:
            out.append(Finding(
                "approval_wait", Severity.WARNING, f"Approval '{aid}' pending for {int(wait)}s",
                f"APPROVAL_REQUESTED recorded {int(wait)}s ago with no recorded decision "
                f"(threshold {limit}s). The decision may also have been made without being "
                "reported to the recorder.",
                "Check the agent's approval channel. The recorder cannot approve or deny.",
                [_eid(e)], key=aid, details={"approval_id": aid, "waiting_s": int(wait)}))
    return out


@rule("idle_period", "Long gap between consecutive (non-heartbeat) events")
def idle_period(ctx: RuleContext) -> list[Finding]:
    work = [e for e in ctx.events if e["event_type"] != EventType.HEARTBEAT.value]
    limit = timedelta(seconds=ctx.t["idle_gap_s"])
    best: tuple[timedelta, dict[str, Any], dict[str, Any] | None] | None = None
    for a, b in zip(work, work[1:]):
        gap = b["occurred_at"] - a["occurred_at"]
        if gap > limit and (best is None or gap > best[0]):
            best = (gap, a, b)
    if work and ctx.run_status is RunStatus.RUNNING:
        gap = ctx.now - work[-1]["occurred_at"]
        if gap > limit and (best is None or gap > best[0]):
            best = (gap, work[-1], None)
    if best is None:
        return []
    gap, a, b = best
    ongoing = b is None
    return [Finding(
        "idle_period", Severity.INFO,
        f"{'Ongoing idle' if ongoing else 'Idle'} period of {int(gap.total_seconds())}s",
        f"No events other than heartbeats for {int(gap.total_seconds())}s "
        f"(threshold {ctx.t['idle_gap_s']}s)"
        + (" and the run is still reported as running." if ongoing else ".")
        + " May indicate waiting on an external system, a blocked step, or normal think time.",
        "Look at the last event before the gap and what the agent was waiting on.",
        [_eid(a)] + ([_eid(b)] if b else []), key="max",
        details={"gap_s": int(gap.total_seconds()), "ongoing": ongoing})]


def evaluate(ctx: RuleContext) -> list[Finding]:
    out: list[Finding] = []
    for _, fn in RULES.values():
        out.extend(fn(ctx))
    return out


def suppression_matches(s: dict[str, Any], finding: Finding, agent_id: str,
                        now: datetime) -> bool:
    if s["rule_id"] != finding.rule_id:
        return False
    if s.get("expires_at") is not None and s["expires_at"] <= now:
        return False
    if s.get("agent_id") and s["agent_id"] != agent_id:
        return False
    if s.get("tool_name") and finding.details.get("tool_name") != s["tool_name"]:
        return False
    return True

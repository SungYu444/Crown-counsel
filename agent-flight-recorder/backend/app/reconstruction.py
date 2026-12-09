"""Execution reconstruction: events -> ordered timeline + span tree.

Never invents events. Missing information is represented explicitly:
  * spans whose start event is missing  -> ``start_missing: true``
  * parents never seen                  -> placeholder node ``missing: true``
  * spans that never ended              -> status running / interrupted / unknown
  * sequence gaps per producer          -> ``ordering.gaps``
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from app.event_types import SPAN_KINDS, Kind, Outcome, Phase, spec_for


class RunStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    UNKNOWN = "unknown"


class SpanStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class RunFacts:
    terminal_outcome: Outcome | None  # from the latest RUN_* end event
    interrupted: bool
    last_event_at: datetime
    last_ingested_at: datetime


def derive_run_status(f: RunFacts, now: datetime, stale_after_s: int) -> RunStatus:
    if f.terminal_outcome is Outcome.SUCCESS:
        return RunStatus.COMPLETED
    if f.interrupted:
        return RunStatus.INTERRUPTED
    if f.terminal_outcome is Outcome.FAILURE:
        return RunStatus.FAILED
    # Bound producer clock skew into the future by the server's ingestion time.
    activity = min(f.last_event_at, f.last_ingested_at)
    if now - activity <= timedelta(seconds=stale_after_s):
        return RunStatus.RUNNING
    return RunStatus.UNKNOWN


def order_events(events: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """Order by (producer first-seen time, producer id, sequence number).

    Exact for a single producer; heuristic across producers (flagged).
    """
    first_seen: dict[str, datetime] = {}
    for e in events:
        p = str(e.get("producer_id") or "")
        ts = e["occurred_at"]
        if p not in first_seen or ts < first_seen[p]:
            first_seen[p] = ts
    ordered = sorted(events, key=lambda e: (first_seen[str(e.get("producer_id") or "")],
                                            str(e.get("producer_id") or ""),
                                            e["sequence_number"], e["ingest_seq"]))
    return ordered, len(first_seen) > 1


def find_gaps(ordered: list[dict[str, Any]]) -> list[dict[str, Any]]:
    gaps = []
    last: dict[str, dict[str, Any]] = {}
    for e in ordered:
        p = str(e.get("producer_id") or "")
        prev = last.get(p)
        if prev is not None and e["sequence_number"] > prev["sequence_number"] + 1:
            gaps.append({
                "producer_id": p or None,
                "after_sequence": prev["sequence_number"],
                "before_sequence": e["sequence_number"],
                "missing_count": e["sequence_number"] - prev["sequence_number"] - 1,
                "after_event_id": str(prev["event_id"]),
                "before_event_id": str(e["event_id"]),
            })
        last[p] = e
    return gaps


def _new_span(span_id: str, parent: str | None) -> dict[str, Any]:
    return {
        "span_id": span_id, "parent_span_id": parent, "kind": Kind.UNKNOWN.value, "name": None,
        "tool_name": None, "model_name": None, "status": SpanStatus.UNKNOWN.value,
        "start_event_id": None, "end_event_id": None, "start_time": None, "end_time": None,
        "duration_ms": None, "start_missing": False, "missing": False, "attempt": None,
        "retry_of_span_id": None, "error_type": None, "error_message": None,
        "input_tokens": None, "output_tokens": None, "cost": None,
        "point_event_ids": [], "anomalies": [], "children": [],
    }


def reconstruct(events: list[dict[str, Any]], run_status: RunStatus, now: datetime,
                truncated: bool = False) -> dict[str, Any]:
    ordered, multi = order_events(events)
    spans: dict[str, dict[str, Any]] = {}
    first_span_order: list[str] = []
    anomalies: list[dict[str, Any]] = []

    def get(span_id: str, parent: str | None) -> dict[str, Any]:
        node = spans.get(span_id)
        if node is None:
            node = spans[span_id] = _new_span(span_id, parent)
            first_span_order.append(span_id)
        elif node["parent_span_id"] is None and parent is not None and not node["missing"]:
            node["parent_span_id"] = parent
        return node

    for e in ordered:
        spec = spec_for(e["event_type"])
        node = get(e["span_id"], e["parent_span_id"])
        eid = str(e["event_id"])
        if spec.kind in SPAN_KINDS and spec.phase is Phase.START:
            if node["start_event_id"] is not None:
                node["anomalies"].append({"type": "duplicate_start", "event_id": eid})
                continue
            node.update(kind=spec.kind.value, start_event_id=eid, start_time=e["occurred_at"],
                        name=e.get("name") or node["name"], tool_name=e.get("tool_name"),
                        model_name=e.get("model_name"), attempt=e.get("attempt"),
                        retry_of_span_id=e.get("retry_of_span_id"))
        elif spec.kind in SPAN_KINDS and spec.phase is Phase.END:
            if node["end_event_id"] is not None:
                node["anomalies"].append({"type": "multiple_end_events", "event_id": eid})
                continue
            node.update(
                kind=spec.kind.value, end_event_id=eid, end_time=e["occurred_at"],
                duration_ms=e.get("duration_ms"), error_type=e.get("error_type"),
                error_message=e.get("error_message"),
                input_tokens=e.get("input_tokens"), output_tokens=e.get("output_tokens"),
                cost=str(e["computed_cost"]) if e.get("computed_cost") is not None else None,
                status=(SpanStatus.FAILED if spec.outcome is Outcome.FAILURE
                        else SpanStatus.COMPLETED).value,
            )
            node["name"] = node["name"] or e.get("name")
            node["tool_name"] = node["tool_name"] or e.get("tool_name")
            node["model_name"] = node["model_name"] or e.get("model_name")
            node["attempt"] = node["attempt"] or e.get("attempt")
        else:
            node["point_event_ids"].append(eid)

    # Fill in status for spans with no end, flag missing starts, compute durations.
    for node in spans.values():
        if node["end_event_id"] is not None and node["start_event_id"] is None \
                and node["kind"] != Kind.UNKNOWN.value:
            node["start_missing"] = True
        if node["start_event_id"] is not None and node["end_event_id"] is None:
            if run_status is RunStatus.RUNNING:
                node["status"] = SpanStatus.RUNNING.value
            elif run_status in (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.INTERRUPTED):
                node["status"] = SpanStatus.INTERRUPTED.value
                node["anomalies"].append({"type": "never_completed",
                                          "detail": "run ended while span was open"})
            else:
                node["status"] = SpanStatus.UNKNOWN.value
                node["anomalies"].append({"type": "never_completed",
                                          "detail": "no end event and no recent activity"})
            node["open_for_ms"] = max(0.0, (now - node["start_time"]).total_seconds() * 1000)
        if node["duration_ms"] is None and node["start_time"] and node["end_time"]:
            node["duration_ms"] = (node["end_time"] - node["start_time"]).total_seconds() * 1000
        if node["kind"] == Kind.UNKNOWN.value and node["start_event_id"] is None \
                and node["end_event_id"] is None:
            # Only point events reference this span (e.g. heartbeats on a span we never saw start).
            node["start_missing"] = True

    # Missing parents become explicit placeholders.
    for node in list(spans.values()):
        p = node["parent_span_id"]
        if p is not None and p not in spans:
            ph = _new_span(p, None)
            ph.update(missing=True, status=SpanStatus.UNKNOWN.value)
            spans[p] = ph
            first_span_order.append(p)
            anomalies.append({"type": "missing_parent", "span_id": p,
                              "referenced_by": node["span_id"]})

    roots: list[dict[str, Any]] = []
    for sid in first_span_order:
        node = spans[sid]
        p = node["parent_span_id"]
        if p is None or p == sid:
            roots.append(node)
        else:
            spans[p]["children"].append(node)

    # Guard against cycles (malformed parent chains): anything unreachable from a root
    # is attached at the top level and flagged.
    reachable: set[str] = set()
    stack = list(roots)
    while stack:
        n = stack.pop()
        if n["span_id"] in reachable:
            continue
        reachable.add(n["span_id"])
        stack.extend(n["children"])
    for sid in first_span_order:
        if sid not in reachable:
            anomalies.append({"type": "parent_cycle", "span_id": sid})
            node = spans[sid]
            parent = spans.get(node["parent_span_id"] or "")
            if parent is not None:
                parent["children"] = [c for c in parent["children"] if c["span_id"] != sid]
            node["parent_span_id"] = None
            roots.append(node)
            reachable.add(sid)

    retries = [{"span_id": n["span_id"], "attempt": n["attempt"],
                "retry_of_span_id": n["retry_of_span_id"], "name": n["tool_name"]
                or n["model_name"] or n["name"], "status": n["status"]}
               for n in spans.values() if (n["attempt"] or 1) > 1 or n["retry_of_span_id"]]

    return {
        "ordering": {
            "method": "producer_sequence",
            "multi_producer": multi,
            "gaps": find_gaps(ordered),
            "truncated": truncated,
        },
        "events": [str(e["event_id"]) for e in ordered],
        "roots": roots,
        "span_count": len(spans),
        "retries": retries,
        "anomalies": anomalies,
    }

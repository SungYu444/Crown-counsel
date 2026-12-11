"""DB-facing services shared by API routes and background jobs."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.config import Settings
from app.detection import RuleContext, evaluate, suppression_matches
from app.event_types import EventType, Outcome, spec_for
from app.models import Detection, Event, Run, Suppression
from app.reconstruction import RunFacts, RunStatus, derive_run_status, reconstruct
from app.sse import broker

log = logging.getLogger("afr.services")

EVENT_COLUMNS = [c.key for c in Event.__table__.columns]


def money(v: Any) -> str:
    """Fixed-point string for cost estimates (6 dp), e.g. '0.012300'."""
    return format(Decimal(v or 0).quantize(Decimal("0.000001")), "f")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def event_to_dict(e: Event) -> dict[str, Any]:
    d = {c: getattr(e, c) for c in (
        "event_id", "ingest_seq", "schema_version", "agent_id", "session_id", "run_id",
        "trace_id", "span_id", "parent_span_id", "event_type", "kind", "is_known_type", "status",
        "occurred_at", "ingested_at", "sequence_number", "producer_id", "name", "duration_ms",
        "error_type", "error_message", "tool_name", "model_name", "provider", "input_tokens",
        "output_tokens", "cached_tokens", "usage_source", "reported_cost",
        "reported_cost_currency", "computed_cost", "computed_cost_currency", "approval_id",
        "checkpoint_id", "attempt", "retry_of_span_id")}
    d["metadata"] = e.metadata_
    return d


def run_status(run: Run, settings: Settings, now: datetime | None = None) -> RunStatus:
    outcome = spec_for(run.terminal_event_type).outcome if run.terminal_event_type else None
    facts = RunFacts(outcome, run.interrupted, run.last_event_at, run.last_ingested_at)
    return derive_run_status(facts, now or utcnow(), settings.run_stale_after_s)


def run_to_dict(run: Run, settings: Settings, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    status = run_status(run, settings, now)
    end = run.ended_at
    start = run.started_at or run.first_event_at
    duration_ms = ((end or (now if status is RunStatus.RUNNING else run.last_event_at)) - start
                   ).total_seconds() * 1000
    return {
        "run_id": run.run_id, "agent_id": run.agent_id, "session_id": run.session_id,
        "trace_id": run.trace_id, "name": run.name, "status": status.value,
        "started_at": run.started_at, "ended_at": run.ended_at,
        "start_missing": run.started_at is None,
        "first_event_at": run.first_event_at, "last_event_at": run.last_event_at,
        "duration_ms": max(0.0, duration_ms), "event_count": run.event_count,
        "error_count": run.error_count, "tool_call_count": run.tool_call_count,
        "model_call_count": run.model_call_count, "input_tokens": run.input_tokens,
        "output_tokens": run.output_tokens, "cached_tokens": run.cached_tokens,
        "estimated_cost": money(run.estimated_cost), "unpriced_model_calls": run.unpriced_model_calls,
        "terminal_event_type": run.terminal_event_type,
        "terminal_event_id": str(run.terminal_event_id) if run.terminal_event_id else None,
        "interrupted_evidence_event_id": str(run.interrupted_evidence_event_id)
        if run.interrupted_evidence_event_id else None,
        "is_demo": run.is_demo,
        "parent_agent_id": run.parent_agent_id,
        "parent_run_id": run.parent_run_id,
        "orchestration_id": run.orchestration_id,
        "role": run.role,
    }


def load_run_events(db: Session, run_id: str, limit: int) -> tuple[list[dict[str, Any]], bool]:
    rows = db.execute(select(Event).where(Event.run_id == run_id)
                      .order_by(Event.ingest_seq).limit(limit + 1)).scalars().all()
    truncated = len(rows) > limit
    return [event_to_dict(e) for e in rows[:limit]], truncated


def reconstruct_run(db: Session, run: Run, settings: Settings) -> dict[str, Any]:
    events, truncated = load_run_events(db, run.run_id, settings.max_reconstruct_events)
    now = utcnow()
    status = run_status(run, settings, now)
    return reconstruct(events, status, now, truncated)


def analyze_run(db: Session, run: Run, settings: Settings) -> int:
    events, _ = load_run_events(db, run.run_id, settings.max_reconstruct_events)
    from app.reconstruction import order_events
    ordered, _ = order_events(events)
    now = utcnow()
    ctx = RuleContext(run.run_id, run.agent_id, ordered, run_status(run, settings, now), now,
                      settings.thresholds())
    findings = evaluate(ctx)
    sups = [{"id": s.id, "rule_id": s.rule_id, "agent_id": s.agent_id, "tool_name": s.tool_name,
             "expires_at": s.expires_at} for s in db.execute(select(Suppression)).scalars()]
    n_new = 0
    for f in findings:
        sup = next((s["id"] for s in sups if suppression_matches(s, f, run.agent_id, now)), None)
        values = dict(fingerprint=f.fingerprint(run.run_id), rule_id=f.rule_id, run_id=run.run_id,
                      agent_id=run.agent_id, severity=f.severity.value, title=f.title[:300],
                      explanation=f.explanation, suggestion=f.suggestion,
                      evidence_event_ids=f.evidence_event_ids, details=f.details,
                      suppressed_by=sup)
        stmt = pg_insert(Detection).values(**values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["fingerprint"],
            set_={k: stmt.excluded[k] for k in ("severity", "title", "explanation", "suggestion",
                                                 "evidence_event_ids", "details",
                                                 "suppressed_by")}
            | {"last_seen_at": text("now()")},
        ).returning(text("(xmax = 0) AS inserted"))
        if db.execute(stmt).scalar():
            n_new += 1
    db.commit()
    return n_new


def analyze_recent(db: Session, settings: Settings, max_runs: int = 200) -> int:
    since = utcnow() - timedelta(hours=settings.detection_lookback_hours)
    runs = db.execute(select(Run).where(Run.last_ingested_at >= since)
                      .order_by(Run.last_ingested_at.desc()).limit(max_runs)).scalars().all()
    total = 0
    for r in runs:
        total += analyze_run(db, r, settings)
    if total:
        broker.publish({"type": "detections", "count": total})
    return total


def apply_retention(db: Session, settings: Settings) -> dict[str, int]:
    cutoff = utcnow() - timedelta(days=settings.retention_days)
    old_runs = select(Run.run_id).where(Run.last_event_at < cutoff)
    ev = db.execute(delete(Event).where(Event.run_id.in_(old_runs)))
    # Lifecycle events don't belong to a projected run; delete by age.
    lc = db.execute(delete(Event).where(Event.occurred_at < cutoff,
                                        Event.run_id.notin_(select(Run.run_id))))
    det = db.execute(delete(Detection).where(Detection.run_id.in_(old_runs)))
    rn = db.execute(delete(Run).where(Run.last_event_at < cutoff))
    db.commit()
    return {"events": ev.rowcount + lc.rowcount, "detections": det.rowcount, "runs": rn.rowcount}


def approval_states(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Derive approval state per approval_id from APPROVAL_* events (informational only)."""
    out: dict[str, dict[str, Any]] = {}
    for e in sorted(events, key=lambda x: (x["occurred_at"], x["sequence_number"])):
        aid = e["approval_id"]
        sp = spec_for(e["event_type"])
        a = out.setdefault(aid, {
            "approval_id": aid, "run_id": e["run_id"], "agent_id": e["agent_id"],
            "state": "PENDING", "requested_action": None, "requested_at": None,
            "decided_at": None, "decision_metadata": None, "request_event_id": None,
            "decision_event_id": None, "request_missing": True,
        })
        md = e.get("metadata") or {}
        if e["event_type"] == EventType.APPROVAL_REQUESTED.value:
            a.update(requested_at=e["occurred_at"], request_event_id=str(e["event_id"]),
                     requested_action=md.get("action"), request_missing=False)
        elif sp.outcome in (Outcome.SUCCESS, Outcome.FAILURE):
            if sp.outcome is Outcome.SUCCESS:
                state = "APPROVED"
            else:
                reason = str(md.get("reason") or "").lower()
                state = {"expired": "EXPIRED", "cancelled": "CANCELLED",
                         "canceled": "CANCELLED"}.get(reason, "DENIED")
            a.update(state=state, decided_at=e["occurred_at"],
                     decision_event_id=str(e["event_id"]),
                     decision_metadata={k: v for k, v in md.items() if k != "action"})
    for a in out.values():
        if a["requested_at"] and a["decided_at"]:
            a["wait_ms"] = (a["decided_at"] - a["requested_at"]).total_seconds() * 1000
        elif a["requested_at"]:
            a["wait_ms"] = (utcnow() - a["requested_at"]).total_seconds() * 1000
        else:
            a["wait_ms"] = None
    return list(out.values())

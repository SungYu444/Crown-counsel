"""Read-only query API (read scope). All list endpoints are bounded and paginated."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from app.auth import Principal, Scope, require
from app.config import get_settings
from app.db import get_db
from app.errors import ApiError
from app.event_types import (
    EVENT_TYPE_SPECS,
    EventType,
    Kind,
    Outcome,
    Phase,
    types_where,
)
from app.models import Detection, Event, Pricing, Run, Suppression
from app.reconstruction import RunStatus, order_events
from app.services import (
    money,
    analyze_run,
    approval_states,
    event_to_dict,
    reconstruct_run,
    run_status,
    run_to_dict,
    utcnow,
)

router = APIRouter(prefix="/api", tags=["read"])
READ = Depends(require(Scope.READ))


def _limit(limit: int | None, default: int = 50) -> int:
    cap = get_settings().max_query_limit
    if limit is None:
        return default
    if limit < 1 or limit > cap:
        raise ApiError(400, "invalid_limit", f"limit must be between 1 and {cap}")
    return limit


def _enc(obj: Any) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj, default=str).encode()).decode()


def _dec(cursor: str | None) -> Any:
    if not cursor:
        return None
    try:
        return json.loads(base64.urlsafe_b64decode(cursor.encode()))
    except Exception:
        raise ApiError(400, "invalid_cursor", "cursor is malformed") from None


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _get_run(db: Session, run_id: str) -> Run:
    run = db.get(Run, run_id)
    if run is None:
        raise ApiError(404, "not_found", "run not found")
    return run


# --------------------------------------------------------------------------- meta

@router.get("/meta/event-types")
def event_types(_: Principal = READ) -> dict[str, Any]:
    return {"event_types": [{"type": t.value, "kind": s.kind.value, "phase": s.phase.value,
                             "outcome": s.outcome.value, "status": s.status.value}
                            for t, s in EVENT_TYPE_SPECS.items()]}


@router.get("/settings")
def settings_view(_: Principal = READ) -> dict[str, Any]:
    s = get_settings()
    return {
        "thresholds": s.thresholds(),
        "limits": {"max_request_bytes": s.max_request_bytes,
                   "max_batch_events": s.max_batch_events,
                   "max_metadata_bytes": s.max_metadata_bytes,
                   "max_query_limit": s.max_query_limit,
                   "max_reconstruct_events": s.max_reconstruct_events,
                   "rate_limit_per_second": s.rate_limit_per_second,
                   "rate_limit_burst": s.rate_limit_burst},
        "retention_days": s.retention_days,
        "detection": {"enabled": s.detection_enabled, "interval_s": s.detection_interval_s},
        "environment": s.environment,
    }


# --------------------------------------------------------------------------- overview

@router.get("/overview")
def overview(_: Principal = READ, db: Session = Depends(get_db),
             include_demo: bool = True) -> dict[str, Any]:
    s = get_settings()
    now = utcnow()
    stale = now - timedelta(seconds=s.run_stale_after_s)
    demo_filter = [] if include_demo else [Run.is_demo.is_(False)]
    open_ = and_(Run.terminal_event_type.is_(None), Run.interrupted.is_(False))
    active_expr = and_(open_, func.least(Run.last_event_at, Run.last_ingested_at) >= stale)
    row = db.execute(select(
        func.count().label("total"),
        func.count().filter(active_expr).label("active"),
        func.count().filter(Run.terminal_event_type == EventType.RUN_COMPLETED.value)
        .label("completed"),
        func.count().filter(and_(Run.terminal_event_type == EventType.RUN_FAILED.value,
                                 Run.interrupted.is_(False))).label("failed"),
        func.count().filter(and_(Run.interrupted.is_(True),
                                 or_(Run.terminal_event_type.is_(None),
                                     Run.terminal_event_type != EventType.RUN_COMPLETED.value)))
        .label("interrupted"),
        func.count().filter(and_(open_, func.least(Run.last_event_at, Run.last_ingested_at)
                                 < stale)).label("unknown"),
        func.count(func.distinct(Run.agent_id)).label("agents"),
        func.count(func.distinct(Run.agent_id)).filter(active_expr).label("active_agents"),
        func.coalesce(func.sum(Run.input_tokens), 0).label("input_tokens"),
        func.coalesce(func.sum(Run.output_tokens), 0).label("output_tokens"),
        func.coalesce(func.sum(Run.cached_tokens), 0).label("cached_tokens"),
        func.coalesce(func.sum(Run.estimated_cost), 0).label("estimated_cost"),
        func.coalesce(func.sum(Run.unpriced_model_calls), 0).label("unpriced"),
    ).where(*demo_filter)).one()
    recent_errors = db.execute(
        select(Event).where(Event.event_type.in_(types_where(outcome=Outcome.FAILURE,
                                                             phase=Phase.END)))
        .order_by(Event.ingest_seq.desc()).limit(10)).scalars().all()
    pending = _approvals(db, None, None, 200)
    pending = [a for a in pending if a["state"] == "PENDING"]
    detections = db.execute(select(func.count()).select_from(Detection)
                            .where(Detection.suppressed_by.is_(None))).scalar_one()
    return {
        "runs": {"total": row.total, "active": row.active, "completed": row.completed,
                 "failed": row.failed, "interrupted": row.interrupted, "unknown": row.unknown},
        "agents": {"total": row.agents, "active": row.active_agents},
        "tokens": {"input": int(row.input_tokens), "output": int(row.output_tokens),
                   "cached": int(row.cached_tokens)},
        "estimated_cost": money(row.estimated_cost), "unpriced_model_calls": row.unpriced,
        "cost_note": "Estimated from the pricing registry; not billed amounts.",
        "recent_errors": [_event_summary(e) for e in recent_errors],
        "pending_approvals": pending[:10], "pending_approval_count": len(pending),
        "open_detections": detections,
    }


def _event_summary(e: Event) -> dict[str, Any]:
    return {"event_id": str(e.event_id), "event_type": e.event_type, "run_id": e.run_id,
            "agent_id": e.agent_id, "occurred_at": e.occurred_at, "tool_name": e.tool_name,
            "model_name": e.model_name, "name": e.name, "error_type": e.error_type,
            "error_message": e.error_message, "status": e.status}


# --------------------------------------------------------------------------- agents

@router.get("/agents")
def agents(_: Principal = READ, db: Session = Depends(get_db),
           limit: int | None = None) -> dict[str, Any]:
    lim = _limit(limit, 100)
    s = get_settings()
    stale = utcnow() - timedelta(seconds=s.run_stale_after_s)
    active = and_(Run.terminal_event_type.is_(None), Run.interrupted.is_(False),
                  func.least(Run.last_event_at, Run.last_ingested_at) >= stale)
    rows = db.execute(select(
        Run.agent_id, func.count().label("runs"),
        func.count().filter(active).label("active_runs"),
        func.count().filter(and_(Run.terminal_event_type == EventType.RUN_FAILED.value,
                                 Run.interrupted.is_(False))).label("failed_runs"),
        func.sum(Run.error_count).label("errors"),
        func.sum(Run.input_tokens + Run.output_tokens + Run.cached_tokens).label("tokens"),
        func.sum(Run.estimated_cost).label("estimated_cost"),
        func.max(Run.last_event_at).label("last_seen"),
        func.bool_or(Run.is_demo).label("is_demo"),
    ).group_by(Run.agent_id).order_by(func.max(Run.last_event_at).desc()).limit(lim)).all()
    return {"items": [{"agent_id": r.agent_id, "runs": r.runs, "active_runs": r.active_runs,
                       "failed_runs": r.failed_runs, "errors": int(r.errors or 0),
                       "tokens": int(r.tokens or 0), "estimated_cost": money(r.estimated_cost),
                       "last_seen": r.last_seen, "is_demo": bool(r.is_demo)} for r in rows]}


@router.get("/agents/{agent_id}")
def agent_detail(agent_id: str, _: Principal = READ,
                 db: Session = Depends(get_db)) -> dict[str, Any]:
    s = get_settings()
    runs = db.execute(select(Run).where(Run.agent_id == agent_id)
                      .order_by(Run.last_event_at.desc()).limit(50)).scalars().all()
    if not runs:
        raise ApiError(404, "not_found", "agent not found")
    now = utcnow()
    tools = db.execute(select(
        Event.tool_name, func.count().label("calls"),
        func.count().filter(Event.event_type == EventType.TOOL_CALL_FAILED.value).label("failed"),
        func.avg(Event.duration_ms).label("avg_ms"))
        .where(Event.agent_id == agent_id,
               Event.event_type.in_(types_where(kind=Kind.TOOL_CALL, phase=Phase.END)))
        .group_by(Event.tool_name).order_by(func.count().desc()).limit(50)).all()
    lifecycle = db.execute(select(Event).where(
        Event.agent_id == agent_id, Event.kind == Kind.AGENT.value)
        .order_by(Event.occurred_at.desc()).limit(20)).scalars().all()
    return {
        "agent_id": agent_id,
        "runs": [run_to_dict(r, s, now) for r in runs],
        "tools": [{"tool_name": t.tool_name, "calls": t.calls, "failed": t.failed,
                   "avg_ms": float(t.avg_ms) if t.avg_ms is not None else None} for t in tools],
        "lifecycle": [_event_summary(e) | {"producer_id": str(e.producer_id or "")}
                      for e in lifecycle],
    }


# --------------------------------------------------------------------------- sessions

@router.get("/sessions")
def sessions(_: Principal = READ, db: Session = Depends(get_db), agent_id: str | None = None,
             limit: int | None = None) -> dict[str, Any]:
    lim = _limit(limit, 100)
    q = select(Run.session_id, func.count().label("runs"),
               func.array_agg(func.distinct(Run.agent_id)).label("agents"),
               func.min(Run.first_event_at).label("first"),
               func.max(Run.last_event_at).label("last"),
               func.sum(Run.error_count).label("errors"),
               func.sum(Run.estimated_cost).label("cost"),
               func.bool_or(Run.is_demo).label("is_demo"))
    if agent_id:
        q = q.where(Run.agent_id == agent_id)
    rows = db.execute(q.group_by(Run.session_id).order_by(func.max(Run.last_event_at).desc())
                      .limit(lim)).all()
    return {"items": [{"session_id": r.session_id, "runs": r.runs, "agents": r.agents[:20],
                       "first_event_at": r.first, "last_event_at": r.last,
                       "errors": int(r.errors or 0), "estimated_cost": money(r.cost),
                       "is_demo": bool(r.is_demo)} for r in rows]}


# --------------------------------------------------------------------------- runs

@router.get("/runs")
def runs(_: Principal = READ, db: Session = Depends(get_db), agent_id: str | None = None,
         session_id: str | None = None, status: RunStatus | None = None,
         include_demo: bool = True, limit: int | None = None,
         cursor: str | None = None) -> dict[str, Any]:
    s = get_settings()
    lim = _limit(limit)
    q = select(Run)
    if agent_id:
        q = q.where(Run.agent_id == agent_id)
    if session_id:
        q = q.where(Run.session_id == session_id)
    if not include_demo:
        q = q.where(Run.is_demo.is_(False))
    if status is not None:
        stale = utcnow() - timedelta(seconds=s.run_stale_after_s)
        activity = func.least(Run.last_event_at, Run.last_ingested_at)
        open_ = and_(Run.terminal_event_type.is_(None), Run.interrupted.is_(False))
        q = q.where({
            RunStatus.COMPLETED: Run.terminal_event_type == EventType.RUN_COMPLETED.value,
            RunStatus.FAILED: and_(Run.terminal_event_type == EventType.RUN_FAILED.value,
                                   Run.interrupted.is_(False)),
            RunStatus.INTERRUPTED: and_(Run.interrupted.is_(True), or_(
                Run.terminal_event_type.is_(None),
                Run.terminal_event_type != EventType.RUN_COMPLETED.value)),
            RunStatus.RUNNING: and_(open_, activity >= stale),
            RunStatus.UNKNOWN: and_(open_, activity < stale),
        }[status])
    c = _dec(cursor)
    if c:
        ts = _ts(c["t"])
        q = q.where(or_(Run.last_event_at < ts, and_(Run.last_event_at == ts, Run.run_id < c["r"])))
    rows = db.execute(q.order_by(Run.last_event_at.desc(), Run.run_id.desc())
                      .limit(lim + 1)).scalars().all()
    now = utcnow()
    nxt = _enc({"t": rows[lim - 1].last_event_at.isoformat(), "r": rows[lim - 1].run_id}) \
        if len(rows) > lim else None
    return {"items": [run_to_dict(r, s, now) for r in rows[:lim]], "next_cursor": nxt}


@router.get("/runs/{run_id}")
def run_detail(run_id: str, _: Principal = READ, db: Session = Depends(get_db)) -> dict[str, Any]:
    s = get_settings()
    run = _get_run(db, run_id)
    out = run_to_dict(run, s)
    dets = db.execute(select(Detection).where(Detection.run_id == run_id)
                      .order_by(Detection.detected_at.desc()).limit(100)).scalars().all()
    out["detections"] = [_detection(d) for d in dets]
    out["approvals"] = _approvals(db, run_id, None, 200)
    out["checkpoints"] = _checkpoints(db, run_id, None, 100)
    return out


@router.get("/runs/{run_id}/tree")
def run_tree(run_id: str, _: Principal = READ, db: Session = Depends(get_db)) -> dict[str, Any]:
    run = _get_run(db, run_id)
    return reconstruct_run(db, run, get_settings())


@router.get("/runs/{run_id}/timeline")
def run_timeline(run_id: str, _: Principal = READ, db: Session = Depends(get_db),
                 offset: int = Query(0, ge=0), limit: int | None = None,
                 event_type: list[str] | None = Query(None),
                 q: str | None = Query(None, max_length=200)) -> dict[str, Any]:
    """Events of a run in reconstructed execution order (used by replay). Read-only."""
    lim = _limit(limit, 200)
    run = _get_run(db, run_id)
    s = get_settings()
    rows = db.execute(select(Event).where(Event.run_id == run_id).order_by(Event.ingest_seq)
                      .limit(s.max_reconstruct_events + 1)).scalars().all()
    truncated = len(rows) > s.max_reconstruct_events
    evs = [event_to_dict(e) for e in rows[:s.max_reconstruct_events]]
    ordered, multi = order_events(evs)
    for i, e in enumerate(ordered):
        e["position"] = i
    from app.reconstruction import find_gaps
    gaps = find_gaps(ordered)
    if event_type:
        ordered = [e for e in ordered if e["event_type"] in set(event_type)]
    if q:
        ql = q.lower()
        ordered = [e for e in ordered if any(ql in str(e.get(k) or "").lower() for k in (
            "event_type", "name", "tool_name", "model_name", "error_type", "error_message",
            "event_id", "span_id"))]
    page = ordered[offset:offset + lim]
    return {"run_id": run_id, "status": run_status(run, s).value, "total": len(ordered),
            "offset": offset, "items": page, "gaps": gaps, "multi_producer": multi,
            "truncated": truncated}


@router.post("/runs/{run_id}/analyze")
def run_analyze(run_id: str, _: Principal = READ, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Evaluate detection rules now (deterministic, read-only w.r.t. events)."""
    run = _get_run(db, run_id)
    new = analyze_run(db, run, get_settings())
    return {"new_detections": new}


# --------------------------------------------------------------------------- events/search

@router.get("/events")
def search_events(_: Principal = READ, db: Session = Depends(get_db),
                  agent_id: str | None = None, run_id: str | None = None,
                  session_id: str | None = None, event_type: list[str] | None = Query(None),
                  tool_name: str | None = None, model_name: str | None = None,
                  status: str | None = None, error_type: str | None = None,
                  since: datetime | None = None, until: datetime | None = None,
                  q: str | None = Query(None, max_length=200),
                  limit: int | None = None, cursor: str | None = None) -> dict[str, Any]:
    lim = _limit(limit)
    qy = select(Event)
    for col, val in ((Event.agent_id, agent_id), (Event.run_id, run_id),
                     (Event.session_id, session_id), (Event.tool_name, tool_name),
                     (Event.model_name, model_name), (Event.status, status),
                     (Event.error_type, error_type)):
        if val:
            qy = qy.where(col == val)
    if event_type:
        qy = qy.where(Event.event_type.in_(event_type))
    if since:
        qy = qy.where(Event.occurred_at >= since)
    if until:
        qy = qy.where(Event.occurred_at < until)
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        qy = qy.where(or_(Event.error_message.ilike(like), Event.name.ilike(like),
                          Event.tool_name.ilike(like), Event.error_type.ilike(like)))
    c = _dec(cursor)
    if c is not None:
        qy = qy.where(Event.ingest_seq < int(c))
    rows = db.execute(qy.order_by(Event.ingest_seq.desc()).limit(lim + 1)).scalars().all()
    nxt = _enc(rows[lim - 1].ingest_seq) if len(rows) > lim else None
    return {"items": [event_to_dict(e) for e in rows[:lim]], "next_cursor": nxt,
            "order": "ingestion_desc"}


@router.get("/events/{event_id}")
def get_event(event_id: str, _: Principal = READ, db: Session = Depends(get_db)) -> dict[str, Any]:
    import uuid
    try:
        eid = uuid.UUID(event_id)
    except ValueError:
        raise ApiError(400, "bad_request", "event_id must be a UUID") from None
    e = db.get(Event, eid)
    if e is None:
        raise ApiError(404, "not_found", "event not found")
    return event_to_dict(e)


# --------------------------------------------------------------------------- tools & errors

@router.get("/tool-calls")
def tool_calls(_: Principal = READ, db: Session = Depends(get_db), agent_id: str | None = None,
               since_hours: int = Query(24 * 7, ge=1, le=24 * 365)) -> dict[str, Any]:
    since = utcnow() - timedelta(hours=since_hours)
    end_types = types_where(kind=Kind.TOOL_CALL, phase=Phase.END)
    q = select(Event.tool_name, func.count().label("calls"),
               func.count().filter(Event.event_type == EventType.TOOL_CALL_FAILED.value)
               .label("failed"),
               func.avg(Event.duration_ms).label("avg_ms"),
               func.percentile_cont(0.95).within_group(Event.duration_ms).label("p95_ms"),
               func.max(Event.duration_ms).label("max_ms"),
               func.count(func.distinct(Event.run_id)).label("runs")
               ).where(Event.event_type.in_(end_types), Event.occurred_at >= since)
    if agent_id:
        q = q.where(Event.agent_id == agent_id)
    rows = db.execute(q.group_by(Event.tool_name).order_by(func.count().desc()).limit(200)).all()
    open_q = text("""
      SELECT s.event_id, s.tool_name, s.run_id, s.agent_id, s.occurred_at FROM events s
      WHERE s.kind = 'tool_call' AND s.event_type = :start AND s.occurred_at >= :since
        AND NOT EXISTS (SELECT 1 FROM events e WHERE e.run_id = s.run_id
                        AND e.span_id = s.span_id AND e.event_type = ANY(:ends))
      ORDER BY s.occurred_at DESC LIMIT 50""")
    open_rows = db.execute(open_q, {"start": EventType.TOOL_CALL_STARTED.value, "since": since,
                                    "ends": end_types}).all()
    return {"items": [{"tool_name": r.tool_name, "calls": r.calls, "failed": r.failed,
                       "failure_rate": (r.failed / r.calls) if r.calls else 0,
                       "avg_ms": _f(r.avg_ms), "p95_ms": _f(r.p95_ms), "max_ms": _f(r.max_ms),
                       "runs": r.runs} for r in rows],
            "open_calls": [{"event_id": str(r.event_id), "tool_name": r.tool_name,
                            "run_id": r.run_id, "agent_id": r.agent_id,
                            "started_at": r.occurred_at} for r in open_rows],
            "window_hours": since_hours}


def _f(v: Any) -> float | None:
    return float(v) if v is not None else None


@router.get("/errors")
def errors(_: Principal = READ, db: Session = Depends(get_db), agent_id: str | None = None,
           run_id: str | None = None, error_type: str | None = None,
           limit: int | None = None, cursor: str | None = None) -> dict[str, Any]:
    lim = _limit(limit)
    fail_types = [t for t, sp in EVENT_TYPE_SPECS.items()
                  if sp.is_failure and sp.kind is not Kind.APPROVAL]
    base = select(Event).where(or_(Event.event_type.in_([t.value for t in fail_types]),
                                   Event.event_type == EventType.WARNING.value))
    for col, val in ((Event.agent_id, agent_id), (Event.run_id, run_id),
                     (Event.error_type, error_type)):
        if val:
            base = base.where(col == val)
    c = _dec(cursor)
    q = base.where(Event.ingest_seq < int(c)) if c is not None else base
    rows = db.execute(q.order_by(Event.ingest_seq.desc()).limit(lim + 1)).scalars().all()
    groups = db.execute(
        select(Event.error_type, Event.event_type, func.count().label("n"),
               func.max(Event.occurred_at).label("last"))
        .where(base.whereclause).group_by(Event.error_type, Event.event_type)
        .order_by(func.count().desc()).limit(50)).all()
    return {"items": [event_to_dict(e) for e in rows[:lim]],
            "next_cursor": _enc(rows[lim - 1].ingest_seq) if len(rows) > lim else None,
            "groups": [{"error_type": g.error_type, "event_type": g.event_type, "count": g.n,
                        "last_seen": g.last} for g in groups]}


# --------------------------------------------------------------------------- detections

def _detection(d: Detection) -> dict[str, Any]:
    return {"id": d.id, "rule_id": d.rule_id, "run_id": d.run_id, "agent_id": d.agent_id,
            "severity": d.severity, "title": d.title, "explanation": d.explanation,
            "suggestion": d.suggestion, "evidence_event_ids": d.evidence_event_ids,
            "details": d.details, "detected_at": d.detected_at, "last_seen_at": d.last_seen_at,
            "suppressed_by": d.suppressed_by}


@router.get("/detections")
def detections(_: Principal = READ, db: Session = Depends(get_db), run_id: str | None = None,
               agent_id: str | None = None, rule_id: str | None = None,
               include_suppressed: bool = False, limit: int | None = None) -> dict[str, Any]:
    lim = _limit(limit)
    q = select(Detection)
    for col, val in ((Detection.run_id, run_id), (Detection.agent_id, agent_id),
                     (Detection.rule_id, rule_id)):
        if val:
            q = q.where(col == val)
    if not include_suppressed:
        q = q.where(Detection.suppressed_by.is_(None))
    rows = db.execute(q.order_by(Detection.last_seen_at.desc()).limit(lim)).scalars().all()
    return {"items": [_detection(d) for d in rows]}


@router.get("/rules")
def rules(_: Principal = READ, db: Session = Depends(get_db)) -> dict[str, Any]:
    from app.detection import RULES
    sups = db.execute(select(Suppression).order_by(Suppression.id)).scalars().all()
    return {"rules": [{"rule_id": k, "description": v[0]} for k, v in RULES.items()],
            "thresholds": get_settings().thresholds(),
            "suppressions": [{"id": s.id, "rule_id": s.rule_id, "agent_id": s.agent_id,
                              "tool_name": s.tool_name, "reason": s.reason,
                              "created_at": s.created_at, "expires_at": s.expires_at}
                             for s in sups]}


# --------------------------------------------------------------------------- costs

@router.get("/costs")
def costs(_: Principal = READ, db: Session = Depends(get_db),
          since_days: int = Query(30, ge=1, le=3650), agent_id: str | None = None,
          include_demo: bool = True) -> dict[str, Any]:
    since = utcnow() - timedelta(days=since_days)
    end_types = types_where(kind=Kind.MODEL_CALL, phase=Phase.END)
    filt = [Event.event_type.in_(end_types), Event.occurred_at >= since]
    if agent_id:
        filt.append(Event.agent_id == agent_id)
    if not include_demo:
        filt.append(Event.run_id.notin_(select(Run.run_id).where(Run.is_demo.is_(True))))

    def agg(*cols):
        return [*cols, func.count().label("calls"),
                func.coalesce(func.sum(Event.input_tokens), 0).label("input"),
                func.coalesce(func.sum(Event.output_tokens), 0).label("output"),
                func.coalesce(func.sum(Event.cached_tokens), 0).label("cached"),
                func.coalesce(func.sum(Event.computed_cost), 0).label("cost"),
                func.count().filter(Event.computed_cost.is_(None)).label("unpriced"),
                func.count().filter(Event.usage_source == "provider_reported").label("reported"),
                func.count().filter(Event.usage_source == "estimated").label("estimated"),
                func.count().filter(or_(Event.usage_source.is_(None),
                                        Event.usage_source == "unknown")).label("unknown")]

    def rows(group_cols, order=None, lim=100):
        q = select(*agg(*group_cols)).where(*filt).group_by(*group_cols)
        q = q.order_by(order if order is not None else func.sum(Event.computed_cost)
                       .desc().nulls_last()).limit(lim)
        return db.execute(q).all()

    def shape(r, **extra):
        return extra | {"calls": r.calls, "input_tokens": int(r.input),
                        "output_tokens": int(r.output), "cached_tokens": int(r.cached),
                        "estimated_cost": money(r.cost), "unpriced_calls": r.unpriced,
                        "usage_source": {"provider_reported": r.reported,
                                         "estimated": r.estimated, "unknown": r.unknown}}

    day = func.date_trunc("day", Event.occurred_at).label("day")
    currencies = db.execute(select(func.distinct(Event.computed_cost_currency))
                            .where(*filt, Event.computed_cost_currency.isnot(None))).scalars().all()
    return {
        "window_days": since_days,
        "is_estimate": True,
        "currencies": currencies,
        "note": "Estimates from the pricing registry. Not billed amounts. Calls without "
                "token data or without a matching price are counted as unpriced.",
        "by_agent": [shape(r, agent_id=r.agent_id) for r in rows([Event.agent_id])],
        "by_model": [shape(r, provider=r.provider, model_name=r.model_name)
                     for r in rows([Event.provider, Event.model_name])],
        "by_run": [shape(r, run_id=r.run_id, agent_id=r.agent_id)
                   for r in rows([Event.run_id, Event.agent_id], lim=50)],
        "by_day": [shape(r, day=r.day) for r in rows([day], order=day.asc(), lim=400)],
    }


@router.get("/pricing")
def pricing(_: Principal = READ, db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.execute(select(Pricing).order_by(Pricing.provider, Pricing.model,
                                               Pricing.effective_from.desc())).scalars().all()
    return {"items": [{"id": p.id, "provider": p.provider, "model": p.model,
                       "currency": p.currency, "effective_from": p.effective_from,
                       "input_per_mtok": str(p.input_per_mtok),
                       "output_per_mtok": str(p.output_per_mtok),
                       "cached_input_per_mtok": str(p.cached_input_per_mtok)
                       if p.cached_input_per_mtok is not None else None,
                       "source": p.source} for p in rows]}


# --------------------------------------------------------------------------- approvals/checkpoints

def _approvals(db: Session, run_id: str | None, agent_id: str | None,
               limit: int) -> list[dict[str, Any]]:
    q = select(Event).where(Event.kind == Kind.APPROVAL.value)
    if run_id:
        q = q.where(Event.run_id == run_id)
    if agent_id:
        q = q.where(Event.agent_id == agent_id)
    rows = db.execute(q.order_by(Event.ingest_seq.desc()).limit(limit * 3)).scalars().all()
    states = approval_states([event_to_dict(e) for e in rows])
    states.sort(key=lambda a: a["requested_at"] or a["decided_at"] or
                datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    return states[:limit]


@router.get("/approvals")
def approvals(_: Principal = READ, db: Session = Depends(get_db), run_id: str | None = None,
              agent_id: str | None = None, state: str | None = None,
              limit: int | None = None) -> dict[str, Any]:
    items = _approvals(db, run_id, agent_id, _limit(limit, 100))
    if state:
        items = [a for a in items if a["state"] == state.upper()]
    return {"items": items,
            "note": "Informational records reported by agents. The flight recorder does not "
                    "grant or deny approvals."}


def _checkpoints(db: Session, run_id: str | None, agent_id: str | None,
                 limit: int) -> list[dict[str, Any]]:
    q = select(Event).where(Event.event_type == EventType.CHECKPOINT_CREATED.value)
    if run_id:
        q = q.where(Event.run_id == run_id)
    if agent_id:
        q = q.where(Event.agent_id == agent_id)
    rows = db.execute(q.order_by(Event.occurred_at.desc()).limit(limit)).scalars().all()
    out = []
    for e in rows:
        md = e.metadata_ or {}
        out.append({"checkpoint_id": e.checkpoint_id, "event_id": str(e.event_id),
                    "run_id": e.run_id, "agent_id": e.agent_id, "created_at": e.occurred_at,
                    "storage_ref": md.get("storage_ref"), "state_version": md.get("state_version"),
                    "integrity_hash": md.get("integrity_hash"), "size_bytes": md.get("size_bytes"),
                    "restorable": None,
                    "restore_note": "The recorder stores checkpoint metadata only and cannot "
                                    "restore agents."})
    return out


@router.get("/checkpoints")
def checkpoints(_: Principal = READ, db: Session = Depends(get_db), run_id: str | None = None,
                agent_id: str | None = None, limit: int | None = None) -> dict[str, Any]:
    return {"items": _checkpoints(db, run_id, agent_id, _limit(limit, 100))}


__all__ = ["router"]

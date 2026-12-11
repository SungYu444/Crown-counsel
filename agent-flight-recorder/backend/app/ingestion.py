"""Validation + idempotent persistence + incremental run projection.

Cheap by design: no rule evaluation happens here.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.config import Settings
from app.costs import compute_cost, find_price, pricing_cache
from app.errors import _clean_validation
from app.event_types import EventType, Kind, Outcome, Phase, is_known, spec_for
from app.models import Event, RegisteredAgent, Run
from app.redaction import redact_text, redact_value
from app.schemas.events import EventIn, EventResult, IngestResponse
from app.sse import broker

ERROR_MESSAGE_MAX = 2000


def _payload_hash(raw: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(raw, sort_keys=True, default=str).encode()).hexdigest()


def _to_row(ev: EventIn, raw: dict[str, Any], settings: Settings, prices) -> dict[str, Any]:
    spec = spec_for(ev.event_type)
    metadata = redact_value(ev.metadata)
    if len(json.dumps(metadata, default=str)) > settings.max_metadata_bytes:
        raise ValueError(f"metadata exceeds {settings.max_metadata_bytes} bytes")
    tu = ev.token_usage
    row: dict[str, Any] = {
        "event_id": ev.event_id,
        "schema_version": ev.schema_version,
        "agent_id": ev.agent_id,
        "session_id": ev.session_id,
        "run_id": ev.run_id,
        "trace_id": ev.trace_id,
        "span_id": ev.span_id,
        "parent_span_id": ev.parent_span_id,
        "event_type": ev.event_type,
        "kind": spec.kind.value,
        "is_known_type": is_known(ev.event_type),
        "status": ev.status.value,
        "occurred_at": ev.timestamp.astimezone(timezone.utc),
        "sequence_number": ev.sequence_number,
        "producer_id": ev.producer_id,
        "name": ev.name,
        "duration_ms": ev.duration_ms,
        "error_type": ev.error_type,
        "error_message": redact_text(ev.error_message)[:ERROR_MESSAGE_MAX]
        if ev.error_message else None,
        "tool_name": ev.tool_name,
        "model_name": ev.model_name,
        "provider": ev.provider,
        "input_tokens": tu.input_tokens if tu else None,
        "output_tokens": tu.output_tokens if tu else None,
        "cached_tokens": tu.cached_tokens if tu else None,
        "usage_source": tu.source if tu else None,
        "reported_cost": ev.estimated_cost.amount if ev.estimated_cost else None,
        "reported_cost_currency": ev.estimated_cost.currency if ev.estimated_cost else None,
        "computed_cost": None,
        "computed_cost_currency": None,
        "pricing_id": None,
        "approval_id": ev.approval_id,
        "checkpoint_id": ev.checkpoint_id,
        "attempt": ev.attempt,
        "retry_of_span_id": ev.retry_of_span_id,
        "metadata": metadata,
        "payload_hash": _payload_hash(raw),
    }
    if spec.kind is Kind.MODEL_CALL and tu and ev.model_name:
        price = find_price(prices, ev.provider, ev.model_name, row["occurred_at"])
        if price is not None:
            cost = compute_cost(price, tu.input_tokens, tu.output_tokens, tu.cached_tokens)
            if cost is not None:
                row.update(computed_cost=cost, computed_cost_currency=price.currency,
                           pricing_id=price.id)
    return row


@dataclass
class _RunDelta:
    agent_id: str
    session_id: str
    trace_id: str
    name: str | None = None
    started_at: datetime | None = None
    first_event_at: datetime | None = None
    last_event_at: datetime | None = None
    terminal: tuple[datetime, str, uuid.UUID] | None = None
    interrupted_event: uuid.UUID | None = None
    event_count: int = 0
    error_count: int = 0
    tool_calls: int = 0
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cost: Decimal = Decimal(0)
    unpriced: int = 0
    producer: uuid.UUID | None = None
    is_demo: bool = False
    parent_agent_id: str | None = None
    parent_run_id: str | None = None
    orchestration_id: str | None = None
    role: str | None = None
    restart_events: list[dict[str, Any]] = field(default_factory=list)


def _meta_str(meta: dict[str, Any], key: str) -> str | None:
    v = meta.get(key)
    if isinstance(v, str) and 0 < len(v) <= 200:
        return v
    return None


def _accumulate(deltas: dict[str, _RunDelta], row: dict[str, Any]) -> None:
    spec = spec_for(row["event_type"])
    if spec.kind is Kind.AGENT:
        return  # lifecycle events don't belong to a run projection
    d = deltas.get(row["run_id"])
    if d is None:
        d = deltas[row["run_id"]] = _RunDelta(row["agent_id"], row["session_id"], row["trace_id"])
    ts = row["occurred_at"]
    d.event_count += 1
    d.first_event_at = ts if d.first_event_at is None else min(d.first_event_at, ts)
    d.last_event_at = ts if d.last_event_at is None else max(d.last_event_at, ts)
    d.producer = row["producer_id"] or d.producer
    meta = row["metadata"] or {}
    if meta.get("demo") is True:
        d.is_demo = True
    d.parent_agent_id = d.parent_agent_id or _meta_str(meta, "parent_agent_id")
    d.parent_run_id = d.parent_run_id or _meta_str(meta, "parent_run_id")
    d.orchestration_id = d.orchestration_id or _meta_str(meta, "orchestration_id")
    d.role = d.role or _meta_str(meta, "role")
    if spec.kind is Kind.RUN and spec.phase is Phase.START:
        d.started_at = ts
        d.name = row["name"] or d.name
    if spec.kind is Kind.RUN and spec.phase is Phase.END:
        if d.terminal is None or ts >= d.terminal[0]:
            d.terminal = (ts, row["event_type"], row["event_id"])
        if spec.outcome is Outcome.FAILURE and meta.get("interrupted") is True:
            d.interrupted_event = row["event_id"]
    if spec.is_failure and spec.kind is not Kind.APPROVAL:
        d.error_count += 1
    if spec.phase is Phase.START and spec.kind is Kind.TOOL_CALL:
        d.tool_calls += 1
    if spec.phase is Phase.START and spec.kind is Kind.MODEL_CALL:
        d.model_calls += 1
    if spec.kind is Kind.MODEL_CALL and spec.phase is Phase.END:
        d.input_tokens += row["input_tokens"] or 0
        d.output_tokens += row["output_tokens"] or 0
        d.cached_tokens += row["cached_tokens"] or 0
        if row["computed_cost"] is not None:
            d.cost += row["computed_cost"]
        else:
            d.unpriced += 1


_UPSERT_RUN = text("""
INSERT INTO runs (run_id, agent_id, session_id, trace_id, name, started_at, ended_at,
  first_event_at, last_event_at, last_ingested_at, terminal_event_type, terminal_event_id,
  interrupted, interrupted_evidence_event_id, event_count, error_count, tool_call_count,
  model_call_count, input_tokens, output_tokens, cached_tokens, estimated_cost,
  unpriced_model_calls, last_producer_id, is_demo,
  parent_agent_id, parent_run_id, orchestration_id, role)
VALUES (:run_id, :agent_id, :session_id, :trace_id, :name, :started_at, :ended_at,
  :first_event_at, :last_event_at, now(), :terminal_type, :terminal_id,
  :interrupted, :interrupted_event, :event_count, :error_count, :tool_calls,
  :model_calls, :input_tokens, :output_tokens, :cached_tokens, :cost, :unpriced, :producer,
  :is_demo, :parent_agent_id, :parent_run_id, :orchestration_id, :role)
ON CONFLICT (run_id) DO UPDATE SET
  name = COALESCE(runs.name, EXCLUDED.name),
  started_at = LEAST(runs.started_at, EXCLUDED.started_at),
  first_event_at = LEAST(runs.first_event_at, EXCLUDED.first_event_at),
  last_event_at = GREATEST(runs.last_event_at, EXCLUDED.last_event_at),
  last_ingested_at = now(),
  ended_at = CASE WHEN EXCLUDED.ended_at IS NOT NULL
                   AND (runs.ended_at IS NULL OR EXCLUDED.ended_at >= runs.ended_at)
                  THEN EXCLUDED.ended_at ELSE runs.ended_at END,
  terminal_event_type = CASE WHEN EXCLUDED.ended_at IS NOT NULL
                   AND (runs.ended_at IS NULL OR EXCLUDED.ended_at >= runs.ended_at)
                  THEN EXCLUDED.terminal_event_type ELSE runs.terminal_event_type END,
  terminal_event_id = CASE WHEN EXCLUDED.ended_at IS NOT NULL
                   AND (runs.ended_at IS NULL OR EXCLUDED.ended_at >= runs.ended_at)
                  THEN EXCLUDED.terminal_event_id ELSE runs.terminal_event_id END,
  interrupted = runs.interrupted OR EXCLUDED.interrupted,
  interrupted_evidence_event_id = COALESCE(runs.interrupted_evidence_event_id,
                                           EXCLUDED.interrupted_evidence_event_id),
  event_count = runs.event_count + EXCLUDED.event_count,
  error_count = runs.error_count + EXCLUDED.error_count,
  tool_call_count = runs.tool_call_count + EXCLUDED.tool_call_count,
  model_call_count = runs.model_call_count + EXCLUDED.model_call_count,
  input_tokens = runs.input_tokens + EXCLUDED.input_tokens,
  output_tokens = runs.output_tokens + EXCLUDED.output_tokens,
  cached_tokens = runs.cached_tokens + EXCLUDED.cached_tokens,
  estimated_cost = runs.estimated_cost + EXCLUDED.estimated_cost,
  unpriced_model_calls = runs.unpriced_model_calls + EXCLUDED.unpriced_model_calls,
  last_producer_id = COALESCE(EXCLUDED.last_producer_id, runs.last_producer_id),
  is_demo = runs.is_demo OR EXCLUDED.is_demo,
  parent_agent_id = COALESCE(runs.parent_agent_id, EXCLUDED.parent_agent_id),
  parent_run_id = COALESCE(runs.parent_run_id, EXCLUDED.parent_run_id),
  orchestration_id = COALESCE(runs.orchestration_id, EXCLUDED.orchestration_id),
  role = COALESCE(runs.role, EXCLUDED.role)
""")

# Restart evidence: a new AGENT_STARTED from a *different* producer means earlier
# open runs of that agent cannot still be executing in the old process.
_MARK_RESTART = text("""
UPDATE runs SET interrupted = TRUE,
  interrupted_evidence_event_id = COALESCE(interrupted_evidence_event_id, :event_id)
WHERE agent_id = :agent_id AND terminal_event_type IS NULL AND interrupted = FALSE
  AND last_event_at <= :at
  AND last_producer_id IS NOT NULL AND last_producer_id <> :producer_id
""")


def _upsert_runs(db: Session, deltas: dict[str, _RunDelta]) -> None:
    for run_id in sorted(deltas):  # deterministic lock order avoids deadlocks
        d = deltas[run_id]
        db.execute(_UPSERT_RUN, {
            "run_id": run_id, "agent_id": d.agent_id, "session_id": d.session_id,
            "trace_id": d.trace_id, "name": d.name, "started_at": d.started_at,
            "ended_at": d.terminal[0] if d.terminal else None,
            "first_event_at": d.first_event_at, "last_event_at": d.last_event_at,
            "terminal_type": d.terminal[1] if d.terminal else None,
            "terminal_id": d.terminal[2] if d.terminal else None,
            "interrupted": d.interrupted_event is not None,
            "interrupted_event": d.interrupted_event,
            "event_count": d.event_count, "error_count": d.error_count,
            "tool_calls": d.tool_calls, "model_calls": d.model_calls,
            "input_tokens": d.input_tokens, "output_tokens": d.output_tokens,
            "cached_tokens": d.cached_tokens, "cost": d.cost, "unpriced": d.unpriced,
            "producer": d.producer, "is_demo": d.is_demo,
            "parent_agent_id": d.parent_agent_id, "parent_run_id": d.parent_run_id,
            "orchestration_id": d.orchestration_id, "role": d.role,
        })


def ingest(db: Session, raw_events: list[Any], settings: Settings) -> IngestResponse:
    results: list[EventResult | None] = [None] * len(raw_events)
    rows: list[tuple[int, dict[str, Any]]] = []
    seen_in_batch: dict[uuid.UUID, int] = {}
    prices = pricing_cache.rows(db)

    for i, raw in enumerate(raw_events):
        eid = raw.get("event_id") if isinstance(raw, dict) else None
        eid_s = str(eid) if isinstance(eid, str) else None
        if not isinstance(raw, dict):
            results[i] = EventResult(index=i, event_id=None, status="rejected",
                                     errors=[{"msg": "event must be a JSON object"}])
            continue
        try:
            ev = EventIn.model_validate(raw)
            row = _to_row(ev, raw, settings, prices)
        except ValidationError as exc:
            results[i] = EventResult(index=i, event_id=eid_s, status="rejected",
                                     errors=_clean_validation(exc.errors()))
            continue
        except ValueError as exc:
            results[i] = EventResult(index=i, event_id=eid_s, status="rejected",
                                     errors=[{"msg": str(exc)}])
            continue
        if ev.event_id in seen_in_batch:
            prev = rows[seen_in_batch[ev.event_id]][1]
            status = "duplicate" if prev["payload_hash"] == row["payload_hash"] else "conflict"
            results[i] = EventResult(index=i, event_id=str(ev.event_id), status=status)
            continue
        seen_in_batch[ev.event_id] = len(rows)
        rows.append((i, row))

    inserted: set[uuid.UUID] = set()
    if rows:
        # Core executemany: the statement is compiled once and cached (SQLAlchemy
        # "insertmanyvalues" batches it with RETURNING), unlike a per-batch VALUES list.
        table = Event.__table__
        stmt = (pg_insert(table).on_conflict_do_nothing(index_elements=["event_id"])
                .returning(table.c.event_id))
        inserted = set(db.execute(stmt, [r for _, r in rows]).scalars())
        not_inserted = [r["event_id"] for _, r in rows if r["event_id"] not in inserted]
        existing_hash: dict[uuid.UUID, str] = {}
        if not_inserted:
            existing_hash = dict(db.execute(
                select(Event.event_id, Event.payload_hash).where(Event.event_id.in_(not_inserted))
            ).all())
        deltas: dict[str, _RunDelta] = {}
        for i, row in rows:
            eid = row["event_id"]
            if eid in inserted:
                results[i] = EventResult(index=i, event_id=str(eid), status="accepted")
                _accumulate(deltas, row)
            else:
                same = existing_hash.get(eid) == row["payload_hash"]
                results[i] = EventResult(index=i, event_id=str(eid),
                                         status="duplicate" if same else "conflict")
        _upsert_runs(db, deltas)
        for _, row in rows:
            if (row["event_id"] in inserted and row["event_type"] == EventType.AGENT_STARTED.value
                    and row["producer_id"] is not None):
                db.execute(_MARK_RESTART, {"event_id": row["event_id"], "agent_id": row["agent_id"],
                                           "at": row["occurred_at"],
                                           "producer_id": row["producer_id"]})
        _touch_registered_agents(db, [r for _, r in rows if r["event_id"] in inserted])
        db.commit()
        if inserted:
            run_ids = sorted({r["run_id"] for _, r in rows if r["event_id"] in inserted})
            broker.publish({"type": "events", "count": len(inserted), "run_ids": run_ids[:50]})

    final = [r for r in results if r is not None]
    return IngestResponse(
        accepted=sum(r.status == "accepted" for r in final),
        duplicates=sum(r.status == "duplicate" for r in final),
        conflicts=sum(r.status == "conflict" for r in final),
        rejected=sum(r.status == "rejected" for r in final),
        results=final,
    )


def _touch_registered_agents(db: Session, rows: list[dict[str, Any]]) -> None:
    """Update registry last-seen timestamps when registered agents emit events."""
    by_agent: dict[str, datetime] = {}
    heartbeat_agents: set[str] = set()
    for row in rows:
        aid = row["agent_id"]
        ts = row["occurred_at"]
        prev = by_agent.get(aid)
        if prev is None or ts > prev:
            by_agent[aid] = ts
        if row["event_type"] == EventType.HEARTBEAT.value:
            heartbeat_agents.add(aid)
    if not by_agent:
        return
    agents = db.execute(
        select(RegisteredAgent).where(RegisteredAgent.agent_id.in_(list(by_agent)))
    ).scalars().all()
    for agent in agents:
        ts = by_agent[agent.agent_id]
        agent.last_activity_at = ts
        if agent.agent_id in heartbeat_agents:
            agent.last_heartbeat_at = ts
        if agent.status == "offline":
            agent.status = "online"


__all__ = ["ingest"]

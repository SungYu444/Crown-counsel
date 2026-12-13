from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Event(Base):
    __tablename__ = "events"

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    ingest_seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    schema_version: Mapped[str] = mapped_column(String(16))
    agent_id: Mapped[str] = mapped_column(String(200))
    session_id: Mapped[str] = mapped_column(String(200))
    run_id: Mapped[str] = mapped_column(String(200))
    trace_id: Mapped[str] = mapped_column(String(32))
    span_id: Mapped[str] = mapped_column(String(16))
    parent_span_id: Mapped[str | None] = mapped_column(String(16))
    event_type: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))
    is_known_type: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(16))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sequence_number: Mapped[int] = mapped_column(BigInteger)
    producer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str | None] = mapped_column(String(200))
    duration_ms: Mapped[float | None] = mapped_column(Float)
    error_type: Mapped[str | None] = mapped_column(String(200))
    error_message: Mapped[str | None] = mapped_column(Text)
    tool_name: Mapped[str | None] = mapped_column(String(200))
    model_name: Mapped[str | None] = mapped_column(String(200))
    provider: Mapped[str | None] = mapped_column(String(100))
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cached_tokens: Mapped[int | None] = mapped_column(BigInteger)
    usage_source: Mapped[str | None] = mapped_column(String(32))
    reported_cost: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    reported_cost_currency: Mapped[str | None] = mapped_column(String(3))
    computed_cost: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    computed_cost_currency: Mapped[str | None] = mapped_column(String(3))
    pricing_id: Mapped[int | None] = mapped_column(Integer)
    approval_id: Mapped[str | None] = mapped_column(String(200))
    checkpoint_id: Mapped[str | None] = mapped_column(String(200))
    attempt: Mapped[int | None] = mapped_column(Integer)
    retry_of_span_id: Mapped[str | None] = mapped_column(String(16))
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, default=dict)
    payload_hash: Mapped[str] = mapped_column(String(64))

    __table_args__ = (
        Index("ix_events_run_order", "run_id", "producer_id", "sequence_number"),
        Index("ix_events_run_span", "run_id", "span_id"),
        Index("ix_events_agent_time", "agent_id", "occurred_at"),
        Index("ix_events_session", "session_id"),
        Index("ix_events_type_time", "event_type", "occurred_at"),
        Index("ix_events_occurred", "occurred_at"),
        Index("ix_events_ingested", "ingested_at"),
        Index("ix_events_tool", "tool_name", postgresql_where="tool_name IS NOT NULL"),
        Index("ix_events_model", "model_name", postgresql_where="model_name IS NOT NULL"),
        Index("ix_events_error_type", "error_type", postgresql_where="error_type IS NOT NULL"),
        Index("ix_events_approval", "approval_id", postgresql_where="approval_id IS NOT NULL"),
        Index("ix_events_checkpoint", "checkpoint_id",
              postgresql_where="checkpoint_id IS NOT NULL"),
    )


class Run(Base):
    """Incremental projection of run-level facts. Derived status is computed at read time."""
    __tablename__ = "runs"

    run_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(200))
    session_id: Mapped[str] = mapped_column(String(200))
    trace_id: Mapped[str] = mapped_column(String(32))
    name: Mapped[str | None] = mapped_column(String(200))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    terminal_event_type: Mapped[str | None] = mapped_column(String(64))
    terminal_event_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    interrupted: Mapped[bool] = mapped_column(Boolean, default=False)
    interrupted_evidence_event_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    event_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    tool_call_count: Mapped[int] = mapped_column(Integer, default=0)
    model_call_count: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cached_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    estimated_cost: Mapped[Decimal] = mapped_column(Numeric(18, 8), default=0)
    unpriced_model_calls: Mapped[int] = mapped_column(Integer, default=0)
    last_producer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    # Orchestration links (copied from event metadata when present)
    parent_agent_id: Mapped[str | None] = mapped_column(String(200))
    parent_run_id: Mapped[str | None] = mapped_column(String(200))
    orchestration_id: Mapped[str | None] = mapped_column(String(200))
    role: Mapped[str | None] = mapped_column(String(32))

    __table_args__ = (
        Index("ix_runs_agent_last", "agent_id", "last_event_at"),
        Index("ix_runs_session", "session_id"),
        Index("ix_runs_last", "last_event_at"),
        Index("ix_runs_orchestration", "orchestration_id",
              postgresql_where="orchestration_id IS NOT NULL"),
        Index("ix_runs_parent_run", "parent_run_id",
              postgresql_where="parent_run_id IS NOT NULL"),
    )


class RegisteredAgent(Base):
    """First-class agent registry for Crown Counsel HQ (not only 'seen in events')."""
    __tablename__ = "registered_agents"

    agent_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(200))
    runtime: Mapped[str] = mapped_column(String(32), default="custom")  # hermes|vps|cursor|custom
    role: Mapped[str] = mapped_column(String(32), default="solo")  # solo|supervisor|worker
    parent_agent_id: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(32), default="offline")  # offline|online|error
    connector_config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    description: Mapped[str | None] = mapped_column(Text)
    avatar_hue: Mapped[int] = mapped_column(Integer, default=200)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                onupdate=func.now())

    __table_args__ = (
        Index("ix_registered_agents_parent", "parent_agent_id",
              postgresql_where="parent_agent_id IS NOT NULL"),
        Index("ix_registered_agents_runtime", "runtime"),
    )


class ChatThread(Base):
    __tablename__ = "chat_threads"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agent_id: Mapped[str] = mapped_column(String(200))
    title: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                onupdate=func.now())
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_chat_threads_agent", "agent_id", "updated_at"),
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    agent_id: Mapped[str] = mapped_column(String(200))
    direction: Mapped[str] = mapped_column(String(16))  # inbound|outbound|system
    role: Mapped[str] = mapped_column(String(32))  # user|agent|system
    content: Mapped[str] = mapped_column(Text)
    message_type: Mapped[str] = mapped_column(String(32), default="chat")  # chat|assign|cancel|escalate
    delivery_status: Mapped[str] = mapped_column(String(32), default="pending")
    # pending|delivered|failed|acked — outbound to agents; inbound is typically delivered
    error: Mapped[str | None] = mapped_column(Text)
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_chat_messages_thread_time", "thread_id", "created_at"),
        Index("ix_chat_messages_agent_pending", "agent_id", "delivery_status",
              postgresql_where="delivery_status = 'pending'"),
    )


class Detection(Base):
    __tablename__ = "detections"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(128), unique=True)
    rule_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(String(200))
    agent_id: Mapped[str] = mapped_column(String(200))
    severity: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(300))
    explanation: Mapped[str] = mapped_column(Text)
    suggestion: Mapped[str] = mapped_column(Text)
    evidence_event_ids: Mapped[list[str]] = mapped_column(JSONB)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    suppressed_by: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (
        Index("ix_detections_run", "run_id"),
        Index("ix_detections_detected", "detected_at"),
    )


class Suppression(Base):
    __tablename__ = "suppressions"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    rule_id: Mapped[str] = mapped_column(String(64))
    agent_id: Mapped[str | None] = mapped_column(String(200))
    tool_name: Mapped[str | None] = mapped_column(String(200))
    reason: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Pricing(Base):
    __tablename__ = "pricing"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    provider: Mapped[str] = mapped_column(String(100))
    model: Mapped[str] = mapped_column(String(200))
    currency: Mapped[str] = mapped_column(String(3))
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    input_per_mtok: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    output_per_mtok: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    cached_input_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    source: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (UniqueConstraint("provider", "model", "effective_from"),)


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    prefix: Mapped[str] = mapped_column(String(16))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String(16)))
    # Write keys used for inbox poll/reply must name the one registered agent they may act as.
    # Null means the key is not an agent identity (telemetry ingestion, dashboard keys).
    agent_id: Mapped[str | None] = mapped_column(
        String(200), ForeignKey("registered_agents.agent_id", ondelete="SET NULL"),
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(100))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


__all__ = [
    "Base", "Event", "Run", "Detection", "Suppression", "Pricing", "ApiKey", "AuditLog",
    "RegisteredAgent", "ChatThread", "ChatMessage",
]

"""Versioned wire schema for events (v1). See docs/event-schema.md."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.event_types import (
    EVENT_TYPE_PATTERN,
    SUPPORTED_SCHEMA_MAJOR,
    EventStatus,
    EventType,
    Kind,
    is_known,
    spec_for,
)

HEX32 = re.compile(r"^[0-9a-f]{32}$")
HEX16 = re.compile(r"^[0-9a-f]{16}$")
SCHEMA_VERSION = re.compile(r"^(\d+)\.(\d+)$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

MAX_METADATA_DEPTH = 6


def _ident(v: str) -> str:
    if _CONTROL.search(v):
        raise ValueError("must not contain control characters")
    return v


def _depth(obj: Any, level: int = 0) -> int:
    if isinstance(obj, dict):
        return max([level + 1] + [_depth(v, level + 1) for v in obj.values()])
    if isinstance(obj, list):
        return max([level + 1] + [_depth(v, level + 1) for v in obj])
    return level


class TokenUsage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_tokens: int | None = Field(None, ge=0, le=100_000_000)
    output_tokens: int | None = Field(None, ge=0, le=100_000_000)
    cached_tokens: int | None = Field(None, ge=0, le=100_000_000)
    source: Literal["provider_reported", "estimated", "unknown"] = "unknown"


class EstimatedCost(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: Decimal = Field(..., ge=0, max_digits=18, decimal_places=8)
    currency: str = Field(..., pattern=r"^[A-Z]{3}$")


class EventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: uuid.UUID
    schema_version: str
    agent_id: str = Field(..., min_length=1, max_length=200)
    session_id: str = Field(..., min_length=1, max_length=200)
    run_id: str = Field(..., min_length=1, max_length=200)
    trace_id: str
    span_id: str
    parent_span_id: str | None
    event_type: str = Field(..., max_length=64)
    timestamp: datetime
    sequence_number: int = Field(..., ge=0, le=2**62)
    status: EventStatus
    metadata: dict[str, Any]

    producer_id: uuid.UUID | None = None
    name: str | None = Field(None, max_length=200)
    duration_ms: float | None = Field(None, ge=0, le=10 * 365 * 86_400_000)
    error_type: str | None = Field(None, max_length=200)
    error_message: str | None = Field(None, max_length=2000)
    tool_name: str | None = Field(None, max_length=200)
    model_name: str | None = Field(None, max_length=200)
    provider: str | None = Field(None, max_length=100)
    token_usage: TokenUsage | None = None
    estimated_cost: EstimatedCost | None = None
    approval_id: str | None = Field(None, max_length=200)
    checkpoint_id: str | None = Field(None, max_length=200)
    attempt: int | None = Field(None, ge=1, le=10_000)
    retry_of_span_id: str | None = None

    @field_validator("agent_id", "session_id", "run_id", "name", "tool_name", "model_name",
                     "provider", "approval_id", "checkpoint_id", "error_type")
    @classmethod
    def _no_control(cls, v: str | None) -> str | None:
        return None if v is None else _ident(v)

    @field_validator("schema_version")
    @classmethod
    def _schema_version(cls, v: str) -> str:
        m = SCHEMA_VERSION.match(v)
        if not m:
            raise ValueError("schema_version must look like '1.0'")
        if int(m.group(1)) != SUPPORTED_SCHEMA_MAJOR:
            raise ValueError(f"unsupported_schema_version: major {m.group(1)} "
                             f"(supported: {SUPPORTED_SCHEMA_MAJOR})")
        return v

    @field_validator("trace_id")
    @classmethod
    def _trace(cls, v: str) -> str:
        if not HEX32.match(v) or v == "0" * 32:
            raise ValueError("trace_id must be 32 lowercase hex chars, not all zero")
        return v

    @field_validator("span_id", "parent_span_id", "retry_of_span_id")
    @classmethod
    def _span(cls, v: str | None) -> str | None:
        if v is None:
            return v
        if not HEX16.match(v) or v == "0" * 16:
            raise ValueError("span ids must be 16 lowercase hex chars, not all zero")
        return v

    @field_validator("event_type")
    @classmethod
    def _event_type(cls, v: str) -> str:
        if not EVENT_TYPE_PATTERN.match(v):
            raise ValueError("event_type must match ^[A-Z][A-Z0-9_]{0,63}$")
        return v

    @field_validator("timestamp")
    @classmethod
    def _tz(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("timestamp must include a timezone offset")
        return v

    @field_validator("metadata")
    @classmethod
    def _metadata(cls, v: dict[str, Any]) -> dict[str, Any]:
        if _depth(v) > MAX_METADATA_DEPTH:
            raise ValueError(f"metadata nesting deeper than {MAX_METADATA_DEPTH}")
        if len(json.dumps(v, default=str)) > 1_048_576:
            raise ValueError("metadata too large")
        return v

    @model_validator(mode="after")
    def _semantics(self) -> "EventIn":
        if self.parent_span_id is not None and self.parent_span_id == self.span_id:
            raise ValueError("parent_span_id must differ from span_id")
        if not is_known(self.event_type):
            return self
        spec = spec_for(self.event_type)
        if self.status != spec.status:
            raise ValueError(f"status '{self.status}' inconsistent with {self.event_type} "
                             f"(expected '{spec.status}')")
        et = EventType(self.event_type)
        if spec.kind is Kind.APPROVAL and not self.approval_id:
            raise ValueError(f"{et} requires approval_id")
        if et is EventType.CHECKPOINT_CREATED and not self.checkpoint_id:
            raise ValueError("CHECKPOINT_CREATED requires checkpoint_id")
        if spec.kind is Kind.TOOL_CALL and not self.tool_name:
            raise ValueError(f"{et} requires tool_name")
        if spec.kind is Kind.MODEL_CALL and not self.model_name:
            raise ValueError(f"{et} requires model_name")
        if spec.kind is Kind.RUN and self.parent_span_id is not None:
            raise ValueError("run events must be on the root span (parent_span_id null)")
        return self


class EventResult(BaseModel):
    index: int
    event_id: str | None
    status: Literal["accepted", "duplicate", "conflict", "rejected"]
    errors: list[dict[str, Any]] | None = None


class IngestResponse(BaseModel):
    accepted: int
    duplicates: int
    conflicts: int
    rejected: int
    results: list[EventResult]

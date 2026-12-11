"""Central registry of event types and their semantics.

Application code must use :func:`spec_for` / the enums here rather than
comparing event-type strings, so semantics live in one place.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class EventType(StrEnum):
    AGENT_STARTED = "AGENT_STARTED"
    AGENT_STOPPED = "AGENT_STOPPED"
    RUN_STARTED = "RUN_STARTED"
    RUN_COMPLETED = "RUN_COMPLETED"
    RUN_FAILED = "RUN_FAILED"
    TASK_STARTED = "TASK_STARTED"
    TASK_COMPLETED = "TASK_COMPLETED"
    TASK_FAILED = "TASK_FAILED"
    TOOL_CALL_STARTED = "TOOL_CALL_STARTED"
    TOOL_CALL_COMPLETED = "TOOL_CALL_COMPLETED"
    TOOL_CALL_FAILED = "TOOL_CALL_FAILED"
    MODEL_CALL_STARTED = "MODEL_CALL_STARTED"
    MODEL_CALL_COMPLETED = "MODEL_CALL_COMPLETED"
    MODEL_CALL_FAILED = "MODEL_CALL_FAILED"
    RETRY_SCHEDULED = "RETRY_SCHEDULED"
    APPROVAL_REQUESTED = "APPROVAL_REQUESTED"
    APPROVAL_GRANTED = "APPROVAL_GRANTED"
    APPROVAL_DENIED = "APPROVAL_DENIED"
    CHECKPOINT_CREATED = "CHECKPOINT_CREATED"
    HEARTBEAT = "HEARTBEAT"
    WARNING = "WARNING"
    CHAT_MESSAGE_SENT = "CHAT_MESSAGE_SENT"
    CHAT_MESSAGE_RECEIVED = "CHAT_MESSAGE_RECEIVED"


class EventStatus(StrEnum):
    STARTED = "started"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    PENDING = "pending"
    INFO = "info"


class Kind(StrEnum):
    AGENT = "agent"
    RUN = "run"
    TASK = "task"
    TOOL_CALL = "tool_call"
    MODEL_CALL = "model_call"
    RETRY = "retry"
    APPROVAL = "approval"
    CHECKPOINT = "checkpoint"
    HEARTBEAT = "heartbeat"
    WARNING = "warning"
    CHAT = "chat"
    UNKNOWN = "unknown"


class Phase(StrEnum):
    START = "start"
    END = "end"
    POINT = "point"


class Outcome(StrEnum):
    NONE = "none"
    SUCCESS = "success"
    FAILURE = "failure"


SPAN_KINDS = frozenset({Kind.RUN, Kind.TASK, Kind.TOOL_CALL, Kind.MODEL_CALL})


@dataclass(frozen=True)
class EventTypeSpec:
    kind: Kind
    phase: Phase
    outcome: Outcome
    status: EventStatus

    @property
    def opens_span(self) -> bool:
        return self.phase is Phase.START

    @property
    def closes_span(self) -> bool:
        return self.phase is Phase.END

    @property
    def is_failure(self) -> bool:
        return self.outcome is Outcome.FAILURE


_S, _E, _P = Phase.START, Phase.END, Phase.POINT
_N, _OK, _F = Outcome.NONE, Outcome.SUCCESS, Outcome.FAILURE
_st = EventStatus

EVENT_TYPE_SPECS: dict[EventType, EventTypeSpec] = {
    EventType.AGENT_STARTED: EventTypeSpec(Kind.AGENT, _P, _N, _st.INFO),
    EventType.AGENT_STOPPED: EventTypeSpec(Kind.AGENT, _P, _N, _st.INFO),
    EventType.RUN_STARTED: EventTypeSpec(Kind.RUN, _S, _N, _st.STARTED),
    EventType.RUN_COMPLETED: EventTypeSpec(Kind.RUN, _E, _OK, _st.SUCCEEDED),
    EventType.RUN_FAILED: EventTypeSpec(Kind.RUN, _E, _F, _st.FAILED),
    EventType.TASK_STARTED: EventTypeSpec(Kind.TASK, _S, _N, _st.STARTED),
    EventType.TASK_COMPLETED: EventTypeSpec(Kind.TASK, _E, _OK, _st.SUCCEEDED),
    EventType.TASK_FAILED: EventTypeSpec(Kind.TASK, _E, _F, _st.FAILED),
    EventType.TOOL_CALL_STARTED: EventTypeSpec(Kind.TOOL_CALL, _S, _N, _st.STARTED),
    EventType.TOOL_CALL_COMPLETED: EventTypeSpec(Kind.TOOL_CALL, _E, _OK, _st.SUCCEEDED),
    EventType.TOOL_CALL_FAILED: EventTypeSpec(Kind.TOOL_CALL, _E, _F, _st.FAILED),
    EventType.MODEL_CALL_STARTED: EventTypeSpec(Kind.MODEL_CALL, _S, _N, _st.STARTED),
    EventType.MODEL_CALL_COMPLETED: EventTypeSpec(Kind.MODEL_CALL, _E, _OK, _st.SUCCEEDED),
    EventType.MODEL_CALL_FAILED: EventTypeSpec(Kind.MODEL_CALL, _E, _F, _st.FAILED),
    EventType.RETRY_SCHEDULED: EventTypeSpec(Kind.RETRY, _P, _N, _st.INFO),
    EventType.APPROVAL_REQUESTED: EventTypeSpec(Kind.APPROVAL, _P, _N, _st.PENDING),
    EventType.APPROVAL_GRANTED: EventTypeSpec(Kind.APPROVAL, _P, _OK, _st.SUCCEEDED),
    EventType.APPROVAL_DENIED: EventTypeSpec(Kind.APPROVAL, _P, _F, _st.FAILED),
    EventType.CHECKPOINT_CREATED: EventTypeSpec(Kind.CHECKPOINT, _P, _N, _st.SUCCEEDED),
    EventType.HEARTBEAT: EventTypeSpec(Kind.HEARTBEAT, _P, _N, _st.INFO),
    EventType.WARNING: EventTypeSpec(Kind.WARNING, _P, _N, _st.INFO),
    EventType.CHAT_MESSAGE_SENT: EventTypeSpec(Kind.CHAT, _P, _N, _st.INFO),
    EventType.CHAT_MESSAGE_RECEIVED: EventTypeSpec(Kind.CHAT, _P, _N, _st.INFO),
}

UNKNOWN_SPEC = EventTypeSpec(Kind.UNKNOWN, Phase.POINT, Outcome.NONE, EventStatus.INFO)

EVENT_TYPE_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


def is_known(event_type: str) -> bool:
    return event_type in EventType.__members__


def spec_for(event_type: str) -> EventTypeSpec:
    if is_known(event_type):
        return EVENT_TYPE_SPECS[EventType(event_type)]
    return UNKNOWN_SPEC


def types_where(*, kind: Kind | None = None, phase: Phase | None = None,
                outcome: Outcome | None = None) -> list[str]:
    """Event type strings matching the given semantic filters (for SQL IN clauses)."""
    out = []
    for et, sp in EVENT_TYPE_SPECS.items():
        if kind is not None and sp.kind is not kind:
            continue
        if phase is not None and sp.phase is not phase:
            continue
        if outcome is not None and sp.outcome is not outcome:
            continue
        out.append(et.value)
    return out


SUPPORTED_SCHEMA_MAJOR = 1
CURRENT_SCHEMA_VERSION = "1.0"

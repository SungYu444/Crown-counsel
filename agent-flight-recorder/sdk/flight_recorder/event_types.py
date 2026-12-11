"""Event type constants (mirror of the server's registry for schema 1.x)."""
from __future__ import annotations

from enum import Enum


class EventType(str, Enum):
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


def _status(t: str) -> str:
    if t.endswith("_STARTED") and not t.startswith("AGENT"):
        return "started"
    if t.endswith(("_COMPLETED", "_GRANTED")) or t == "CHECKPOINT_CREATED":
        return "succeeded"
    if t.endswith(("_FAILED", "_DENIED")):
        return "failed"
    if t == "APPROVAL_REQUESTED":
        return "pending"
    return "info"


STATUS_FOR: dict[str, str] = {t.value: _status(t.value) for t in EventType}

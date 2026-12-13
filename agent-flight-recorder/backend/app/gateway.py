"""Control Gateway: route outbound chat/commands to agent connectors.

Connectors never receive full telemetry payloads; they only get chat/control
messages. Delivery is best-effort; failures are recorded on the message row.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.models import ChatMessage, RegisteredAgent

log = logging.getLogger("afr.gateway")

RUNTIME_HERMES = "hermes"
RUNTIME_VPS = "vps"
RUNTIME_CURSOR = "cursor"
RUNTIME_CUSTOM = "custom"
RUNTIME_ECHO = "echo"

VALID_RUNTIMES = frozenset({
    RUNTIME_HERMES, RUNTIME_VPS, RUNTIME_CURSOR, RUNTIME_CUSTOM, RUNTIME_ECHO,
})
VALID_ROLES = frozenset({"solo", "supervisor", "worker"})
VALID_MESSAGE_TYPES = frozenset({"chat", "assign", "cancel", "escalate"})


@dataclass
class DeliveryResult:
    ok: bool
    status: str  # delivered | pending | failed
    error: str | None = None
    detail: dict[str, Any] | None = None


class Connector(Protocol):
    def deliver(self, agent: RegisteredAgent, message: ChatMessage) -> DeliveryResult: ...


def _payload(agent: RegisteredAgent, message: ChatMessage) -> dict[str, Any]:
    return {
        "message_id": str(message.id),
        "thread_id": str(message.thread_id),
        "agent_id": agent.agent_id,
        "content": message.content,
        "message_type": message.message_type,
        "role": message.role,
        "created_at": message.created_at.isoformat() if message.created_at else None,
        "metadata": message.metadata_ or {},
    }


class PollQueueConnector:
    """Default for VPS/custom agents: leave message pending for agent poll API."""

    def deliver(self, agent: RegisteredAgent, message: ChatMessage) -> DeliveryResult:
        return DeliveryResult(ok=True, status="pending",
                              detail={"mode": "poll", "hint": "agent should GET /api/chat/agent/pending"})


class EchoConnector:
    """Dev/test connector: marks delivered immediately (no remote call)."""

    def deliver(self, agent: RegisteredAgent, message: ChatMessage) -> DeliveryResult:
        return DeliveryResult(ok=True, status="delivered", detail={"mode": "echo"})


class HttpWebhookConnector:
    """POST JSON to connector_config.webhook_url (Hermes HTTP bridge, custom webhooks)."""

    def __init__(self, timeout_s: float = 10.0) -> None:
        self.timeout_s = timeout_s

    def deliver(self, agent: RegisteredAgent, message: ChatMessage) -> DeliveryResult:
        cfg = agent.connector_config or {}
        url = cfg.get("webhook_url") or cfg.get("chat_url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            # No URL yet — queue for poll so Hermes can still pick up via agent API
            return DeliveryResult(ok=True, status="pending",
                                  detail={"mode": "poll", "reason": "no_webhook_url"})
        body = json.dumps(_payload(agent, message)).encode()
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        token = cfg.get("auth_token")
        if isinstance(token, str) and token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                if 200 <= resp.status < 300:
                    return DeliveryResult(ok=True, status="delivered",
                                          detail={"mode": "webhook", "http_status": resp.status})
                return DeliveryResult(ok=False, status="failed",
                                      error=f"webhook returned HTTP {resp.status}")
        except urllib.error.HTTPError as exc:
            return DeliveryResult(ok=False, status="failed", error=f"HTTP {exc.code}: {exc.reason}")
        except Exception as exc:  # network / timeout
            log.warning("webhook delivery failed", extra={"agent_id": agent.agent_id,
                                                          "error": type(exc).__name__})
            return DeliveryResult(ok=False, status="failed", error=str(exc)[:500])


class CursorStubConnector:
    """Cursor agents: limited outbound — queue as pending notes until a stable API exists."""

    def deliver(self, agent: RegisteredAgent, message: ChatMessage) -> DeliveryResult:
        cfg = agent.connector_config or {}
        if cfg.get("webhook_url"):
            return HttpWebhookConnector().deliver(agent, message)
        return DeliveryResult(
            ok=True, status="pending",
            detail={"mode": "cursor_stub",
                    "note": "Cursor chat is limited; message queued for bridge pickup"},
        )


_CONNECTORS: dict[str, Connector] = {
    RUNTIME_HERMES: HttpWebhookConnector(),
    RUNTIME_VPS: PollQueueConnector(),
    RUNTIME_CURSOR: CursorStubConnector(),
    RUNTIME_CUSTOM: PollQueueConnector(),
    RUNTIME_ECHO: EchoConnector(),
}


def connector_for(runtime: str) -> Connector:
    return _CONNECTORS.get(runtime, PollQueueConnector())


def deliver_outbound(db: Session, agent: RegisteredAgent, message: ChatMessage) -> DeliveryResult:
    result = connector_for(agent.runtime).deliver(agent, message)
    message.delivery_status = result.status
    message.error = result.error
    if result.status == "delivered":
        message.delivered_at = datetime.now(timezone.utc)
    if result.detail:
        meta = dict(message.metadata_ or {})
        meta["delivery"] = result.detail
        message.metadata_ = meta
    db.flush()
    return result

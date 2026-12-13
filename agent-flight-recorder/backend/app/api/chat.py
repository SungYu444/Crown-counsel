"""Unified chat / control bus for Crown Counsel HQ."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import Principal, Scope, require, require_any
from app.db import get_db
from app.errors import ApiError
from app.gateway import VALID_MESSAGE_TYPES, deliver_outbound
from app.models import ChatMessage, ChatThread, RegisteredAgent
from app.sse import broker

router = APIRouter(prefix="/api/chat", tags=["chat"])
READ = Depends(require(Scope.READ))
CHAT = Depends(require_any(Scope.CHAT, Scope.ADMIN))
WRITE = Depends(require(Scope.WRITE))


class SendIn(BaseModel):
    agent_id: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=50_000)
    thread_id: uuid.UUID | None = None
    message_type: str = Field(default="chat", max_length=32)
    metadata: dict[str, Any] = Field(default_factory=dict)


class AgentReplyIn(BaseModel):
    content: str = Field(min_length=1, max_length=50_000)
    thread_id: uuid.UUID | None = None
    message_type: str = Field(default="chat", max_length=32)
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Must match the agent bound to this write key. The key, not this field, is the identity.
    agent_id: str = Field(min_length=1, max_length=200)


def _msg_dict(m: ChatMessage) -> dict[str, Any]:
    return {
        "id": str(m.id),
        "thread_id": str(m.thread_id),
        "agent_id": m.agent_id,
        "direction": m.direction,
        "role": m.role,
        "content": m.content,
        "message_type": m.message_type,
        "delivery_status": m.delivery_status,
        "error": m.error,
        "metadata": m.metadata_ or {},
        "created_at": m.created_at,
        "delivered_at": m.delivered_at,
    }


def _thread_dict(t: ChatThread, *, preview: str | None = None) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "agent_id": t.agent_id,
        "title": t.title,
        "created_at": t.created_at,
        "updated_at": t.updated_at,
        "last_message_at": t.last_message_at,
        "preview": preview,
    }


def _bound_agent(db: Session, principal: Principal, claimed: str) -> RegisteredAgent:
    """Resolve the caller to the registered agent bound to their write key.

    The request's agent_id is checked, never trusted. A mismatch or an unbound
    key is rejected before any queue read or acknowledgement.
    """
    bound = principal.agent_id
    if not bound:
        raise ApiError(403, "forbidden", "write key is not bound to an agent")
    if claimed != bound:
        raise ApiError(403, "forbidden", "agent_id does not match this key")
    agent = db.get(RegisteredAgent, bound)
    if agent is None:
        raise ApiError(404, "not_found", "agent not registered")
    return agent


def _get_or_create_thread(db: Session, agent_id: str,
                          thread_id: uuid.UUID | None) -> ChatThread:
    if thread_id is not None:
        thread = db.get(ChatThread, thread_id)
        if thread is None or thread.agent_id != agent_id:
            raise ApiError(404, "not_found", "thread not found for this agent")
        return thread
    # Reuse the most recent thread for this agent if any
    existing = db.execute(
        select(ChatThread).where(ChatThread.agent_id == agent_id)
        .order_by(ChatThread.updated_at.desc()).limit(1)
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    thread = ChatThread(id=uuid.uuid4(), agent_id=agent_id, title=f"Chat with {agent_id}")
    db.add(thread)
    db.flush()
    return thread


@router.get("/threads")
def list_threads(_: Principal = READ, db: Session = Depends(get_db),
                 agent_id: str | None = None,
                 limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
    q = select(ChatThread).order_by(ChatThread.updated_at.desc()).limit(limit)
    if agent_id:
        q = q.where(ChatThread.agent_id == agent_id)
    threads = db.execute(q).scalars().all()
    items = []
    for t in threads:
        last = db.execute(
            select(ChatMessage).where(ChatMessage.thread_id == t.id)
            .order_by(ChatMessage.created_at.desc()).limit(1)
        ).scalar_one_or_none()
        preview = (last.content[:120] if last else None)
        items.append(_thread_dict(t, preview=preview))
    return {"threads": items, "count": len(items)}


@router.get("/threads/{thread_id}/messages")
def list_messages(thread_id: uuid.UUID, _: Principal = READ, db: Session = Depends(get_db),
                  limit: int = Query(100, ge=1, le=500),
                  before: datetime | None = None) -> dict[str, Any]:
    thread = db.get(ChatThread, thread_id)
    if thread is None:
        raise ApiError(404, "not_found", "thread not found")
    q = (select(ChatMessage).where(ChatMessage.thread_id == thread_id)
         .order_by(ChatMessage.created_at.desc()).limit(limit))
    if before is not None:
        q = q.where(ChatMessage.created_at < before)
    rows = list(reversed(db.execute(q).scalars().all()))
    return {"thread": _thread_dict(thread), "messages": [_msg_dict(m) for m in rows]}


@router.post("/send")
def send_message(body: SendIn, principal: Principal = CHAT,
                 db: Session = Depends(get_db)) -> dict[str, Any]:
    if body.message_type not in VALID_MESSAGE_TYPES:
        raise ApiError(400, "invalid_message_type",
                       f"message_type must be one of: {', '.join(sorted(VALID_MESSAGE_TYPES))}")
    agent = db.get(RegisteredAgent, body.agent_id)
    if agent is None:
        raise ApiError(404, "not_found", "agent not registered; register it first")
    thread = _get_or_create_thread(db, body.agent_id, body.thread_id)
    now = datetime.now(timezone.utc)
    msg = ChatMessage(
        id=uuid.uuid4(),
        thread_id=thread.id,
        agent_id=body.agent_id,
        direction="outbound",
        role="user",
        content=body.content,
        message_type=body.message_type,
        delivery_status="pending",
        metadata_=body.metadata or {},
        created_at=now,
    )
    db.add(msg)
    thread.last_message_at = now
    thread.updated_at = now
    db.flush()
    result = deliver_outbound(db, agent, msg)
    db.commit()
    db.refresh(msg)
    broker.publish({
        "type": "chat",
        "thread_id": str(thread.id),
        "agent_id": body.agent_id,
        "message_id": str(msg.id),
        "direction": "outbound",
    })
    return {
        "message": _msg_dict(msg),
        "thread_id": str(thread.id),
        "delivery": {"ok": result.ok, "status": result.status, "error": result.error},
        "actor": principal.actor,
    }


@router.post("/agent/reply")
def agent_reply(body: AgentReplyIn, principal: Principal = WRITE,
                db: Session = Depends(get_db)) -> dict[str, Any]:
    """Agents post replies into the inbox as the agent bound to their write key."""
    if body.message_type not in VALID_MESSAGE_TYPES:
        raise ApiError(400, "invalid_message_type",
                       f"message_type must be one of: {', '.join(sorted(VALID_MESSAGE_TYPES))}")
    agent = _bound_agent(db, principal, body.agent_id)
    thread = _get_or_create_thread(db, agent.agent_id, body.thread_id)
    now = datetime.now(timezone.utc)
    msg = ChatMessage(
        id=uuid.uuid4(),
        thread_id=thread.id,
        agent_id=agent.agent_id,
        direction="inbound",
        role="agent",
        content=body.content,
        message_type=body.message_type,
        delivery_status="delivered",
        delivered_at=now,
        metadata_=body.metadata or {},
        created_at=now,
    )
    db.add(msg)
    thread.last_message_at = now
    thread.updated_at = now
    agent.last_activity_at = now
    if agent.status == "offline":
        agent.status = "online"
    db.commit()
    db.refresh(msg)
    broker.publish({
        "type": "chat",
        "thread_id": str(thread.id),
        "agent_id": agent.agent_id,
        "message_id": str(msg.id),
        "direction": "inbound",
    })
    return {"message": _msg_dict(msg), "thread_id": str(thread.id)}


@router.get("/agent/pending")
def agent_pending(principal: Principal = WRITE, db: Session = Depends(get_db),
                  agent_id: str = Query(..., min_length=1, max_length=200),
                  limit: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
    """Agents poll for outbound messages queued for the agent bound to their key."""
    agent = _bound_agent(db, principal, agent_id)
    rows = db.execute(
        select(ChatMessage).where(
            ChatMessage.agent_id == agent.agent_id,
            ChatMessage.direction == "outbound",
            ChatMessage.delivery_status == "pending",
        ).order_by(ChatMessage.created_at.asc()).limit(limit)
    ).scalars().all()
    now = datetime.now(timezone.utc)
    agent.last_heartbeat_at = now
    agent.last_activity_at = now
    if agent.status == "offline":
        agent.status = "online"
    for m in rows:
        m.delivery_status = "delivered"
        m.delivered_at = now
    db.commit()
    if rows:
        broker.publish({"type": "chat", "agent_id": agent.agent_id, "acked": len(rows)})
    return {"messages": [_msg_dict(m) for m in rows], "count": len(rows)}

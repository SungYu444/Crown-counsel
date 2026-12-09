from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth import Principal, Scope, require
from app.config import get_settings
from app.db import get_db
from app.errors import ApiError
from app.sse import broker

router = APIRouter(tags=["system"])


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness: the process is up. Does not touch the database."""
    return {"status": "ok"}


@router.get("/ready")
def ready(db: Session = Depends(get_db)) -> dict[str, object]:
    """Readiness: database reachable and migrated."""
    try:
        db.execute(text("SELECT 1"))
        version = db.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception:
        raise ApiError(503, "not_ready", "database unavailable or not migrated") from None
    return {"status": "ready", "schema_revision": version}


@router.get("/api/stream")
async def stream(request: Request, _: Principal = Depends(require(Scope.READ))) -> StreamingResponse:
    """Server-Sent Events. Notifications only (ids/counts), never event payloads."""
    s = get_settings()
    if broker.subscriber_count >= s.sse_max_clients:
        raise ApiError(503, "too_many_streams", "too many open streams")
    q = broker.subscribe()

    async def gen() -> AsyncIterator[str]:
        try:
            yield "retry: 3000\n\n"
            yield f"data: {json.dumps({'type': 'hello'})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=s.sse_keepalive_s)
                    yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            broker.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

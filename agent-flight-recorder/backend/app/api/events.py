from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.auth import Principal, Scope, require
from app.config import get_settings
from app.db import get_db
from app.errors import ApiError
from app.ingestion import ingest

router = APIRouter(prefix="/api/events", tags=["ingestion"])


async def _read_json(request: Request) -> Any:
    s = get_settings()
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > s.max_request_bytes:
                raise ApiError(413, "payload_too_large",
                               f"request body exceeds {s.max_request_bytes} bytes")
        except ValueError:
            raise ApiError(400, "bad_request", "invalid Content-Length") from None
    ctype = request.headers.get("content-type", "")
    if not ctype.startswith("application/json"):
        raise ApiError(415, "unsupported_media_type", "Content-Type must be application/json")
    body = bytearray()
    async for chunk in request.stream():  # enforce limit even without Content-Length
        body.extend(chunk)
        if len(body) > s.max_request_bytes:
            raise ApiError(413, "payload_too_large",
                           f"request body exceeds {s.max_request_bytes} bytes")
    try:
        return json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ApiError(400, "malformed_json", "request body is not valid JSON") from None


def _status_for(resp) -> int:
    if resp.rejected and not (resp.accepted or resp.duplicates or resp.conflicts):
        return 422
    if resp.rejected or resp.conflicts:
        return 207
    return 200


@router.post("")
async def ingest_one(request: Request, _: Principal = Depends(require(Scope.WRITE)),
                     db: Session = Depends(get_db)) -> JSONResponse:
    payload = await _read_json(request)
    if not isinstance(payload, dict):
        raise ApiError(400, "bad_request", "body must be a single event object")
    from starlette.concurrency import run_in_threadpool
    resp = await run_in_threadpool(ingest, db, [payload], get_settings())
    return JSONResponse(resp.model_dump(), status_code=_status_for(resp))


@router.post("/batch")
async def ingest_batch(request: Request, _: Principal = Depends(require(Scope.WRITE)),
                       db: Session = Depends(get_db)) -> JSONResponse:
    s = get_settings()
    payload = await _read_json(request)
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        raise ApiError(400, "bad_request", 'body must be {"events": [...]}')
    if set(payload) - {"events"}:
        raise ApiError(400, "bad_request", "unexpected top-level fields")
    events = payload["events"]
    if not events:
        raise ApiError(400, "bad_request", "events must not be empty")
    if len(events) > s.max_batch_events:
        raise ApiError(413, "batch_too_large",
                       f"batch has {len(events)} events; limit is {s.max_batch_events}")
    from starlette.concurrency import run_in_threadpool
    resp = await run_in_threadpool(ingest, db, events, s)
    return JSONResponse(resp.model_dump(), status_code=_status_for(resp))

"""Administrative endpoints (admin scope). Every change is written to the audit log."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.auth import Principal, Scope, require
from app.costs import PricingIn, upsert_pricing
from app.db import get_db
from app.detection import RULES
from app.errors import ApiError
from app.models import AuditLog, Detection, Suppression

router = APIRouter(prefix="/api/admin", tags=["admin"])
ADMIN = Depends(require(Scope.ADMIN))


class PricingBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prices: list[PricingIn] = Field(..., min_length=1, max_length=500)


@router.post("/pricing")
def put_pricing(body: PricingBatch, p: Principal = ADMIN,
                db: Session = Depends(get_db)) -> dict[str, Any]:
    n = upsert_pricing(db, body.prices, p.actor)
    return {"upserted": n}


class SuppressionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule_id: str
    agent_id: str | None = Field(None, max_length=200)
    tool_name: str | None = Field(None, max_length=200)
    reason: str = Field(..., min_length=3, max_length=500)
    expires_at: datetime | None = None


@router.post("/suppressions", status_code=201)
def add_suppression(body: SuppressionIn, p: Principal = ADMIN,
                    db: Session = Depends(get_db)) -> dict[str, Any]:
    if body.rule_id not in RULES:
        raise ApiError(400, "unknown_rule", f"unknown rule_id '{body.rule_id}'")
    s = Suppression(**body.model_dump())
    db.add(s)
    db.flush()
    # Retroactively mark matching open detections; they are kept, not deleted.
    q = update(Detection).where(Detection.rule_id == body.rule_id,
                                Detection.suppressed_by.is_(None))
    if body.agent_id:
        q = q.where(Detection.agent_id == body.agent_id)
    if body.tool_name:
        q = q.where(Detection.details["tool_name"].astext == body.tool_name)
    res = db.execute(q.values(suppressed_by=s.id))
    db.add(AuditLog(actor=p.actor, action="suppression.create",
                    details=body.model_dump(mode="json") | {"id": s.id}))
    db.commit()
    return {"id": s.id, "suppressed_existing": res.rowcount}


@router.delete("/suppressions/{sid}")
def remove_suppression(sid: int, p: Principal = ADMIN,
                       db: Session = Depends(get_db)) -> dict[str, Any]:
    res = db.execute(delete(Suppression).where(Suppression.id == sid))
    if not res.rowcount:
        raise ApiError(404, "not_found", "suppression not found")
    db.execute(update(Detection).where(Detection.suppressed_by == sid).values(suppressed_by=None))
    db.add(AuditLog(actor=p.actor, action="suppression.delete", details={"id": sid}))
    db.commit()
    return {"deleted": sid}


@router.get("/audit")
def audit(_: Principal = ADMIN, db: Session = Depends(get_db),
          limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    rows = db.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)).scalars().all()
    return {"items": [{"id": r.id, "at": r.at, "actor": r.actor, "action": r.action,
                       "details": r.details} for r in rows]}

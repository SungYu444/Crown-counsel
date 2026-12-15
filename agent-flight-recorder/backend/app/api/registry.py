"""Agent registry API for Crown Counsel HQ."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth import Principal, Scope, require
from app.config import get_settings
from app.db import get_db
from app.errors import ApiError
from app.gateway import VALID_ROLES, VALID_RUNTIMES
from app.models import AuditLog, RegisteredAgent, Run
from app.reconstruction import RunStatus
from app.redaction import REDACTED, _segments, is_sensitive_key, is_token_count, redact_value
from app.services import run_status, utcnow

router = APIRouter(prefix="/api/registry", tags=["registry"])
READ = Depends(require(Scope.READ))
ADMIN = Depends(require(Scope.ADMIN))


class AgentIn(BaseModel):
    agent_id: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    runtime: str = Field(default="custom", max_length=32)
    role: str = Field(default="solo", max_length=32)
    parent_agent_id: str | None = Field(default=None, max_length=200)
    description: str | None = None
    connector_config: dict[str, Any] = Field(default_factory=dict)
    avatar_hue: int | None = None
    status: str | None = Field(default=None, max_length=32)


class AgentPatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    runtime: str | None = Field(default=None, max_length=32)
    role: str | None = Field(default=None, max_length=32)
    parent_agent_id: str | None = None
    description: str | None = None
    connector_config: dict[str, Any] | None = None
    avatar_hue: int | None = None
    status: str | None = Field(default=None, max_length=32)


def _hue_for(agent_id: str) -> int:
    return int(hashlib.md5(agent_id.encode()).hexdigest()[:4], 16) % 360


def _validate_runtime_role(runtime: str, role: str) -> None:
    if runtime not in VALID_RUNTIMES:
        raise ApiError(400, "invalid_runtime",
                       f"runtime must be one of: {', '.join(sorted(VALID_RUNTIMES))}")
    if role not in VALID_ROLES:
        raise ApiError(400, "invalid_role",
                       f"role must be one of: {', '.join(sorted(VALID_ROLES))}")


def _latest_event_types(db: Session, run_ids: list[str]) -> dict[str, str]:
    if not run_ids:
        return {}
    rows = db.execute(text("""
        SELECT DISTINCT ON (run_id) run_id, event_type
        FROM events
        WHERE run_id = ANY(:ids)
        ORDER BY run_id, occurred_at DESC
    """), {"ids": run_ids}).all()
    return {r.run_id: r.event_type for r in rows}


def _activity_state(agent: RegisteredAgent, active_run: Run | None,
                    settings, now: datetime, last_event_type: str | None = None) -> str:
    """Derive floor animation state from registry + latest run activity."""
    if agent.status == "error":
        return "error"
    stale = now - timedelta(seconds=settings.run_stale_after_s)
    hb = agent.last_heartbeat_at
    act = agent.last_activity_at
    online = agent.status == "online" or (hb and hb >= stale) or (act and act >= stale)
    if not online and not active_run:
        return "offline"
    if active_run is None:
        return "idle" if online else "offline"
    status = run_status(active_run, settings, now)
    if status is RunStatus.FAILED or (last_event_type or "").endswith("_FAILED"):
        return "error"
    if last_event_type == "APPROVAL_REQUESTED":
        return "waiting"
    if status is RunStatus.RUNNING:
        if (last_event_type or "").startswith("TOOL_"):
            return "tool"
        if (last_event_type or "").startswith("MODEL_") or last_event_type == "TASK_STARTED":
            return "thinking"
        return "thinking"
    if status is RunStatus.UNKNOWN:
        return "waiting"
    return "idle" if online else "offline"


_HEADER_NAME_KEYS = {"name", "key", "header", "header_name"}
_HEADER_VALUE_KEYS = {"value", "val", "header_value", "header_val"}
_HEADER_LINE = re.compile(r"^(\s*)([^:]+?)(\s*:\s*)(.*)$")
_LINE_BREAK = re.compile(r"(\r\n|\n|\r)")


def _canonical_key(key: str) -> str:
    return "_".join(_segments(key))


def _redact_header_entry(item: dict[str, Any]) -> dict[str, Any]:
    """Mask values of header entries addressed by name, not by the value's key.

    ``{"Name": "Authorization", "Value": "..."}`` survives key-based redaction
    because ``Value`` is not itself a credential field. Name and value keys are
    matched in any casing (``NAME`` / ``Header-Value``).
    """
    names = [
        val for key, val in item.items()
        if isinstance(key, str) and isinstance(val, str) and _canonical_key(key) in _HEADER_NAME_KEYS
    ]
    sensitive_names = [name for name in names if is_sensitive_key(name)]
    if not sensitive_names:
        return item

    def _mask(val: Any) -> Any:
        # ``{"name": "input_tokens", "value": 128}`` is a counter, same as the shared redactor.
        if all(is_token_count(name, val) for name in sensitive_names):
            return val
        return REDACTED

    redacted: dict[str, Any] = {}
    for key, val in item.items():
        canon = _canonical_key(key) if isinstance(key, str) else ""
        if canon in _HEADER_VALUE_KEYS:
            redacted[key] = _mask(val)
        elif isinstance(key, str) and is_sensitive_key(key) and not is_token_count(key, val):
            redacted[key] = REDACTED
        else:
            redacted[key] = val
    return redacted


def _redact_one_header_line(item: str) -> str:
    match = _HEADER_LINE.match(item)
    if match is None or not is_sensitive_key(match.group(2).strip()):
        return item
    return f"{match.group(1)}{match.group(2)}{match.group(3)}{REDACTED}"


def _redact_header_line(item: str) -> str:
    """Redact each header line. A multiline block is not one header.

    ``re`` must not swallow a later ``Authorization`` line because the block
    started with ``Accept``. Indented continuations of a sensitive line are
    part of that secret.
    """
    parts = _LINE_BREAK.split(item)
    out: list[str] = []
    fold_secret = False
    for index, part in enumerate(parts):
        if index % 2:
            out.append(part)
            continue
        if fold_secret and part[:1] in (" ", "\t"):
            lead = len(part) - len(part.lstrip(" \t"))
            out.append(part[:lead] + REDACTED)
            continue
        # A sensitive name still folds when value redaction already rewrote the
        # first line, so ``Authorization: [REDACTED]`` does not leave the
        # indented remainder of a JWT or API key visible.
        match = _HEADER_LINE.match(part)
        fold_secret = match is not None and is_sensitive_key(match.group(2).strip())
        out.append(_redact_one_header_line(part))
    return "".join(out)


def _is_credential_pair(value: list[Any]) -> bool:
    """True for ``["Authorization", "<secret>"]`` style header pairs.

    Numeric token counts such as ``["input_tokens", 128]`` stay.
    """
    if len(value) != 2 or not isinstance(value[0], str):
        return False
    if is_token_count(value[0], value[1]):
        return False
    return is_sensitive_key(value[0])


def _scrub_credential_shapes(value: Any, depth: int = 0) -> Any:
    """Catch credential shapes that are not stored under a sensitive key.

    Key-based redaction leaves name/value pairs, two-element header arrays,
    and ``Authorization: ...`` lines intact. Those show up in any casing, inside
    lists, and as ordinary dict values.
    """
    if depth > 20:
        return value
    if isinstance(value, str):
        return _redact_header_line(value)
    if isinstance(value, (list, tuple)):
        items = list(value)
        if _is_credential_pair(items):
            return [_scrub_credential_shapes(items[0], depth + 1), REDACTED]
        return [_scrub_credential_shapes(item, depth + 1) for item in items]
    if not isinstance(value, dict):
        return value
    out = {
        key: _scrub_credential_shapes(item, depth + 1)
        for key, item in value.items()
    }
    return _redact_header_entry(out)


def _public_connector_config(config: dict[str, Any] | None) -> dict[str, Any]:
    """Credential-free connector config for every registry HTTP response.

    List, get, floor, create, and patch all serialize through ``agent_to_dict``.
    No caller needs the stored secrets in that payload: the control gateway
    reads ``RegisteredAgent.connector_config`` on the ORM row when it delivers
    a webhook. Redaction is the shared recursive key/value pass used for
    events, plus header name/value pairs, so nested passwords, tokens, private
    keys, and authorization headers are removed at any depth and in any casing.
    Non-secret fields such as webhook URLs and timeouts stay.
    """
    redacted = redact_value(config or {})
    if not isinstance(redacted, dict):
        return {}
    return _scrub_credential_shapes(redacted)


def agent_to_dict(agent: RegisteredAgent, *, activity: str | None = None,
                  active_run: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "agent_id": agent.agent_id,
        "display_name": agent.display_name,
        "runtime": agent.runtime,
        "role": agent.role,
        "parent_agent_id": agent.parent_agent_id,
        "status": agent.status,
        "description": agent.description,
        "connector_config": _public_connector_config(agent.connector_config),
        "avatar_hue": agent.avatar_hue,
        "last_heartbeat_at": agent.last_heartbeat_at,
        "last_activity_at": agent.last_activity_at,
        "created_at": agent.created_at,
        "updated_at": agent.updated_at,
        "activity": activity,
        "active_run": active_run,
    }


def _latest_open_runs(db: Session, agent_ids: list[str]) -> dict[str, Run]:
    if not agent_ids:
        return {}
    # Pick the most recently active open run per agent
    rows = db.execute(
        select(Run).where(
            Run.agent_id.in_(agent_ids),
            Run.terminal_event_type.is_(None),
            Run.interrupted.is_(False),
        ).order_by(Run.last_event_at.desc())
    ).scalars().all()
    out: dict[str, Run] = {}
    for r in rows:
        if r.agent_id not in out:
            out[r.agent_id] = r
    return out


@router.get("/agents")
def list_agents(_: Principal = READ, db: Session = Depends(get_db)) -> dict[str, Any]:
    agents = db.execute(select(RegisteredAgent).order_by(RegisteredAgent.display_name)).scalars().all()
    settings = get_settings()
    now = utcnow()
    opens = _latest_open_runs(db, [a.agent_id for a in agents])
    last_types = _latest_event_types(db, [r.run_id for r in opens.values()])
    items = []
    for a in agents:
        run = opens.get(a.agent_id)
        last_type = last_types.get(run.run_id) if run else None
        activity = _activity_state(a, run, settings, now, last_type)
        active = None
        if run:
            active = {
                "run_id": run.run_id,
                "name": run.name,
                "status": run_status(run, settings, now).value,
                "orchestration_id": run.orchestration_id,
                "parent_run_id": run.parent_run_id,
            }
        items.append(agent_to_dict(a, activity=activity, active_run=active))
    return {"agents": items, "count": len(items)}


@router.get("/agents/{agent_id}")
def get_agent(agent_id: str, _: Principal = READ, db: Session = Depends(get_db)) -> dict[str, Any]:
    agent = db.get(RegisteredAgent, agent_id)
    if agent is None:
        raise ApiError(404, "not_found", "agent not registered")
    settings = get_settings()
    now = utcnow()
    opens = _latest_open_runs(db, [agent_id])
    run = opens.get(agent_id)
    last_type = None
    if run:
        last_type = _latest_event_types(db, [run.run_id]).get(run.run_id)
    active = None
    if run:
        active = {
            "run_id": run.run_id,
            "name": run.name,
            "status": run_status(run, settings, now).value,
            "orchestration_id": run.orchestration_id,
            "parent_run_id": run.parent_run_id,
        }
    return agent_to_dict(agent, activity=_activity_state(agent, run, settings, now, last_type),
                         active_run=active)


@router.post("/agents", status_code=201)
def create_agent(body: AgentIn, principal: Principal = ADMIN,
                 db: Session = Depends(get_db)) -> dict[str, Any]:
    _validate_runtime_role(body.runtime, body.role)
    if db.get(RegisteredAgent, body.agent_id) is not None:
        raise ApiError(409, "conflict", "agent_id already registered")
    if body.parent_agent_id and db.get(RegisteredAgent, body.parent_agent_id) is None:
        raise ApiError(400, "invalid_parent", "parent_agent_id is not registered")
    hue = body.avatar_hue if body.avatar_hue is not None else _hue_for(body.agent_id)
    agent = RegisteredAgent(
        agent_id=body.agent_id,
        display_name=body.display_name,
        runtime=body.runtime,
        role=body.role,
        parent_agent_id=body.parent_agent_id,
        description=body.description,
        connector_config=body.connector_config or {},
        avatar_hue=hue % 360,
        status=body.status or "offline",
    )
    db.add(agent)
    db.add(AuditLog(actor=principal.actor, action="registry.create",
                    details={"agent_id": body.agent_id, "runtime": body.runtime}))
    db.commit()
    db.refresh(agent)
    return agent_to_dict(agent, activity="offline")


@router.patch("/agents/{agent_id}")
def patch_agent(agent_id: str, body: AgentPatch, principal: Principal = ADMIN,
                db: Session = Depends(get_db)) -> dict[str, Any]:
    agent = db.get(RegisteredAgent, agent_id)
    if agent is None:
        raise ApiError(404, "not_found", "agent not registered")
    data = body.model_dump(exclude_unset=True)
    if "runtime" in data or "role" in data:
        _validate_runtime_role(data.get("runtime", agent.runtime), data.get("role", agent.role))
    if "parent_agent_id" in data and data["parent_agent_id"]:
        if data["parent_agent_id"] == agent_id:
            raise ApiError(400, "invalid_parent", "agent cannot be its own parent")
        if db.get(RegisteredAgent, data["parent_agent_id"]) is None:
            raise ApiError(400, "invalid_parent", "parent_agent_id is not registered")
    for k, v in data.items():
        setattr(agent, k, v)
    agent.updated_at = datetime.now(timezone.utc)
    db.add(AuditLog(actor=principal.actor, action="registry.patch",
                    details={"agent_id": agent_id, "fields": list(data)}))
    db.commit()
    db.refresh(agent)
    return agent_to_dict(agent)


@router.delete("/agents/{agent_id}")
def delete_agent(agent_id: str, principal: Principal = ADMIN,
                 db: Session = Depends(get_db)) -> dict[str, str]:
    agent = db.get(RegisteredAgent, agent_id)
    if agent is None:
        raise ApiError(404, "not_found", "agent not registered")
    db.delete(agent)
    db.add(AuditLog(actor=principal.actor, action="registry.delete",
                    details={"agent_id": agent_id}))
    db.commit()
    return {"status": "deleted", "agent_id": agent_id}


@router.get("/floor")
def floor_snapshot(_: Principal = READ, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Live floor payload: registered agents + activity + orchestration clusters."""
    settings = get_settings()
    now = utcnow()
    agents = db.execute(select(RegisteredAgent).order_by(RegisteredAgent.display_name)).scalars().all()
    opens = _latest_open_runs(db, [a.agent_id for a in agents])
    last_types = _latest_event_types(db, [r.run_id for r in opens.values()])
    workers = []
    orchestrations: dict[str, list[str]] = {}
    for a in agents:
        run = opens.get(a.agent_id)
        last_type = last_types.get(run.run_id) if run else None
        activity = _activity_state(a, run, settings, now, last_type)
        orch = run.orchestration_id if run else None
        if orch:
            orchestrations.setdefault(orch, []).append(a.agent_id)
        workers.append({
            **agent_to_dict(a, activity=activity, active_run={
                "run_id": run.run_id,
                "name": run.name,
                "status": run_status(run, settings, now).value,
                "orchestration_id": run.orchestration_id,
                "parent_run_id": run.parent_run_id,
                "role": run.role or a.role,
            } if run else None),
            "x": None,  # client lays out; server provides hierarchy hints
            "y": None,
        })
    return {
        "workers": workers,
        "orchestrations": [
            {"orchestration_id": oid, "agent_ids": ids} for oid, ids in orchestrations.items()
        ],
        "server_time": now,
    }

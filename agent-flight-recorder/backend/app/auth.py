"""API key authentication, scopes and per-key rate limiting."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum

from fastapi import Depends, Request
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.errors import ApiError
from app.models import ApiKey, AuditLog, RegisteredAgent

KEY_PREFIX = "afr_"


class Scope(StrEnum):
    READ = "read"
    WRITE = "write"
    ADMIN = "admin"
    CHAT = "chat"


def generate_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_key(raw: str) -> str:
    # Keys carry 256 bits of entropy, so a fast unsalted hash is sufficient.
    return hashlib.sha256(raw.encode()).hexdigest()


def create_api_key(db: Session, name: str, scopes: list[str], actor: str = "cli",
                   agent_id: str | None = None) -> str:
    parsed = sorted({Scope(s).value for s in scopes})
    if not parsed:
        raise ValueError("at least one scope required")
    bound = _normalize_agent_binding(db, parsed, agent_id)
    raw = generate_key()
    row = ApiKey(name=name, prefix=raw[:12], key_hash=hash_key(raw), scopes=parsed,
                 agent_id=bound)
    db.add(row)
    db.flush()
    db.add(AuditLog(actor=actor, action="api_key.create",
                    details={"key_id": row.id, "name": name, "scopes": parsed,
                             "agent_id": bound}))
    db.commit()
    return raw


def _normalize_agent_binding(db: Session, scopes: list[str],
                             agent_id: str | None) -> str | None:
    """Return the registered agent a write key may act as, or None if unbound."""
    if agent_id is None:
        return None
    bound = agent_id.strip()
    if not bound or len(bound) > 200:
        raise ValueError("agent_id must be 1..200 characters")
    if Scope.WRITE.value not in scopes:
        raise ValueError("agent_id binding requires the write scope")
    if db.get(RegisteredAgent, bound) is None:
        raise ValueError("agent_id is not registered")
    return bound


def revoke_api_key(db: Session, key_id: int, actor: str = "cli") -> bool:
    res = db.execute(update(ApiKey).where(ApiKey.id == key_id, ApiKey.revoked_at.is_(None))
                     .values(revoked_at=datetime.now(timezone.utc)))
    db.add(AuditLog(actor=actor, action="api_key.revoke", details={"key_id": key_id}))
    db.commit()
    return res.rowcount > 0


@dataclass(frozen=True)
class Principal:
    key_id: int
    name: str
    scopes: frozenset[str]
    # Registered agent this key may poll and reply as. None for unbound keys.
    agent_id: str | None = None

    @property
    def actor(self) -> str:
        return f"key:{self.key_id}:{self.name}"


class _TokenBucket:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[int, tuple[float, float]] = {}

    def allow(self, key: int, rate: float, burst: int, cost: float = 1.0) -> bool:
        now = time.monotonic()
        with self._lock:
            tokens, last = self._buckets.get(key, (float(burst), now))
            tokens = min(float(burst), tokens + (now - last) * rate)
            if tokens < cost:
                self._buckets[key] = (tokens, now)
                return False
            self._buckets[key] = (tokens - cost, now)
            if len(self._buckets) > 10_000:
                self._buckets.clear()
            return True


rate_limiter = _TokenBucket()
_last_used_written: dict[int, float] = {}


def _extract_key(request: Request) -> str | None:
    auth = request.headers.get("authorization")
    if auth and auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-api-key")


def _authenticate(request: Request, db: Session) -> Principal:
    raw = _extract_key(request)
    if not raw:
        raise ApiError(401, "unauthenticated", "missing API key (Authorization: Bearer <key>)")
    digest = hash_key(raw)
    row = db.execute(select(ApiKey).where(ApiKey.key_hash == digest)).scalar_one_or_none()
    if row is None or not hmac.compare_digest(row.key_hash, digest) or row.revoked_at is not None:
        raise ApiError(401, "unauthenticated", "invalid or revoked API key")
    now = time.monotonic()
    if now - _last_used_written.get(row.id, 0) > 60:
        _last_used_written[row.id] = now
        db.execute(update(ApiKey).where(ApiKey.id == row.id)
                   .values(last_used_at=datetime.now(timezone.utc)))
        db.commit()
    return Principal(row.id, row.name, frozenset(row.scopes), row.agent_id)


def require(scope: Scope):
    def dep(request: Request, db: Session = Depends(get_db)) -> Principal:
        p = _authenticate(request, db)
        if scope.value not in p.scopes:
            raise ApiError(403, "forbidden", f"API key lacks '{scope.value}' scope")
        s = get_settings()
        if not rate_limiter.allow(p.key_id, s.rate_limit_per_second, s.rate_limit_burst):
            raise ApiError(429, "rate_limited", "rate limit exceeded; retry later",
                           headers={"Retry-After": "1"})
        request.state.principal = p
        return p
    return dep


def require_any(*scopes: Scope):
    """Accept a key that has at least one of the listed scopes."""
    wanted = frozenset(s.value for s in scopes)

    def dep(request: Request, db: Session = Depends(get_db)) -> Principal:
        p = _authenticate(request, db)
        if p.scopes.isdisjoint(wanted):
            raise ApiError(403, "forbidden",
                           f"API key lacks one of: {', '.join(sorted(wanted))}")
        s = get_settings()
        if not rate_limiter.allow(p.key_id, s.rate_limit_per_second, s.rate_limit_burst):
            raise ApiError(429, "rate_limited", "rate limit exceeded; retry later",
                           headers={"Retry-After": "1"})
        request.state.principal = p
        return p
    return dep


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ago(seconds: float) -> datetime:
    return utcnow() - timedelta(seconds=seconds)

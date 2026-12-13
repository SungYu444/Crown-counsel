"""Test fixtures. Integration tests run against a real PostgreSQL.

Uses AFR_TEST_DATABASE_URL if set (e.g. CI service container); otherwise starts
an embedded PostgreSQL via ``pgserver`` in a temporary directory.
"""
from __future__ import annotations

import os
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import pytest

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))


def _database_url() -> str:
    url = os.environ.get("AFR_TEST_DATABASE_URL")
    if url:
        # The suite drops the public schema; refuse anything that is not clearly a test DB.
        if "test" not in url.rsplit("/", 1)[-1].split("?", 1)[0].lower():
            raise RuntimeError("AFR_TEST_DATABASE_URL database name must contain 'test'")
        return url
    import pgserver
    data = Path(tempfile.gettempdir()) / "afr-test-pg"
    srv = pgserver.get_server(str(data), cleanup_mode=None)
    out = srv.psql("SELECT 1 FROM pg_database WHERE datname='afr_test';")
    if "1 row" not in out:
        srv.psql("CREATE DATABASE afr_test;")
    # Swap the database name without splitting on '/' inside a Unix-socket host path.
    parts = urlsplit(srv.get_uri())
    uri = urlunsplit(parts._replace(path="/afr_test"))
    if uri.startswith("postgresql://"):
        uri = "postgresql+psycopg://" + uri[len("postgresql://"):]
    return uri


os.environ["AFR_DATABASE_URL"] = _database_url()
os.environ.setdefault("AFR_ENVIRONMENT", "test")
os.environ["AFR_DETECTION_ENABLED"] = "false"
os.environ.setdefault("AFR_RATE_LIMIT_BURST", "100000")
os.environ.setdefault("AFR_RATE_LIMIT_PER_SECOND", "100000")
os.environ.setdefault("AFR_LOG_LEVEL", "WARNING")


@pytest.fixture(scope="session")
def migrated() -> str:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text

    url = os.environ["AFR_DATABASE_URL"]
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    eng.dispose()
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(cfg, "head")
    return url


@pytest.fixture()
def db(migrated):
    from sqlalchemy import text

    from app.costs import pricing_cache
    from app.db import SessionLocal
    s = SessionLocal()
    s.execute(text("TRUNCATE events, runs, detections, suppressions, pricing, api_keys, "
                   "audit_log, registered_agents, chat_threads, chat_messages "
                   "RESTART IDENTITY"))
    s.commit()
    pricing_cache.invalidate()
    yield s
    s.close()


@pytest.fixture()
def client(db):
    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def keys(db) -> dict[str, str]:
    from app.auth import create_api_key
    return {
        "write": create_api_key(db, "w", ["write"]),
        "read": create_api_key(db, "r", ["read"]),
        "admin": create_api_key(db, "a", ["admin", "read", "chat"]),
        "chat": create_api_key(db, "c", ["chat", "read"]),
    }


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"


def span_id() -> str:
    return uuid.uuid4().hex[:16]


def ev(event_type: str, *, run_id: str = "run-1", span: str = "a" * 16,
       parent: str | None = None, seq: int = 0, ts: datetime | None = None,
       producer: str | None = "11111111-1111-1111-1111-111111111111", **extra: Any) -> dict:
    from app.event_types import spec_for
    d = {
        "event_id": str(uuid.uuid4()), "schema_version": "1.0", "agent_id": "agent-1",
        "session_id": "sess-1", "run_id": run_id, "trace_id": TRACE, "span_id": span,
        "parent_span_id": parent, "event_type": event_type,
        "timestamp": (ts or datetime.now(timezone.utc)).isoformat(),
        "sequence_number": seq, "status": spec_for(event_type).status.value, "metadata": {},
    }
    if producer:
        d["producer_id"] = producer
    d.update(extra)
    return d

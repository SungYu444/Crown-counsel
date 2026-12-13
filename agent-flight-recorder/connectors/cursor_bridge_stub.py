#!/usr/bin/env python3
"""Cursor agent bridge stub for Crown Counsel.

Cursor sessions do not yet expose a stable remote chat API for every agent.
This stub:
  - Registers heartbeats so a Cursor-side agent appears on the Floor
  - Queues outbound HQ messages for a local Cursor operator / future API
  - Accepts manual replies from stdin for wiring tests

Environment: AFR_ENDPOINT, AFR_API_KEY (write, --agent-id = AFR_AGENT_ID), AFR_AGENT_ID
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path


QUEUE_FILE = Path(os.environ.get("CURSOR_QUEUE_FILE", ".cursor-counsel-queue.jsonl"))


def env(name: str) -> str:
    v = os.environ.get(name)
    if not v:
        sys.exit(f"missing {name}")
    return v


def api(method: str, path: str, key: str, body: dict | None = None) -> dict:
    endpoint = env("AFR_ENDPOINT").rstrip("/")
    data = None if body is None else json.dumps(body).encode()
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{endpoint}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode() or "{}")


def heartbeat(agent_id: str, key: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    event = {
        "event_id": str(uuid.uuid4()),
        "schema_version": "1.0",
        "agent_id": agent_id,
        "session_id": "cursor-bridge",
        "run_id": f"cursor-hb-{agent_id}",
        "trace_id": uuid.uuid4().hex,
        "span_id": uuid.uuid4().hex[:16],
        "event_type": "HEARTBEAT",
        "timestamp": now,
        "sequence_number": int(time.time()),
        "status": "info",
        "metadata": {"source": "cursor_bridge_stub"},
    }
    api("POST", "/api/events", key, event)


def main() -> None:
    key = env("AFR_API_KEY")
    agent_id = env("AFR_AGENT_ID")
    print(f"cursor bridge stub for {agent_id}; queue → {QUEUE_FILE}")
    while True:
        try:
            heartbeat(agent_id, key)
            pending = api(
                "GET",
                f"/api/chat/agent/pending?agent_id={urllib.parse.quote(agent_id)}",
                key,
            )
            for msg in pending.get("messages") or []:
                with QUEUE_FILE.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(msg) + "\n")
                print(f"queued for Cursor: {msg.get('content', '')[:80]!r}")
                # Auto-ack with a stub so Inbox shows activity; replace with real Cursor reply.
                api("POST", "/api/chat/agent/reply", key, {
                    "agent_id": agent_id,
                    "thread_id": msg.get("thread_id"),
                    "content": (
                        "[cursor-stub] Message queued locally. "
                        "Wire this bridge to your Cursor agent session when available."
                    ),
                    "metadata": {"queued": True},
                })
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
        time.sleep(float(os.environ.get("POLL_INTERVAL_S", "5")))


if __name__ == "__main__":
    main()

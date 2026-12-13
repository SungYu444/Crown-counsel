#!/usr/bin/env python3
"""Generic VPS agent worker for Crown Counsel.

Any long-running agent on a VPS can use this pattern:
  - Poll /api/chat/agent/pending for tasks/chat
  - Reply via /api/chat/agent/reply
  - Emit telemetry with the flight_recorder SDK (optional)

Environment: AFR_ENDPOINT, AFR_API_KEY (write, --agent-id = AFR_AGENT_ID), AFR_AGENT_ID, POLL_INTERVAL_S
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


def env(name: str) -> str:
    v = os.environ.get(name)
    if not v:
        print(f"missing {name}", file=sys.stderr)
        sys.exit(2)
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


def handle_message(content: str, message_type: str) -> str:
    """Replace with your agent logic. Supports future orchestration types."""
    if message_type == "assign":
        return f"Accepted assignment: {content[:200]}"
    if message_type == "cancel":
        return f"Cancelled: {content[:200]}"
    if message_type == "escalate":
        return f"Escalation noted: {content[:200]}"
    return f"VPS agent processed: {content[:400]}"


def maybe_sdk_heartbeat(agent_id: str) -> None:
    try:
        from flight_recorder import Recorder
    except ImportError:
        return
    endpoint = env("AFR_ENDPOINT")
    key = env("AFR_API_KEY")
    rec = Recorder(endpoint=endpoint, api_key=key, agent_id=agent_id, heartbeat_interval_s=0)
    rec.emit_heartbeat()
    rec.shutdown()


def main() -> None:
    key = env("AFR_API_KEY")
    agent_id = env("AFR_AGENT_ID")
    interval = float(os.environ.get("POLL_INTERVAL_S", "3"))
    print(f"vps worker {agent_id} starting")
    while True:
        try:
            pending = api(
                "GET",
                f"/api/chat/agent/pending?agent_id={urllib.parse.quote(agent_id)}",
                key,
            )
            for msg in pending.get("messages") or []:
                reply = handle_message(msg.get("content") or "", msg.get("message_type") or "chat")
                api("POST", "/api/chat/agent/reply", key, {
                    "agent_id": agent_id,
                    "thread_id": msg.get("thread_id"),
                    "content": reply,
                    "message_type": msg.get("message_type") or "chat",
                })
                print(f"handled {msg.get('id')}")
        except urllib.error.HTTPError as exc:
            print(f"HTTP {exc.code}", file=sys.stderr)
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
        time.sleep(interval)


if __name__ == "__main__":
    main()

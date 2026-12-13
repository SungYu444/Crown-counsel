#!/usr/bin/env python3
"""Hermes ↔ Crown Counsel bridge.

Runs alongside a Hermes agent on a VPS. It:
  1. Polls Crown Counsel for outbound chat messages (or you can set webhook_url).
  2. Forwards each message to a local Hermes chat hook / HTTP endpoint.
  3. Posts Hermes replies back to Crown Counsel.
  4. Optionally emits Flight Recorder heartbeats so the Floor shows the agent online.

Environment:
  AFR_ENDPOINT       e.g. https://crown.example.com
  AFR_API_KEY        write-scoped key created with --agent-id equal to AFR_AGENT_ID
  AFR_AGENT_ID       registered agent_id (e.g. hermes-vps)
  HERMES_CHAT_URL    optional local URL that accepts POST {"content": "..."}
                     If unset, replies with a stub acknowledgement (for wiring tests).
  POLL_INTERVAL_S    default 3

Register the agent first (admin key):

  curl -X POST "$AFR_ENDPOINT/api/registry/agents" \\
    -H "Authorization: Bearer $ADMIN_KEY" -H "Content-Type: application/json" \\
    -d '{"agent_id":"hermes-vps","display_name":"Hermes","runtime":"hermes","role":"solo"}'
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone


def _env(name: str, default: str | None = None) -> str:
    v = os.environ.get(name, default)
    if not v:
        print(f"missing required env {name}", file=sys.stderr)
        sys.exit(2)
    return v


def _req(method: str, url: str, key: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode() or "{}"
        return json.loads(raw)


def forward_to_hermes(chat_url: str | None, content: str) -> str:
    if not chat_url:
        return f"[hermes-bridge stub] received: {content[:200]}"
    payload = json.dumps({"content": content}).encode()
    req = urllib.request.Request(
        chat_url, data=payload,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read().decode()
        try:
            parsed = json.loads(raw)
            return str(parsed.get("reply") or parsed.get("content") or raw)
        except json.JSONDecodeError:
            return raw or "(empty hermes response)"


def emit_heartbeat(endpoint: str, key: str, agent_id: str) -> None:
    """Best-effort heartbeat via events API so the Floor marks the agent online."""
    now = datetime.now(timezone.utc).isoformat()
    run_id = f"heartbeat-{agent_id}"
    event = {
        "event_id": str(uuid.uuid4()),
        "schema_version": "1.0",
        "agent_id": agent_id,
        "session_id": "bridge",
        "run_id": run_id,
        "trace_id": uuid.uuid4().hex,
        "span_id": uuid.uuid4().hex[:16],
        "parent_span_id": None,
        "event_type": "HEARTBEAT",
        "timestamp": now,
        "sequence_number": int(time.time()),
        "status": "info",
        "metadata": {"source": "hermes_bridge"},
    }
    try:
        _req("POST", f"{endpoint.rstrip('/')}/api/events", key, event)
    except Exception as exc:
        print(f"heartbeat failed: {exc}", file=sys.stderr)


def main() -> None:
    endpoint = _env("AFR_ENDPOINT").rstrip("/")
    key = _env("AFR_API_KEY")
    agent_id = _env("AFR_AGENT_ID")
    hermes_url = os.environ.get("HERMES_CHAT_URL") or None
    interval = float(os.environ.get("POLL_INTERVAL_S", "3"))
    print(f"hermes bridge polling {endpoint} as {agent_id}")
    while True:
        try:
            emit_heartbeat(endpoint, key, agent_id)
            pending = _req(
                "GET",
                f"{endpoint}/api/chat/agent/pending?agent_id={urllib.parse.quote(agent_id)}",
                key,
            )
            for msg in pending.get("messages") or []:
                content = msg.get("content") or ""
                thread_id = msg.get("thread_id")
                print(f"→ hermes: {content[:80]!r}")
                try:
                    reply = forward_to_hermes(hermes_url, content)
                except Exception as exc:
                    reply = f"[bridge error contacting Hermes: {exc}]"
                _req("POST", f"{endpoint}/api/chat/agent/reply", key, {
                    "agent_id": agent_id,
                    "thread_id": thread_id,
                    "content": reply,
                })
                print(f"← counsel: {reply[:80]!r}")
        except urllib.error.HTTPError as exc:
            print(f"HTTP {exc.code}: {exc.read().decode()[:200]}", file=sys.stderr)
        except Exception as exc:
            print(f"loop error: {exc}", file=sys.stderr)
        time.sleep(interval)


if __name__ == "__main__":
    main()

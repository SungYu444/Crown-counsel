"""Crown Counsel HQ: registry, chat gateway, orchestration metadata."""
from __future__ import annotations

from tests.conftest import auth, ev


def test_registry_crud(client, keys):
    r = client.post("/api/registry/agents", headers=auth(keys["admin"]), json={
        "agent_id": "hermes-1",
        "display_name": "Hermes",
        "runtime": "hermes",
        "role": "solo",
        "description": "VPS research agent",
        "connector_config": {"webhook_url": ""},
    })
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["agent_id"] == "hermes-1"
    assert body["runtime"] == "hermes"
    assert "activity" in body

    listed = client.get("/api/registry/agents", headers=auth(keys["read"]))
    assert listed.status_code == 200
    assert listed.json()["count"] == 1

    patched = client.patch("/api/registry/agents/hermes-1", headers=auth(keys["admin"]), json={
        "role": "supervisor",
        "status": "online",
    })
    assert patched.status_code == 200
    assert patched.json()["role"] == "supervisor"
    assert patched.json()["status"] == "online"

    floor = client.get("/api/registry/floor", headers=auth(keys["read"]))
    assert floor.status_code == 200
    assert len(floor.json()["workers"]) == 1
    assert floor.json()["workers"][0]["activity"] in {
        "idle", "offline", "thinking", "tool", "waiting", "error",
    }


def test_chat_send_and_agent_poll(client, keys, db):
    from app.auth import create_api_key

    client.post("/api/registry/agents", headers=auth(keys["admin"]), json={
        "agent_id": "vps-bot",
        "display_name": "VPS Bot",
        "runtime": "vps",
        "role": "solo",
    })
    agent_key = create_api_key(db, "vps-bot", ["write"], agent_id="vps-bot")
    sent = client.post("/api/chat/send", headers=auth(keys["chat"]), json={
        "agent_id": "vps-bot",
        "content": "Hello worker",
    })
    assert sent.status_code == 200, sent.text
    data = sent.json()
    assert data["message"]["direction"] == "outbound"
    assert data["delivery"]["status"] == "pending"
    thread_id = data["thread_id"]

    pending = client.get("/api/chat/agent/pending", headers=auth(agent_key),
                         params={"agent_id": "vps-bot"})
    assert pending.status_code == 200
    assert pending.json()["count"] == 1
    assert pending.json()["messages"][0]["content"] == "Hello worker"

    # Second poll is empty (acked)
    pending2 = client.get("/api/chat/agent/pending", headers=auth(agent_key),
                          params={"agent_id": "vps-bot"})
    assert pending2.json()["count"] == 0

    reply = client.post("/api/chat/agent/reply", headers=auth(agent_key), json={
        "agent_id": "vps-bot",
        "thread_id": thread_id,
        "content": "Acknowledged",
    })
    assert reply.status_code == 200, reply.text
    assert reply.json()["message"]["direction"] == "inbound"

    msgs = client.get(f"/api/chat/threads/{thread_id}/messages", headers=auth(keys["read"]))
    assert msgs.status_code == 200
    assert len(msgs.json()["messages"]) == 2

    threads = client.get("/api/chat/threads", headers=auth(keys["read"]))
    assert threads.json()["count"] >= 1


def test_echo_connector_delivers(client, keys):
    client.post("/api/registry/agents", headers=auth(keys["admin"]), json={
        "agent_id": "echo-1",
        "display_name": "Echo",
        "runtime": "echo",
    })
    sent = client.post("/api/chat/send", headers=auth(keys["admin"]), json={
        "agent_id": "echo-1",
        "content": "ping",
    })
    assert sent.status_code == 200
    assert sent.json()["delivery"]["status"] == "delivered"


def test_orchestration_metadata_on_run(client, keys):
    client.post("/api/registry/agents", headers=auth(keys["admin"]), json={
        "agent_id": "supervisor",
        "display_name": "Boss",
        "runtime": "vps",
        "role": "supervisor",
    })
    client.post("/api/registry/agents", headers=auth(keys["admin"]), json={
        "agent_id": "worker-a",
        "display_name": "Worker A",
        "runtime": "vps",
        "role": "worker",
        "parent_agent_id": "supervisor",
    })
    span = "b" * 16
    events = [
        ev("RUN_STARTED", run_id="orch-run-1", span=span, seq=0, agent_id="worker-a",
           metadata={"parent_run_id": "boss-run", "orchestration_id": "orch-99",
                     "parent_agent_id": "supervisor", "role": "worker"}),
        ev("RUN_COMPLETED", run_id="orch-run-1", span=span, seq=1, agent_id="worker-a",
           metadata={"orchestration_id": "orch-99"}),
    ]
    # fix agent_id in helper — ev hardcodes agent-1; pass via update
    for e in events:
        e["agent_id"] = "worker-a"
    r = client.post("/api/events/batch", headers=auth(keys["write"]), json={"events": events})
    assert r.status_code == 200, r.text
    assert r.json()["accepted"] == 2

    run = client.get("/api/runs/orch-run-1", headers=auth(keys["read"]))
    assert run.status_code == 200
    body = run.json()
    assert body.get("orchestration_id") == "orch-99"
    assert body.get("parent_run_id") == "boss-run"
    assert body.get("parent_agent_id") == "supervisor"
    assert body.get("role") == "worker"


def test_agent_chat_identity_follows_the_key(client, keys, db):
    """A write key can only drain and reply as the agent it was minted for."""
    from app.auth import create_api_key

    for agent_id, name in (("agent-a", "A"), ("agent-b", "B")):
        created = client.post("/api/registry/agents", headers=auth(keys["admin"]), json={
            "agent_id": agent_id, "display_name": name, "runtime": "vps",
        })
        assert created.status_code == 201, created.text
    key_a = create_api_key(db, "agent-a", ["write"], agent_id="agent-a")
    key_b = create_api_key(db, "agent-b", ["write"], agent_id="agent-b")

    sent = client.post("/api/chat/send", headers=auth(keys["chat"]), json={
        "agent_id": "agent-b", "content": "for B only",
    })
    assert sent.status_code == 200, sent.text
    thread_id = sent.json()["thread_id"]

    unbound = client.get("/api/chat/agent/pending", headers=auth(keys["write"]),
                         params={"agent_id": "agent-b"})
    assert unbound.status_code == 403

    cross = client.get("/api/chat/agent/pending", headers=auth(key_a),
                       params={"agent_id": "agent-b"})
    assert cross.status_code == 403

    forged = client.post("/api/chat/agent/reply", headers=auth(key_a), json={
        "agent_id": "agent-b", "content": "I am B",
    })
    assert forged.status_code == 403

    # The failed calls must not acknowledge B's queue or insert a reply.
    pending = client.get("/api/chat/agent/pending", headers=auth(key_b),
                         params={"agent_id": "agent-b"})
    assert pending.status_code == 200
    assert pending.json()["count"] == 1
    assert pending.json()["messages"][0]["content"] == "for B only"

    msgs = client.get(f"/api/chat/threads/{thread_id}/messages", headers=auth(keys["read"]))
    assert [m["direction"] for m in msgs.json()["messages"]] == ["outbound"]


def test_create_key_agent_binding_rules(db):
    import pytest

    from app.auth import create_api_key

    with pytest.raises(ValueError, match="not registered"):
        create_api_key(db, "missing", ["write"], agent_id="no-such-agent")
    with pytest.raises(ValueError, match="write scope"):
        create_api_key(db, "reader", ["read"], agent_id="no-such-agent")


def test_chat_requires_scope(client, keys):
    client.post("/api/registry/agents", headers=auth(keys["admin"]), json={
        "agent_id": "x", "display_name": "X", "runtime": "echo",
    })
    denied = client.post("/api/chat/send", headers=auth(keys["read"]), json={
        "agent_id": "x", "content": "nope",
    })
    assert denied.status_code == 403

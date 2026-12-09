"""API integration tests against a real PostgreSQL database."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from tests.conftest import auth, ev, span_id

R = "0123456789abcdef"


def post(client, key, events):
    return client.post("/api/events/batch", json={"events": events}, headers=auth(key))


def test_health_and_ready(client):
    assert client.get("/health").json()["status"] == "ok"
    r = client.get("/ready")
    assert r.status_code == 200 and r.json()["status"] == "ready"


def test_security_headers(client):
    h = client.get("/health").headers
    assert "default-src" in h["content-security-policy"]
    assert h["x-content-type-options"] == "nosniff"


def test_auth_required_and_scopes_separated(client, keys):
    e = ev("RUN_STARTED", span=R)
    assert client.post("/api/events", json=e).status_code == 401
    assert client.post("/api/events", json=e, headers=auth("afr_bogus")).status_code == 401
    assert client.post("/api/events", json=e, headers=auth(keys["read"])).status_code == 403
    assert client.get("/api/overview", headers=auth(keys["write"])).status_code == 403
    assert client.post("/api/events", json=e, headers=auth(keys["write"])).status_code == 200
    assert client.get("/api/overview", headers=auth(keys["read"])).status_code == 200
    assert client.get("/api/admin/audit", headers=auth(keys["read"])).status_code == 403
    # X-API-Key header also works
    assert client.get("/api/overview", headers={"X-API-Key": keys["read"]}).status_code == 200


def test_database_outage_maps_to_retryable_503(client, keys, monkeypatch):
    from sqlalchemy.exc import OperationalError

    import app.api.events as events_api

    def down(*_a, **_k):
        raise OperationalError("INSERT ...", {}, Exception("connection refused"))

    monkeypatch.setattr(events_api, "ingest", down)
    r = client.post("/api/events", json=ev("RUN_STARTED", span=R), headers=auth(keys["write"]))
    assert r.status_code == 503 and r.headers["retry-after"] == "2"
    assert r.json()["error"]["code"] == "database_unavailable"
    assert "connection refused" not in r.text  # driver details are not leaked


def test_api_keys_stored_hashed(db, keys):
    from sqlalchemy import text
    rows = db.execute(text("SELECT * FROM api_keys")).mappings().all()
    blob = json.dumps([dict(r) for r in rows], default=str)
    for k in keys.values():
        assert k not in blob


def test_duplicate_and_conflict(client, keys):
    e = ev("RUN_STARTED", span=R)
    assert post(client, keys["write"], [e]).json()["accepted"] == 1
    r = post(client, keys["write"], [e])
    assert r.status_code == 200 and r.json()["duplicates"] == 1
    changed = dict(e, metadata={"x": 1})
    r = post(client, keys["write"], [changed])
    assert r.status_code == 207 and r.json()["results"][0]["status"] == "conflict"
    # In-batch duplicate
    e2 = ev("HEARTBEAT", span=R, seq=1)
    body = post(client, keys["write"], [e2, e2]).json()
    assert [x["status"] for x in body["results"]] == ["accepted", "duplicate"]


def test_partial_success_and_all_rejected(client, keys):
    good, bad = ev("RUN_STARTED", span=R), ev("RUN_STARTED") | {"trace_id": "nope"}
    r = post(client, keys["write"], [good, bad])
    assert r.status_code == 207
    assert [x["status"] for x in r.json()["results"]] == ["accepted", "rejected"]
    r = post(client, keys["write"], [bad])
    assert r.status_code == 422 and r.json()["results"][0]["errors"]


def test_malformed_and_limits(client, keys):
    h = auth(keys["write"]) | {"Content-Type": "application/json"}
    assert client.post("/api/events/batch", content=b"{nope", headers=h).status_code == 400
    assert client.post("/api/events/batch", content=b"x", headers=auth(keys["write"])
                       | {"Content-Type": "text/plain"}).status_code == 415
    assert post(client, keys["write"], []).status_code == 400
    many = [ev("HEARTBEAT", span=R, seq=i) for i in range(501)]
    assert post(client, keys["write"], many).status_code == 413
    huge = b'{"events": [' + b'"' + b"x" * 1_100_000 + b'"]}'
    r = client.post("/api/events/batch", content=huge, headers=h)
    assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"


def test_metadata_size_limit(client, keys):
    e = ev("RUN_STARTED", span=R, metadata={"blob": "x" * 20_000})
    r = post(client, keys["write"], [e])
    assert r.status_code == 422 and "metadata" in json.dumps(r.json())


def test_server_side_redaction(client, keys, db):
    e = ev("TOOL_CALL_FAILED", span=span_id(), parent=R, tool_name="http",
           error_type="HTTPError", error_message="401 for key sk-abcdefghijklmnopqrstuvwx",
           metadata={"headers": {"Authorization": "Bearer abcdefghijklmnop"},
                     "api_key": "secret-value", "input_tokens": 5})
    assert post(client, keys["write"], [e]).json()["accepted"] == 1
    got = client.get(f"/api/events/{e['event_id']}", headers=auth(keys["read"])).json()
    blob = json.dumps(got)
    assert "sk-abcdefghijklmnopqrstuvwx" not in blob and "secret-value" not in blob
    assert "abcdefghijklmnop" not in blob
    assert got["metadata"]["input_tokens"] == 5


def _full_run(run_id="run-1"):
    t0 = datetime.now(timezone.utc) - timedelta(seconds=30)
    T, C, M = span_id(), span_id(), span_id()
    at = lambda s: t0 + timedelta(seconds=s)  # noqa: E731
    return [
        ev("RUN_STARTED", run_id=run_id, span=R, seq=0, ts=at(0), name="research"),
        ev("TASK_STARTED", run_id=run_id, span=T, parent=R, seq=1, ts=at(1), name="search"),
        ev("TOOL_CALL_STARTED", run_id=run_id, span=C, parent=T, seq=2, ts=at(2),
           tool_name="git_search"),
        ev("TOOL_CALL_COMPLETED", run_id=run_id, span=C, parent=T, seq=3, ts=at(3),
           tool_name="git_search", duration_ms=1000),
        ev("MODEL_CALL_STARTED", run_id=run_id, span=M, parent=T, seq=4, ts=at(4),
           model_name="demo-small", provider="demo"),
        ev("MODEL_CALL_COMPLETED", run_id=run_id, span=M, parent=T, seq=5, ts=at(5),
           model_name="demo-small", provider="demo", duration_ms=900,
           token_usage={"input_tokens": 1_000_000, "output_tokens": 500_000,
                        "source": "provider_reported"}),
        ev("TASK_COMPLETED", run_id=run_id, span=T, parent=R, seq=6, ts=at(6)),
        ev("RUN_COMPLETED", run_id=run_id, span=R, seq=7, ts=at(7)),
    ]


def test_out_of_order_ingestion_reconstructs_tree(client, keys):
    evs = _full_run()
    for e in reversed(evs):  # deliver in reverse, one at a time
        assert client.post("/api/events", json=e, headers=auth(keys["write"])).status_code == 200
    h = auth(keys["read"])
    run = client.get("/api/runs/run-1", headers=h).json()
    assert run["status"] == "completed" and run["tool_call_count"] == 1
    tree = client.get("/api/runs/run-1/tree", headers=h).json()
    (root,) = tree["roots"]
    assert root["children"][0]["children"][0]["tool_name"] == "git_search"
    assert not tree["anomalies"] and not tree["ordering"]["gaps"]
    tl = client.get("/api/runs/run-1/timeline", headers=h).json()
    assert [x["sequence_number"] for x in tl["items"]] == list(range(8))
    tl = client.get("/api/runs/run-1/timeline", params={"event_type": "TOOL_CALL_COMPLETED"},
                    headers=h).json()
    assert tl["total"] == 1 and tl["items"][0]["position"] == 3


def test_costs_and_pricing_recompute(client, keys):
    post(client, keys["write"], _full_run())
    h = auth(keys["read"])
    run = client.get("/api/runs/run-1", headers=h).json()
    assert run["estimated_cost"] == "0.000000" and run["unpriced_model_calls"] == 1
    price = {"provider": "demo", "model": "demo-small", "currency": "USD",
             "effective_from": "2020-01-01T00:00:00Z", "input_per_mtok": "1.00",
             "output_per_mtok": "4.00", "source": "test"}
    r = client.post("/api/admin/pricing", json={"prices": [price]}, headers=auth(keys["admin"]))
    assert r.status_code == 200
    run = client.get("/api/runs/run-1", headers=h).json()
    assert run["estimated_cost"] == "3.000000" and run["unpriced_model_calls"] == 0  # 1 + 0.5*4
    costs = client.get("/api/costs", headers=h).json()
    assert costs["is_estimate"] is True and costs["currencies"] == ["USD"]
    (m,) = costs["by_model"]
    assert m["estimated_cost"] == "3.000000" and m["usage_source"]["provider_reported"] == 1
    audit = client.get("/api/admin/audit", headers=auth(keys["admin"])).json()["items"]
    assert any(a["action"].startswith("pricing") for a in audit)


def test_approval_states(client, keys):
    mk = lambda t, aid, seq, **kw: ev(t, span=R, seq=seq, approval_id=aid, **kw)  # noqa: E731
    post(client, keys["write"], [
        ev("RUN_STARTED", span=R, seq=0),
        mk("APPROVAL_REQUESTED", "a1", 1, metadata={"action": "deploy"}),
        mk("APPROVAL_GRANTED", "a1", 2),
        mk("APPROVAL_REQUESTED", "a2", 3), mk("APPROVAL_DENIED", "a2", 4),
        mk("APPROVAL_REQUESTED", "a3", 5), mk("APPROVAL_DENIED", "a3", 6,
                                             metadata={"reason": "expired"}),
        mk("APPROVAL_REQUESTED", "a4", 7),
    ])
    items = client.get("/api/approvals", headers=auth(keys["read"])).json()["items"]
    states = {a["approval_id"]: a["state"] for a in items}
    assert states == {"a1": "APPROVED", "a2": "DENIED", "a3": "EXPIRED", "a4": "PENDING"}
    assert next(a for a in items if a["approval_id"] == "a1")["requested_action"] == "deploy"


def test_restart_marks_previous_run_interrupted(client, keys):
    post(client, keys["write"], [ev("RUN_STARTED", span=R, seq=0)])
    post(client, keys["write"], [ev("AGENT_STARTED", run_id="lifecycle-x", span=span_id(),
                                    producer="33333333-3333-3333-3333-333333333333")])
    run = client.get("/api/runs/run-1", headers=auth(keys["read"])).json()
    assert run["status"] == "interrupted" and run["interrupted_evidence_event_id"]


def test_missing_parent_and_never_completed_visible(client, keys):
    orphan = ev("TOOL_CALL_STARTED", span=span_id(), parent="f" * 16, seq=4, tool_name="x")
    post(client, keys["write"], [ev("RUN_STARTED", span=R, seq=0), orphan])
    tree = client.get("/api/runs/run-1/tree", headers=auth(keys["read"])).json()
    assert any(a["type"] == "missing_parent" for a in tree["anomalies"])
    assert tree["ordering"]["gaps"][0]["missing_count"] == 3


def test_analyze_produces_evidence_backed_detection_and_suppression(client, keys):
    evs = [ev("RUN_STARTED", span=R, seq=0)]
    for i in range(3):
        s = span_id()
        evs += [ev("TOOL_CALL_STARTED", span=s, parent=R, seq=1 + 2 * i, tool_name="search"),
                ev("TOOL_CALL_FAILED", span=s, parent=R, seq=2 + 2 * i, tool_name="search",
                   error_type="ConnectionError", error_message="refused")]
    post(client, keys["write"], evs)
    h = auth(keys["read"])
    assert client.post("/api/runs/run-1/analyze", headers=h).json()["new_detections"] >= 1
    assert client.post("/api/runs/run-1/analyze", headers=h).json()["new_detections"] == 0
    dets = client.get("/api/detections", headers=h).json()["items"]
    d = next(x for x in dets if x["rule_id"] == "repeated_tool_failure")
    assert len(d["evidence_event_ids"]) == 3 and d["suggestion"] and d["severity"]
    r = client.post("/api/admin/suppressions", headers=auth(keys["admin"]),
                    json={"rule_id": "repeated_tool_failure", "tool_name": "search",
                          "reason": "known flaky in test"})
    assert r.status_code == 201 and r.json()["suppressed_existing"] == 1
    dets = client.get("/api/detections", headers=h).json()["items"]
    assert all(x["rule_id"] != "repeated_tool_failure" for x in dets)


def test_search_filters_and_pagination(client, keys):
    post(client, keys["write"], _full_run("run-a") + _full_run("run-b"))
    h = auth(keys["read"])
    r = client.get("/api/events", params={"tool_name": "git_search"}, headers=h).json()
    assert len(r["items"]) == 4
    r = client.get("/api/events", params={"run_id": "run-a", "limit": 10}, headers=h).json()
    assert len(r["items"]) == 8 and r["next_cursor"] is None
    p1 = client.get("/api/events", params={"limit": 10}, headers=h).json()
    p2 = client.get("/api/events", params={"limit": 10, "cursor": p1["next_cursor"]},
                    headers=h).json()
    ids1 = {x["event_id"] for x in p1["items"]}
    assert len(p2["items"]) == 6 and not ids1 & {x["event_id"] for x in p2["items"]}
    runs = client.get("/api/runs", params={"status": "completed"}, headers=h).json()["items"]
    assert {x["run_id"] for x in runs} == {"run-a", "run-b"}


def test_read_endpoints_smoke(client, keys):
    post(client, keys["write"], _full_run())
    h = auth(keys["read"])
    for path in ("/api/overview", "/api/agents", "/api/agents/agent-1", "/api/sessions",
                 "/api/tool-calls", "/api/errors", "/api/rules", "/api/pricing",
                 "/api/checkpoints", "/api/settings", "/api/meta/event-types"):
        assert client.get(path, headers=h).status_code == 200, path
    assert client.get("/api/runs/nope", headers=h).status_code == 404


def test_rate_limiting(client, db, monkeypatch):
    from app import auth as auth_mod
    from app.auth import create_api_key
    k = create_api_key(db, "rl", ["read"])
    monkeypatch.setattr(auth_mod.get_settings(), "rate_limit_burst", 3)
    monkeypatch.setattr(auth_mod.get_settings(), "rate_limit_per_second", 0.001)
    auth_mod._buckets.clear() if hasattr(auth_mod, "_buckets") else None
    codes = [client.get("/api/settings", headers=auth(k)).status_code for _ in range(6)]
    assert 429 in codes

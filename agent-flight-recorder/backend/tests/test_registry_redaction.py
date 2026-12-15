"""Registry responses must not leak connector credentials.

The control gateway still reads the raw ``connector_config`` stored on the
agent row. Only the dicts returned to API callers are redacted.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from app.api.registry import agent_to_dict
from app.gateway import HttpWebhookConnector
from app.models import ChatMessage, RegisteredAgent
from app.redaction import REDACTED
from tests.conftest import auth

# Distinctive literals so a leaked credential cannot hide inside another field.
_SECRETS = {
    "password": "pw-PLAINTEXT-9f3a",
    "token": "tk-PLAINTEXT-9f3a",
    "access_token": "at-PLAINTEXT-9f3a",
    "refresh_token": "rt-PLAINTEXT-9f3a",
    "client_secret": "cs-PLAINTEXT-9f3a",
    "private_key": "pk-PLAINTEXT-9f3a",
    "auth_token": "auth-PLAINTEXT-9f3a",
    "api_key": "key-PLAINTEXT-9f3a",
    "secret": "sec-PLAINTEXT-9f3a",
    "PASSWORD": "PWCASE-PLAINTEXT-9f3a",
    "AccessToken": "camel-PLAINTEXT-9f3a",
    "Api_Key": "snake-PLAINTEXT-9f3a",
    "ClientSecret": "client-PLAINTEXT-9f3a",
    "header_value": "hdr-PLAINTEXT-9f3a",
    "header_line": "line-PLAINTEXT-9f3a",
    "nested_password": "nest-PLAINTEXT-9f3a",
    "list_password": "list-PLAINTEXT-9f3a",
    "url_password": "urlpw-PLAINTEXT-9f3a",
    "named_value": "named-PLAINTEXT-9f3a",
    "pascal_header": "pascal-PLAINTEXT-9f3a",
    "upper_header": "upper-PLAINTEXT-9f3a",
    "header_name_value": "hname-PLAINTEXT-9f3a",
    "pair_header": "pair-PLAINTEXT-9f3a",
    "dict_line": "dictline-PLAINTEXT-9f3a",
    "multiline": "multi-PLAINTEXT-9f3a",
    "folded": "fold secret 9f3a",
    "folded_tail": "tail secret 9f3a",
    "after_empty": "afterempty-PLAINTEXT-9f3a",
    "yaml_block": "yamlblock-PLAINTEXT-9f3a",
    "block_scalar": "blockscalar-PLAINTEXT-9f3a",
    "query_private": "qprivate-PLAINTEXT-9f3a",
    "basic": "basic-PLAINTEXT-9f3a",
    "nested_line": "nestline-PLAINTEXT-9f3a",
    "camel_header": "camelhdr-PLAINTEXT-9f3a",
    "token_string": "tokstr-PLAINTEXT-9f3a",
    "db_pass": "dbpass-PLAINTEXT-9f3a",
    "query_access": "qaccess-PLAINTEXT-9f3a",
    "query_refresh": "qrefresh-PLAINTEXT-9f3a",
    "query_client": "qclient-PLAINTEXT-9f3a",
}


def _config() -> dict:
    return {
        "webhook_url": f"https://bot:{_SECRETS['url_password']}@hooks.example/in",
        "chat_url": "https://chat.example/messages",
        "timeout_s": 10,
        "region": "iad",
        "enabled": True,
        "retries": [1, 2, 3],
        "labels": {"env": "prod", "team": "hq"},
        "input_tokens": 128,
        "client_id": "public-client",
        "password": _SECRETS["password"],
        "token": _SECRETS["token"],
        "access_token": _SECRETS["access_token"],
        "refresh_token": _SECRETS["refresh_token"],
        "client_secret": _SECRETS["client_secret"],
        "private_key": _SECRETS["private_key"],
        "auth_token": _SECRETS["auth_token"],
        "api_key": _SECRETS["api_key"],
        "secret": _SECRETS["secret"],
        "PASSWORD": _SECRETS["PASSWORD"],
        "AccessToken": _SECRETS["AccessToken"],
        "Api_Key": _SECRETS["Api_Key"],
        "ClientSecret": _SECRETS["ClientSecret"],
        "oauth": {
            "client_id": "nested-public-client",
            "token_url": "https://login.example/token",
            "client_secret": _SECRETS["nested_password"],
            "refresh_token": _SECRETS["refresh_token"],
        },
        "endpoints": [
            {"url": "https://a.example/hook", "region": "us", "password": _SECRETS["list_password"]},
            {"url": "https://b.example/hook", "accessToken": _SECRETS["AccessToken"], "retries": 2},
            {"name": "primary", "host": "db.example"},
        ],
        "headers": {
            "Authorization": f"Bearer {_SECRETS['header_value']}",
            "X-Api-Key": _SECRETS["api_key"],
            "Accept": "application/json",
        },
        "extra_headers": [
            {"name": "Authorization", "value": _SECRETS["named_value"]},
            {"name": "Accept", "value": "text/plain"},
            "Authorization: " + _SECRETS["header_line"],
            "Accept: application/json",
        ],
        "wrapped": {
            "accounts": [
                {
                    "name": "backup",
                    "key": "client_secret",
                    "value": _SECRETS["client_secret"],
                    "host": "backup.example",
                }
            ]
        },
        "settings": [
            {"key": "region", "value": "iad"},
            {"key": "password", "value": _SECRETS["password"]},
        ],
        "cased_headers": [
            {"Name": "Authorization", "Value": _SECRETS["pascal_header"], "region": "eu"},
            {"NAME": "X-Api-Key", "VALUE": _SECRETS["upper_header"]},
            {"Header-Name": "Bearer", "Header-Value": _SECRETS["header_name_value"]},
            {"headerName": "Authorization", "headerVal": "hdrval-PLAINTEXT-9f3a", "region": "us"},
        ],
        "pairs": [
            ["Authorization", _SECRETS["pair_header"]],
            ["Accept", "application/json"],
            ["input_tokens", 128],
            ["region", "iad"],
        ],
        "notes": {
            "line": "Authorization: " + _SECRETS["dict_line"],
            "ok": "Accept: application/json",
        },
        "raw_headers": "Authorization: Basic " + _SECRETS["basic"],
        "nested_lines": [["Authorization: " + _SECRETS["nested_line"]]],
        "header_block": (
            "Accept: application/json\n"
            "Authorization: " + _SECRETS["multiline"] + "\n"
            "X-Request-Id: keep-me"
        ),
        "folded_header": (
            "Authorization: bearer\n"
            " " + _SECRETS["folded"] + "\n"
            "Accept: application/json"
        ),
        "folded_preredacted": (
            "Authorization: eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.abcdefghijk\n"
            " " + _SECRETS["folded_tail"] + "\n"
            "Accept: application/json"
        ),
        "empty_then_header": (
            "access_token:\n"
            "Authorization: " + _SECRETS["after_empty"] + "\n"
            "pass:\n"
            "X-Api-Key: " + _SECRETS["after_empty"] + "\n"
            "Accept: application/json"
        ),
        "setup_note": "password:\n  " + _SECRETS["yaml_block"] + "\nregion: iad",
        "block_note": "password: |\n  " + _SECRETS["block_scalar"] + "\nregion: iad",
        "signing_url": (
            "https://hooks.example/sign?private_key=" + _SECRETS["query_private"]
            + "&client_id=public-client"
        ),
        "camel_pair": {
            "headerName": "Authorization",
            "headerValue": _SECRETS["camel_header"],
            "region": "us",
        },
        "usage": {"name": "input_tokens", "value": 128},
        "usage_text": {"name": "input_tokens", "value": _SECRETS["token_string"]},
        "mysql": {"host": "db.example", "user": "app", "pass": _SECRETS["db_pass"]},
        "callback_url": (
            "https://hooks.example/cb?client_id=public-client"
            f"&access_token={_SECRETS['query_access']}"
            f"&refresh_token={_SECRETS['query_refresh']}"
            f"&auth_token={_SECRETS['auth_token']}"
            f"&client_secret={_SECRETS['query_client']}"
            "&region=iad"
        ),
    }


def _agent(config: dict | None = None) -> RegisteredAgent:
    return RegisteredAgent(
        agent_id="hermes-1",
        display_name="Hermes",
        runtime="hermes",
        role="solo",
        description="mentions password but is not a credential field",
        connector_config=_config() if config is None else config,
        avatar_hue=200,
    )


def _public(agent: RegisteredAgent) -> dict:
    return agent_to_dict(agent, activity="idle")["connector_config"]


def test_nested_and_cased_secrets_are_removed_and_neighbors_stay():
    agent = _agent()
    original = agent.connector_config
    public = _public(agent)
    blob = json.dumps(public)

    assert agent.connector_config is original
    for secret in _SECRETS.values():
        assert secret not in blob

    assert public["chat_url"] == "https://chat.example/messages"
    assert public["timeout_s"] == 10
    assert public["region"] == "iad"
    assert public["enabled"] is True
    assert public["retries"] == [1, 2, 3]
    assert public["labels"] == {"env": "prod", "team": "hq"}
    assert public["input_tokens"] == 128
    assert public["client_id"] == "public-client"
    assert public["webhook_url"] == f"https://{REDACTED}@hooks.example/in"
    assert public["oauth"]["client_id"] == "nested-public-client"
    assert public["oauth"]["client_secret"] == REDACTED
    assert public["endpoints"][0]["url"] == "https://a.example/hook"
    assert public["endpoints"][0]["region"] == "us"
    assert public["endpoints"][0]["password"] == REDACTED
    assert public["endpoints"][1]["url"] == "https://b.example/hook"
    assert public["endpoints"][1]["accessToken"] == REDACTED
    assert public["endpoints"][1]["retries"] == 2
    assert public["endpoints"][2] == {"name": "primary", "host": "db.example"}
    assert public["headers"]["Authorization"] == REDACTED
    assert public["headers"]["X-Api-Key"] == REDACTED
    assert public["headers"]["Accept"] == "application/json"
    assert public["extra_headers"][0]["name"] == "Authorization"
    assert public["extra_headers"][0]["value"] == REDACTED
    assert public["extra_headers"][1] == {"name": "Accept", "value": "text/plain"}
    assert public["extra_headers"][2] == f"Authorization={REDACTED}"
    assert public["extra_headers"][3] == "Accept: application/json"
    assert public["wrapped"]["accounts"][0]["host"] == "backup.example"
    assert public["wrapped"]["accounts"][0]["value"] == REDACTED
    assert public["settings"][0] == {"key": "region", "value": "iad"}
    assert public["settings"][1]["key"] == "password"
    assert public["settings"][1]["value"] == REDACTED
    assert public["cased_headers"][0]["Name"] == "Authorization"
    assert public["cased_headers"][0]["Value"] == REDACTED
    assert public["cased_headers"][0]["region"] == "eu"
    assert public["cased_headers"][1]["NAME"] == "X-Api-Key"
    assert public["cased_headers"][1]["VALUE"] == REDACTED
    assert public["cased_headers"][2]["Header-Name"] == "Bearer"
    assert public["cased_headers"][2]["Header-Value"] == REDACTED
    assert public["cased_headers"][3]["headerName"] == "Authorization"
    assert public["cased_headers"][3]["headerVal"] == REDACTED
    assert public["cased_headers"][3]["region"] == "us"
    assert public["pairs"][0] == ["Authorization", REDACTED]
    assert public["pairs"][1] == ["Accept", "application/json"]
    assert public["pairs"][2] == ["input_tokens", 128]
    assert public["pairs"][3] == ["region", "iad"]
    assert public["notes"]["line"] == f"Authorization={REDACTED}"
    assert public["notes"]["ok"] == "Accept: application/json"
    assert public["raw_headers"] == f"Authorization={REDACTED}"
    assert public["nested_lines"] == [[f"Authorization={REDACTED}"]]
    assert public["header_block"] == (
        "Accept: application/json\n"
        f"Authorization={REDACTED}\n"
        "X-Request-Id: keep-me"
    )
    assert public["folded_header"] == f"Authorization={REDACTED}\nAccept: application/json"
    assert public["folded_preredacted"] == f"Authorization={REDACTED}\nAccept: application/json"
    assert "eyJhbGciOiJIUzI1NiJ9" not in public["folded_preredacted"]
    assert public["empty_then_header"] == (
        f"access_token:{REDACTED}\n"
        f"Authorization={REDACTED}\n"
        f"pass:{REDACTED}\n"
        f"X-Api-Key={REDACTED}\n"
        "Accept: application/json"
    )
    assert public["setup_note"] == f"password={REDACTED}\nregion: iad"
    assert public["block_note"] == f"password={REDACTED}region: iad"
    assert f"private_key={REDACTED}" in public["signing_url"]
    assert "client_id=public-client" in public["signing_url"]
    assert public["camel_pair"]["headerName"] == "Authorization"
    assert public["camel_pair"]["headerValue"] == REDACTED
    assert public["camel_pair"]["region"] == "us"
    assert public["usage"] == {"name": "input_tokens", "value": 128}
    assert public["usage_text"]["name"] == "input_tokens"
    assert public["usage_text"]["value"] == REDACTED
    assert public["mysql"] == {"host": "db.example", "user": "app", "pass": REDACTED}
    callback = public["callback_url"]
    assert "client_id=public-client" in callback and "region=iad" in callback
    for key in ("access_token", "refresh_token", "auth_token", "client_secret"):
        assert f"{key}={REDACTED}" in callback
    for key in ("password", "token", "access_token", "refresh_token", "client_secret",
                "private_key", "auth_token", "api_key", "secret", "PASSWORD",
                "AccessToken", "Api_Key", "ClientSecret"):
        assert public[key] == REDACTED
    view = agent_to_dict(agent)
    assert view["description"] == "mentions password but is not a credential field"
    assert view["display_name"] == "Hermes"


def test_empty_connector_config_stays_empty():
    assert _public(_agent({})) == {}
    agent = _agent({})
    agent.connector_config = None
    assert agent_to_dict(agent)["connector_config"] == {}


def test_read_endpoints_hide_secrets_and_the_stored_row_keeps_them(client, keys, db):
    secret = "reader-must-not-see-9f3a"
    webhook = "https://hooks.example/in"
    created = client.post("/api/registry/agents", headers=auth(keys["admin"]), json={
        "agent_id": "hermes-1",
        "display_name": "Hermes",
        "runtime": "hermes",
        "role": "solo",
        "description": "VPS research agent",
        "connector_config": {
            "webhook_url": webhook,
            "timeout_s": 12,
            "auth_token": secret,
            "oauth": {"client_id": "public-client", "password": "nested-" + secret},
            "endpoints": [{"url": "https://a.example", "Api_Key": "cased-" + secret}],
            "headers": [{"name": "Authorization", "value": "header-" + secret}],
            "cased_headers": [{"Name": "Authorization", "Value": "cased-" + secret}],
            "pairs": [["Authorization", "pair-" + secret], ["Accept", "application/json"]],
            "notes": {"line": "Authorization: line-" + secret},
        },
    })
    assert created.status_code == 201, created.text
    assert secret not in created.text
    assert created.json()["connector_config"]["webhook_url"] == webhook
    assert created.json()["connector_config"]["timeout_s"] == 12
    assert created.json()["connector_config"]["oauth"]["client_id"] == "public-client"

    patched = client.patch("/api/registry/agents/hermes-1", headers=auth(keys["admin"]), json={
        "connector_config": {
            "webhook_url": webhook,
            "timeout_s": 12,
            "refresh_token": "refresh-" + secret,
            "headers": {"Accept": "application/json", "Authorization": "bearer-" + secret},
        },
    })
    assert patched.status_code == 200, patched.text
    assert secret not in patched.text
    assert patched.json()["connector_config"]["headers"]["Accept"] == "application/json"
    assert patched.json()["connector_config"]["headers"]["Authorization"] == REDACTED

    for path in ("/api/registry/agents", "/api/registry/agents/hermes-1", "/api/registry/floor"):
        response = client.get(path, headers=auth(keys["read"]))
        assert response.status_code == 200, response.text
        assert secret not in response.text

    visible = client.get("/api/registry/agents/hermes-1", headers=auth(keys["read"])).json()
    assert visible["connector_config"]["webhook_url"] == webhook
    assert visible["connector_config"]["timeout_s"] == 12
    assert visible["connector_config"]["refresh_token"] == REDACTED
    assert visible["connector_config"]["headers"]["Accept"] == "application/json"
    assert visible["connector_config"]["headers"]["Authorization"] == REDACTED
    assert visible["description"] == "VPS research agent"

    db.expire_all()
    stored = db.get(RegisteredAgent, "hermes-1")
    assert stored is not None
    assert stored.connector_config["refresh_token"] == "refresh-" + secret
    assert stored.connector_config["headers"]["Authorization"] == "bearer-" + secret
    assert stored.connector_config["webhook_url"] == webhook
    assert secret not in json.dumps(agent_to_dict(stored)["connector_config"])


def test_webhook_delivery_uses_stored_token_after_serialization(monkeypatch):
    token = "deliver-PLAINTEXT-9f3a"
    webhook = "https://hooks.example/in"
    agent = _agent({"webhook_url": webhook, "auth_token": token, "timeout_s": 5})
    assert agent_to_dict(agent)["connector_config"]["auth_token"] == REDACTED
    assert agent_to_dict(agent)["connector_config"]["timeout_s"] == 5
    assert agent.connector_config["auth_token"] == token

    captured: dict[str, str] = {}

    class _Response:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _urlopen(req, timeout=0):
        captured["authorization"] = req.get_header("Authorization")
        captured["url"] = req.full_url
        return _Response()

    monkeypatch.setattr("app.gateway.urllib.request.urlopen", _urlopen)
    message = ChatMessage(
        id=uuid.uuid4(),
        thread_id=uuid.uuid4(),
        agent_id="hermes-1",
        direction="outbound",
        role="user",
        content="ping",
        message_type="chat",
        delivery_status="pending",
        metadata_={},
        created_at=datetime.now(timezone.utc),
    )
    result = HttpWebhookConnector().deliver(agent, message)
    assert result.status == "delivered"
    assert captured["url"] == webhook
    assert captured["authorization"] == f"Bearer {token}"

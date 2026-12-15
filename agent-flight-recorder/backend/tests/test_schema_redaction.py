from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.event_types import EVENT_TYPE_SPECS, EventType, Kind, Phase, spec_for, types_where
from app.redaction import REDACTED, redact_text, redact_value
from app.schemas.events import EventIn
from tests.conftest import ev


def test_valid_event_parses():
    e = EventIn.model_validate(ev("RUN_STARTED"))
    assert e.event_type == "RUN_STARTED"


@pytest.mark.parametrize("patch,needle", [
    ({"schema_version": "2.0"}, "unsupported_schema_version"),
    ({"schema_version": "v1"}, "schema_version"),
    ({"trace_id": "XYZ"}, "trace_id"),
    ({"trace_id": "0" * 32}, "trace_id"),
    ({"span_id": "abc"}, "span ids"),
    ({"timestamp": "2026-01-01T00:00:00"}, "timezone"),
    ({"status": "succeeded"}, "inconsistent"),
    ({"event_type": "lower_case"}, "event_type"),
    ({"agent_id": "bad\nid"}, "control"),
    ({"unexpected": 1}, "Extra inputs"),
    ({"sequence_number": -1}, "greater than or equal"),
])
def test_invalid_events_rejected(patch, needle):
    with pytest.raises(ValidationError) as exc:
        EventIn.model_validate(ev("RUN_STARTED") | patch)
    assert needle in str(exc.value)


def test_minor_version_accepted():
    assert EventIn.model_validate(ev("RUN_STARTED", schema_version="1.7"))


def test_semantic_requirements():
    with pytest.raises(ValidationError, match="tool_name"):
        EventIn.model_validate(ev("TOOL_CALL_STARTED", parent="b" * 16))
    with pytest.raises(ValidationError, match="model_name"):
        EventIn.model_validate(ev("MODEL_CALL_COMPLETED", parent="b" * 16))
    with pytest.raises(ValidationError, match="approval_id"):
        EventIn.model_validate(ev("APPROVAL_REQUESTED"))
    with pytest.raises(ValidationError, match="checkpoint_id"):
        EventIn.model_validate(ev("CHECKPOINT_CREATED"))
    with pytest.raises(ValidationError, match="root span"):
        EventIn.model_validate(ev("RUN_STARTED", parent="b" * 16))
    with pytest.raises(ValidationError, match="differ"):
        EventIn.model_validate(ev("TASK_STARTED", span="b" * 16, parent="b" * 16))


def test_unknown_future_event_type_accepted_as_unknown():
    e = EventIn.model_validate(ev("PLAN_REVISED") | {"status": "info"})
    assert spec_for(e.event_type).kind is Kind.UNKNOWN


def test_metadata_depth_limit():
    deep: dict = {}
    cur = deep
    for _ in range(10):
        cur["x"] = {}
        cur = cur["x"]
    with pytest.raises(ValidationError, match="nesting"):
        EventIn.model_validate(ev("RUN_STARTED", metadata=deep))


def test_registry_complete_and_queryable():
    assert set(EVENT_TYPE_SPECS) == set(EventType)
    assert set(types_where(kind=Kind.TOOL_CALL, phase=Phase.END)) == {
        "TOOL_CALL_COMPLETED", "TOOL_CALL_FAILED"}


def test_redaction_keys_fail_closed():
    out = redact_value({"token": "x", "refresh_token": "y", "accessToken": "z", "apiKey": "k",
                        "Authorization": "Bearer abcdefghijkl", "nested": {"password": 1},
                        "tokens": ["a"], "max_tokens": "str-under-count-key",
                        "input_tokens": 120, "totalTokenCount": 9, "tool": "git"})
    for k in ("token", "refresh_token", "accessToken", "apiKey", "Authorization", "tokens",
              "max_tokens"):
        assert out[k] == REDACTED, k
    assert out["nested"]["password"] == REDACTED
    assert out["input_tokens"] == 120 and out["totalTokenCount"] == 9 and out["tool"] == "git"


@pytest.mark.parametrize("secret", [
    "sk-abcdefghijklmnopqrstuvwx", "sk-ant-api03-abcdefghijklmnopqrstu",
    "AKIAABCDEFGHIJKLMNOP", "ghp_abcdefghijklmnopqrstuvwxyz0123",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.abcdefghijk",
    "afr_abcdefghijklmnopqrstuvwxyz0123",
])
def test_redaction_patterns(secret):
    out = redact_text(f"error calling api with {secret} please retry")
    assert secret not in out and REDACTED in out


def test_redaction_assignment_and_url_credentials():
    out = redact_text("connect postgres://admin:hunter2@db/x failed; password=hunter2")
    assert "hunter2" not in out


def test_redaction_pass_alias_and_compound_query_secrets():
    out = redact_text(
        "https://hooks.example/in?client_id=public&access_token=at-secret"
        "&refresh_token=rt-secret&auth_token=auth-secret&client_secret=cs-secret&region=iad"
    )
    for secret in ("at-secret", "rt-secret", "auth-secret", "cs-secret"):
        assert secret not in out
    assert "client_id=public" in out and "region=iad" in out
    assert "access_token=" + REDACTED in out
    nested = redact_value({"mysql": {"host": "db.example", "user": "app", "pass": "db-secret"},
                           "compass": "north", "passage": "open"})
    assert nested["mysql"] == {"host": "db.example", "user": "app", "pass": REDACTED}
    assert nested["compass"] == "north" and nested["passage"] == "open"
    # An empty assignment must not swallow the next header name.
    block = "access_token:\nAuthorization: leftover-secret\nAccept: application/json"
    text = redact_text(block)
    assert "leftover-secret" not in text and "Accept: application/json" in text
    # A YAML value on the following line is still a secret.
    yaml = redact_text("password:\n  yaml-secret-9f3a\nclient_secret:\nmy other secret")
    assert "yaml-secret-9f3a" not in yaml and "my other secret" not in yaml
    assert "password=" + REDACTED in yaml and "client_secret=" + REDACTED in yaml
    block = redact_text("password: |\n  block-secret-line\n  second-secret\nregion: iad")
    assert "block-secret-line" not in block and "second-secret" not in block
    assert "region: iad" in block
    folded = redact_text("client_secret: >\n  folded-secret")
    assert "folded-secret" not in folded
    url = redact_text(
        "https://hooks.example/in?private_key=pk-secret&session_key=session-key-secret"
        "&cookie=ck-secret&jwt=jj-secret&passphrase=pp-secret&credential=cr-secret"
        "&authorization=az-secret&access_key=ak-secret&auth=au-secret&bearer=br-secret"
        "&signature=sg-secret&client_id=public&region=iad&input_tokens=120"
    )
    for secret in ("pk-secret", "session-key-secret", "ck-secret", "jj-secret", "pp-secret",
                   "cr-secret", "az-secret", "ak-secret", "au-secret", "br-secret", "sg-secret"):
        assert secret not in url, secret
    assert "client_id=public" in url and "region=iad" in url and "input_tokens=120" in url
    pem_body = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7"
    pem = (
        "private_key: -----BEGIN PRIVATE KEY-----\n"
        f"{pem_body}\n"
        "-----END PRIVATE KEY-----\n"
        "region: iad"
    )
    redacted_pem = redact_text(pem)
    assert pem_body not in redacted_pem and "BEGIN PRIVATE KEY" not in redacted_pem
    assert "region: iad" in redacted_pem
    folded = redact_text("Authorization: bearer\n part:of-the-secret\nAccept: application/json")
    assert "of-the-secret" not in folded and "Accept: application/json" in folded
    plain_block = redact_text("password: |\nplain-block-secret\nregion: iad")
    assert "plain-block-secret" not in plain_block and "region: iad" in plain_block
    blank_block = redact_text("password: |\n  line-one\n\n  line-two\nregion: iad")
    assert "line-one" not in blank_block and "line-two" not in blank_block
    assert "region: iad" in blank_block
    redact_text("input_tokens=" + "²")
    redact_text("input_tokens=" + ("9" * 5000))
    assert redact_text("input_tokens=120") == "input_tokens=120"
    counted = redact_text("input_tokens=120 region=iad password=hunter2")
    assert counted.startswith("input_tokens=120")
    assert "region=iad" in counted and "hunter2" not in counted
    assert "loose-secret" not in redact_text("input_tokens=120 loose-secret")
    assert "input_tokens=120" in redact_text("input_tokens=120 loose-secret")
    glued = redact_text("input_tokens=120password=glued-secret")
    assert "glued-secret" not in glued and "input_tokens=120" in glued
    empty_user = redact_text("redis://:empty-user-secret@cache.internal:6379/0")
    assert "empty-user-secret" not in empty_user and "cache.internal" in empty_user
    assert redact_text("https://hooks.example:443/hook") == "https://hooks.example:443/hook"
    blob = redact_text('{"password": "json-secret", "refresh_token": "rt-secret", "region": "iad"}')
    assert "json-secret" not in blob and "rt-secret" not in blob and '"region": "iad"' in blob
    nested = redact_text('{"note": "{\\"password\\": \\"nested-secret\\"}", "region": "iad"}')
    assert "nested-secret" not in nested and '"region": "iad"' in nested
    inner_quotes = redact_text('{"note": "{\'password\': \'sq-secret\'}"}')
    assert "sq-secret" not in inner_quotes
    escaped = redact_text('{"note": "line\\n{\\"password\\": \\"secret\\"}\\tmore\\u00e9"}')
    assert "secret" not in escaped
    assert "\\n" in escaped and "\\\\n" not in escaped
    assert "\\t" in escaped and "\\\\t" not in escaped
    assert "é" in escaped and "\\\\u00e9" not in escaped
    chain = "&".join(f"field{i}=value{i}" for i in range(40))
    queried = redact_text(f"https://hooks.example/in?{chain}&private_key=hidden-secret&region=iad")
    assert "hidden-secret" not in queried and "value0" in queried and "region=iad" in queried
    dotted = redact_text(
        "https://hooks.example/in?api.key=dot-api&private.key=dot-pk"
        "&access.key=dot-ak&session.key=dot-sk&client.id=public&client.secret=dot-cs"
    )
    for secret in ("dot-api", "dot-pk", "dot-ak", "dot-sk", "dot-cs"):
        assert secret not in dotted, secret
    assert "client.id=public" in dotted
    split = redact_text("password=first;api_key=semi-secret,refresh_token=comma-secret")
    assert "semi-secret" not in split and "comma-secret" not in split and "first" not in split
    spaced = redact_text("password=my secret phrase&region=iad")
    assert "my secret phrase" not in spaced and "region=iad" in spaced
    basic = redact_text("Authorization=Basic dXNlcjpwYXNz")
    assert "dXNlcjpwYXNz" not in basic and "Basic" not in basic
    embedded = redact_text("token=abc=def=ghi")
    assert "abc=def=ghi" not in embedded

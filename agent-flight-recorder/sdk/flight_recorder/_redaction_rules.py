"""Client-side redaction. KEEP IN SYNC with backend/app/redaction.py (parity is tested).

Best-effort only: patterns cannot recognise every secret.
"""
from __future__ import annotations

import re
from typing import Any

REDACTED = "[REDACTED]"

_SENSITIVE_SEGMENTS = {
    "password", "passwd", "pwd", "pass", "secret", "secrets", "token", "tokens", "authorization",
    "auth", "cookie", "cookies", "credential", "credentials", "apikey", "privatekey",
    "passphrase", "signature", "jwt", "bearer",
}
_SENSITIVE_SUBSTRINGS = ("api_key", "private_key", "access_key", "session_key", "client_secret")
_SENSITIVE_SUFFIXES = ("token", "tokens", "secret", "password", "apikey", "credential")

# Fail closed: "token" stays sensitive. The only exception is a *numeric* value under a
# key that is clearly a token count (e.g. ``input_tokens``, ``totalTokenCount``).
_TOKEN_COUNT_SEGMENTS = {
    "input", "output", "prompt", "completion", "cached", "cache", "total", "max", "count",
    "usage", "reasoning", "read", "write", "creation", "num", "n",
}
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _segments(key: str) -> list[str]:
    snake = _CAMEL.sub("_", key).lower().replace("-", "_")
    return [s for s in re.split(r"[_.\s]+", snake) if s]


def is_sensitive_key(key: str) -> bool:
    """True for keys like ``api_key``, ``accessToken``, ``Authorization``, ``input_tokens``."""
    segs = _segments(key)
    joined = "_".join(segs)
    flat = "".join(segs)
    if any(s in joined for s in _SENSITIVE_SUBSTRINGS):
        return True
    if any(seg in _SENSITIVE_SEGMENTS for seg in segs):
        return True
    return flat.endswith(_SENSITIVE_SUFFIXES)


def is_token_count(key: str, value: Any) -> bool:
    """Numeric token-usage counters are not secrets; strings/objects under such keys are."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    segs = set(_segments(key))
    return bool(segs & {"token", "tokens"}) and bool(segs & _TOKEN_COUNT_SEGMENTS)

_VALUE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S),
     REDACTED),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-._~+/]{8,}=*"), "Bearer " + REDACTED),
    (re.compile(r"\bsk-(ant-)?[A-Za-z0-9_\-]{16,}"), REDACTED),
    (re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), REDACTED),
    (re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), REDACTED),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), REDACTED),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"), REDACTED),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"), REDACTED),
    (re.compile(r"\bafr_[A-Za-z0-9_-]{20,}\b"), REDACTED),
    # Prefixes such as access_, refresh_, and client_ are part of the name. A bare
    # ``\btoken`` misses them because ``_`` is a word character. Longer aliases come
    # first so ``password`` is not consumed as ``pass``. A value may sit on the next
    # line (YAML), but not when that line is another ``Name:`` header — ``\s`` would
    # swallow the header name and leave its secret behind.
    (re.compile(r"(?i)\b((?:[A-Za-z0-9]+[_-])*(?:password|passwd|pwd|pass|secret|token|api[_-]?key))"
                r"[^\S\r\n]*[=:]"
                r"(?:[^\S\r\n]*[^\s,;&\"']+"
                r"|\r?\n[^\S\r\n]*(?![A-Za-z0-9_.-]+[^\S\r\n]*:)[^\r\n]+)"),
     r"\1=" + REDACTED),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s:/@]+:[^\s@/]+@"), r"\1" + REDACTED + "@"),
]


def redact_text(text: str) -> str:
    for pattern, repl in _VALUE_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def redact_value(value: Any, depth: int = 0) -> Any:
    if depth > 10:
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if isinstance(k, str) and is_sensitive_key(k) and not is_token_count(k, v):
                out[k] = REDACTED
            else:
                out[k] = redact_value(v, depth + 1)
        return out
    if isinstance(value, list):
        return [redact_value(v, depth + 1) for v in value]
    return value

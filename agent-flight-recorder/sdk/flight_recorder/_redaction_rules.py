"""Client-side redaction. KEEP IN SYNC with backend/app/redaction.py (parity is tested).

Best-effort only: patterns cannot recognise every secret.
"""
from __future__ import annotations

import json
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
    # Username may be empty (``redis://:secret@host``). ``host:port`` has no ``@``.
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s:/@]*:[^\s@/]+@"), r"\1" + REDACTED + "@"),
]

_JSON_FIELD = re.compile(
    r"(?P<q>['\"])(?P<name>[A-Za-z0-9]+(?:[_.-][A-Za-z0-9]+)*)(?P=q)\s*:\s*"
    r"(?P=q)(?P<value>(?:\\.|(?!(?P=q)).)*)(?P=q)"
)

# Names use the same sensitivity rules as dict keys (private_key, cookie, jwt, …).
# A value may be same-line, a YAML ``|``/``>`` block (including blank lines and an
# unindented body), or the next plain line. Indented continuations stay with the
# value even when they contain a colon. An ``=`` value keeps spaces and embedded
# ``=`` signs, and stops at ``&`` or at ``;`` / ``,`` only when the next name is
# another assignment. Dots are part of the name so ``api.key`` matches a dict key.
_ASSIGNMENT_BODY = (
    r"([A-Za-z0-9]+(?:[_.-][A-Za-z0-9]+)*)"
    r"(?:"
    # query-style: spaces and '=' stay in the secret; '&' or a later assignment ends it
    r"[^\S\r\n]*=[^\S\r\n]*(?:[^&\r\n;,]|[;,](?![A-Za-z0-9_.-]+[^\S\r\n]*[=:]))+"
    r"|"
    # YAML block scalar, including blank lines and one unindented non-header line
    r"[^\S\r\n]*:[^\S\r\n]*[|>][0-9+-]*[^\S\r\n]*\r?\n"
    r"(?:[^\S\r\n]*\r?\n|[^\S\r\n]+\S[^\r\n]*|(?![A-Za-z0-9_.-]+[^\S\r\n]*:)[^\r\n]+)*"
    r"|"
    # rest of a header line, plus indented continuations even if they contain ':'
    r"[^\S\r\n]*:[^\S\r\n]*[^\r\n]+"
    r"(?:\r?\n[^\S\r\n]+\S[^\r\n]*)*"
    r"|"
    # value on the next line, when that line is not a new header
    r"[^\S\r\n]*:\r?\n[^\S\r\n]*(?![A-Za-z0-9_.-]+[^\S\r\n]*:)[^\r\n]+"
    r"(?:\r?\n[^\S\r\n]+\S[^\r\n]*)*"
    r")"
)
_ASSIGNMENT = re.compile(r"(?i)\b" + _ASSIGNMENT_BODY)
# Used when a token count is glued to the next name (``120password=``), so there
# is no word boundary for the normal search.
_ASSIGNMENT_GLUED = re.compile(r"(?i)" + _ASSIGNMENT_BODY)
_NEXT_ASSIGNMENT = re.compile(
    r"[A-Za-z0-9]+(?:[_.-][A-Za-z0-9]+)*[^\S\r\n]*[=:]"
)


def _is_ascii_token_count(name: str, first_line: str) -> bool:
    """True for a short ASCII integer under a token-count key. Never raises."""
    if not first_line.isascii() or not first_line.isdigit() or len(first_line) > 18:
        return False
    try:
        number = int(first_line)
    except ValueError:
        return False
    return is_token_count(name, number)


def _token_count_prefix(name: str, value: str) -> str | None:
    """Leading counter in ``input_tokens=120 more text``, or None."""
    matched = re.match(r"(\d{1,18})(?!\d)", value)
    if matched is None or not _is_ascii_token_count(name, matched.group(1)):
        return None
    return matched.group(1)


def _redact_assignments(text: str) -> str:
    """Mask ``name=value`` and ``name: value`` when ``name`` is a secret key."""
    out: list[str] = []
    pos = 0
    glued = False
    while True:
        match = _ASSIGNMENT_GLUED.match(text, pos) if glued else _ASSIGNMENT.search(text, pos)
        glued = False
        if match is None:
            out.append(text[pos:])
            break
        name = match.group(1)
        rest = match.group(0)[len(name):].lstrip(" \t")
        if rest[:1] in "=:":
            rest = rest[1:].lstrip(" \t")
        if not is_sensitive_key(name):
            # Jump to a later assignment inside this match so a URL scheme cannot
            # hide ``password=...``. Positions only move forward.
            inner = _ASSIGNMENT.search(text, match.start(1) + len(name))
            cut = inner.start() if inner is not None and inner.start() < match.end() else match.end()
            if cut <= pos:
                cut = match.end()
            out.append(text[pos:cut])
            pos = cut
            continue
        prefix = _token_count_prefix(name, rest)
        if prefix is not None:
            # Keep only the counter. A free-text tail is dropped. A following
            # assignment is scanned, including one glued to the digits.
            cut = match.start() + (len(match.group(0)) - len(rest)) + len(prefix)
            if cut <= pos:
                cut = match.end()
            out.append(text[pos:cut])
            tail = rest[len(prefix):]
            stripped = tail.lstrip(" \t")
            if _NEXT_ASSIGNMENT.match(stripped):
                skipped = len(tail) - len(stripped)
                out.append(text[cut:cut + skipped])
                pos = cut + skipped
                glued = skipped == 0
            else:
                pos = match.end()
            continue
        out.append(text[pos:match.start()])
        out.append(f"{name}={REDACTED}")
        pos = match.end()
    return "".join(out)


def _json_unescape(value: str, quote: str) -> str | None:
    """Decode JSON string contents. None when the text is not valid JSON."""
    try:
        if quote == "'":
            value = (value.replace("\\\\", "\u0001")
                     .replace("\\'", "\u0002")
                     .replace('"', '\\"')
                     .replace("\u0001", "\\\\")
                     .replace("\u0002", "'"))
        return json.loads('"' + value + '"')
    except (json.JSONDecodeError, ValueError):
        return None


def _json_escape(value: str, quote: str) -> str:
    """Encode text as JSON string contents, preserving ``\\n``, ``\\u`` and similar."""
    encoded = json.dumps(value, ensure_ascii=False)[1:-1]
    if quote == "'":
        encoded = encoded.replace("\\'", "'").replace("'", "\\'").replace('\\"', '"')
    return encoded


def _redact_json_fields(text: str) -> str:
    """Mask quoted ``"password": "..."`` fields inside a string blob.

    A non-sensitive value is still scanned, including escaped JSON nested in
    that string, so ``"note": "{\\"password\\": \\"x\\"}"`` does not hide the
    inner secret.
    """
    def repl(match: re.Match[str]) -> str:
        name = match.group("name")
        quote = match.group("q")
        if is_sensitive_key(name):
            return f"{quote}{name}{quote}: {quote}{REDACTED}{quote}"
        unescaped = _json_unescape(match.group("value"), quote)
        if unescaped is None:
            return match.group(0)
        scanned = _redact_json_fields(unescaped)
        if scanned == unescaped:
            return match.group(0)
        return f"{quote}{name}{quote}: {quote}{_json_escape(scanned, quote)}{quote}"

    return _JSON_FIELD.sub(repl, text)


def redact_text(text: str) -> str:
    # PEM and other value patterns run first so a multiline private key is
    # removed before an assignment match can strip only its BEGIN line.
    for pattern, repl in _VALUE_PATTERNS:
        text = pattern.sub(repl, text)
    return _redact_json_fields(_redact_assignments(text))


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

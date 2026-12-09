"""Configurable redaction pipeline.

Default rules mirror the server (``_redaction_rules``). Users can add sensitive
key names, regex patterns, and custom hook functions. Redaction is best-effort
and is applied before anything leaves the process.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any

from flight_recorder._redaction_rules import (
    REDACTED,
    is_sensitive_key,
    is_token_count,
    redact_text,
)

Hook = Callable[[str | None, Any], Any]

__all__ = ["REDACTED", "Redactor", "is_sensitive_key", "redact_text"]


class Redactor:
    def __init__(self, *, extra_keys: Iterable[str] = (),
                 extra_patterns: Iterable[str | re.Pattern[str]] = (),
                 hooks: Iterable[Hook] = (), max_depth: int = 6) -> None:
        self._extra_keys = {k.lower() for k in extra_keys}
        self._extra_patterns = [re.compile(p) if isinstance(p, str) else p
                                for p in extra_patterns]
        self._hooks = list(hooks)
        self._max_depth = max_depth

    def key_is_sensitive(self, key: str) -> bool:
        return is_sensitive_key(key) or key.lower() in self._extra_keys

    def text(self, value: str) -> str:
        value = redact_text(value)
        for p in self._extra_patterns:
            value = p.sub(REDACTED, value)
        return value

    def __call__(self, value: Any, key: str | None = None, _depth: int = 0) -> Any:
        for hook in self._hooks:
            value = hook(key, value)
        if _depth > self._max_depth:
            return "[TRUNCATED]"
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            out: dict[str, Any] = {}
            for k, v in value.items():
                ks = str(k)
                if self.key_is_sensitive(ks) and not is_token_count(ks, v):
                    out[ks] = REDACTED
                else:
                    out[ks] = self(v, ks, _depth + 1)
            return out
        if isinstance(value, (list, tuple, set, frozenset)):
            return [self(v, key, _depth + 1) for v in value]
        if value is None or isinstance(value, (bool, int, float)):
            return value
        # Unknown objects are never serialised wholesale: only their type is recorded.
        return f"<{type(value).__name__}>"

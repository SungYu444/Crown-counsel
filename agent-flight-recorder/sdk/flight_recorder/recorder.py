"""Recorder: the public SDK entry point.

Design rules:
* Instrumentation never raises into the agent. Internal errors are logged at
  debug level and counted in ``Recorder.stats()``.
* Nothing sensitive is captured by default: no prompts, tool arguments, tool
  results, model responses, environment variables, or headers. Payload capture
  requires ``capture_payloads=True`` and is still redacted and truncated.
* Parent/child relationships propagate with ``contextvars``, so they work
  across threads started with ``contextvars.copy_context()`` and across asyncio tasks.
"""
from __future__ import annotations

import asyncio
import atexit
import contextvars
import functools
import inspect
import json
import logging
import os
import random
import re
import threading
import time
import uuid
import weakref
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, TypeVar

from flight_recorder.event_types import STATUS_FOR, EventType
from flight_recorder.redaction import Redactor
from flight_recorder.transport import BatchSender, HttpTransport, OverflowPolicy, Transport

log = logging.getLogger("flight_recorder")
SCHEMA_VERSION = "1.0"
F = TypeVar("F", bound=Callable[..., Any])
_CUSTOM_TYPE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")
_INTERRUPTS: tuple[type[BaseException], ...] = (KeyboardInterrupt, SystemExit,
                                                 asyncio.CancelledError, GeneratorExit)


def _trace_id() -> str:
    return uuid.uuid4().hex


def _span_id() -> str:
    while True:
        s = os.urandom(8).hex()
        if s != "0" * 16:
            return s


def _clean(s: Any, limit: int = 200) -> str:
    return _CONTROL.sub(" ", str(s)).strip()[:limit] or "unnamed"


@dataclass
class _RunState:
    run_id: str
    trace_id: str
    agent_id: str
    session_id: str
    sampled: bool
    root_span_id: str
    _seq: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def next_seq(self) -> int:
        with self._lock:
            n = self._seq
            self._seq += 1
            return n


@dataclass(frozen=True)
class _Ctx:
    run: _RunState
    span_id: str
    parent_span_id: str | None


_current: contextvars.ContextVar[_Ctx | None] = contextvars.ContextVar(
    "flight_recorder_span", default=None)

_KINDS = {
    "run": (EventType.RUN_STARTED, EventType.RUN_COMPLETED, EventType.RUN_FAILED),
    "task": (EventType.TASK_STARTED, EventType.TASK_COMPLETED, EventType.TASK_FAILED),
    "tool": (EventType.TOOL_CALL_STARTED, EventType.TOOL_CALL_COMPLETED,
             EventType.TOOL_CALL_FAILED),
    "model": (EventType.MODEL_CALL_STARTED, EventType.MODEL_CALL_COMPLETED,
              EventType.MODEL_CALL_FAILED),
}


class Span:
    """A timed operation. Use as ``with`` or ``async with``. Never swallows exceptions."""

    def __init__(self, rec: Recorder, kind: str, name: str, ctx: _Ctx | None,
                 fields: dict[str, Any], metadata: dict[str, Any] | None,
                 run_state: _RunState | None = None) -> None:
        self._rec = rec
        self.kind = kind
        self.name = name
        self._fields = fields
        self._metadata: dict[str, Any] = dict(metadata or {})
        self._end_fields: dict[str, Any] = {}
        self._failure: tuple[str, str | None] | None = None
        self._token: contextvars.Token[_Ctx | None] | None = None
        self._t0 = 0.0
        self._entered = False
        if run_state is not None:  # a run span creates its own run state
            self._ctx: _Ctx | None = _Ctx(run_state, run_state.root_span_id, None)
        elif ctx is not None:
            self._ctx = _Ctx(ctx.run, _span_id(), ctx.span_id)
        else:
            self._ctx = None  # no active run: no-op span

    # ----------------------------------------------------------------- properties
    @property
    def span_id(self) -> str | None:
        return self._ctx.span_id if self._ctx else None

    @property
    def run_id(self) -> str | None:
        return self._ctx.run.run_id if self._ctx else None

    @property
    def trace_id(self) -> str | None:
        return self._ctx.run.trace_id if self._ctx else None

    @property
    def recording(self) -> bool:
        return bool(self._ctx and self._ctx.run.sampled and self._rec.enabled)

    # ----------------------------------------------------------------- annotations
    def set_metadata(self, **kv: Any) -> Span:
        """Attach non-sensitive metadata to the end event (still redacted)."""
        self._metadata.update(kv)
        return self

    def set_usage(self, input_tokens: int | None = None, output_tokens: int | None = None,
                  cached_tokens: int | None = None, source: str = "provider_reported") -> Span:
        """Token usage for model calls. ``source``: provider_reported | estimated | unknown.
        ``input_tokens`` should exclude cached tokens when the provider reports them separately."""
        if source not in ("provider_reported", "estimated", "unknown"):
            source = "unknown"
        self._end_fields["token_usage"] = {
            k: v for k, v in (("input_tokens", input_tokens), ("output_tokens", output_tokens),
                              ("cached_tokens", cached_tokens)) if isinstance(v, int) and v >= 0
        } | {"source": source}
        return self

    def set_reported_cost(self, amount: float | str, currency: str = "USD") -> Span:
        """Cost reported by the provider/framework. Stored separately from computed estimates."""
        self._end_fields["estimated_cost"] = {"amount": str(amount), "currency": currency}
        return self

    def set_args(self, args: Any) -> Span:
        """Recorded only when ``capture_payloads=True``; redacted and truncated."""
        if self._rec.capture_payloads:
            self._metadata["args"] = args
        return self

    def set_result(self, result: Any) -> Span:
        """Recorded only when ``capture_payloads=True``; redacted and truncated."""
        if self._rec.capture_payloads:
            self._metadata["result"] = result
        return self

    def fail(self, error_type: str, message: str | None = None) -> Span:
        """Mark the span failed without raising (e.g. tool returned an error object)."""
        self._failure = (error_type, message)
        return self

    # ----------------------------------------------------------------- lifecycle
    def __enter__(self) -> Span:
        self._entered = True
        self._t0 = time.perf_counter()
        if self._ctx is None:
            return self
        self._rec._safe(self._start)
        self._token = _current.set(self._ctx)
        return self

    def __exit__(self, exc_type: Any, exc: BaseException | None, tb: Any) -> bool:
        if self._token is not None:
            try:
                _current.reset(self._token)
            except ValueError:  # exited in a different context than entered
                pass
            self._token = None
        if self._ctx is not None:
            self._rec._safe(self._end, exc)
        return False

    async def __aenter__(self) -> Span:
        return self.__enter__()

    async def __aexit__(self, exc_type: Any, exc: BaseException | None, tb: Any) -> bool:
        return self.__exit__(exc_type, exc, tb)

    def _start(self) -> None:
        assert self._ctx is not None
        start, _, _ = _KINDS[self.kind]
        if self.kind == "run":
            self._rec._on_run_start(self._ctx.run)
        md = dict(self._fields.pop("_start_metadata", {}) or {})
        self._rec._emit(self._ctx, start, name=self.name, metadata=md, **self._fields)

    def _end(self, exc: BaseException | None) -> None:
        assert self._ctx is not None
        _, ok, failed = _KINDS[self.kind]
        duration = round((time.perf_counter() - self._t0) * 1000, 3)
        md = dict(self._metadata)
        fields = dict(self._fields) | self._end_fields
        try:
            if exc is not None or self._failure is not None:
                if exc is not None:
                    etype, msg = type(exc).__name__, self._rec._error_message(exc)
                    if isinstance(exc, _INTERRUPTS):
                        md["interrupted"] = True
                else:
                    etype, msg = self._failure  # type: ignore[misc]
                self._rec._emit(self._ctx, failed, name=self.name, duration_ms=duration,
                                error_type=_clean(etype), error_message=msg, metadata=md,
                                **fields)
            else:
                self._rec._emit(self._ctx, ok, name=self.name, duration_ms=duration,
                                metadata=md, **fields)
        finally:
            if self.kind == "run":
                self._rec._on_run_end(self._ctx.run)


class _RunSpan(Span):
    """Run span that optionally opens a top-level task span (``task=...``)."""

    def __init__(self, *a: Any, task: str | None = None, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._task_name = task
        self._task: Span | None = None

    def __enter__(self) -> _RunSpan:
        super().__enter__()
        if self._task_name and self._ctx is not None:
            self._task = Span(self._rec, "task", _clean(self._task_name), self._ctx, {}, None)
            self._task.__enter__()
        return self

    def __exit__(self, exc_type: Any, exc: BaseException | None, tb: Any) -> bool:
        if self._task is not None:
            self._task.__exit__(exc_type, exc, tb)
        return super().__exit__(exc_type, exc, tb)

    async def __aenter__(self) -> _RunSpan:
        return self.__enter__()

    @property
    def task(self) -> Span | None:
        return self._task


class Recorder:
    """Instrument any Python agent. Thread-safe and asyncio-safe.

    Parameters (all keyword-only after ``api_key``):
        endpoint: Flight Recorder base URL. If ``None`` and no ``transport`` is
            given, the recorder is disabled (all calls become no-ops).
        api_key: write-scoped API key. Never logged or included in events.
        agent_id: default agent id for runs.
        sample_rate: fraction of runs recorded (decided once per run).
        capture_payloads: opt in to recording tool args/results set via
            ``set_args``/``set_result``. Off by default.
        capture_error_messages: include (redacted, truncated) exception messages.
        overflow: ``drop_oldest`` | ``drop_newest`` | ``block`` when the queue is full.
        heartbeat_interval_s: emit HEARTBEAT for active runs at this interval.
        demo: mark everything as synthetic demonstration data.
    """

    def __init__(self, endpoint: str | None = None, api_key: str | None = None, *,
                 agent_id: str = "agent", session_id: str | None = None,
                 transport: Transport | None = None, sample_rate: float = 1.0,
                 capture_payloads: bool = False, capture_error_messages: bool = True,
                 redactor: Redactor | None = None, max_payload_chars: int = 2000,
                 max_metadata_bytes: int = 12_000, max_queue: int = 10_000,
                 batch_size: int = 200, flush_interval_s: float = 1.0,
                 overflow: OverflowPolicy = "drop_oldest", block_timeout_s: float = 0.5,
                 max_retries: int = 4, timeout_s: float = 5.0,
                 heartbeat_interval_s: float | None = None, emit_lifecycle: bool = True,
                 demo: bool = False, enabled: bool = True, register_atexit: bool = True) -> None:
        self.producer_id = str(uuid.uuid4())
        self.default_agent_id = _clean(agent_id)
        self.session_id = _clean(session_id) if session_id else f"session-{uuid.uuid4()}"
        self.sample_rate = min(1.0, max(0.0, float(sample_rate)))
        self.capture_payloads = capture_payloads
        self.capture_error_messages = capture_error_messages
        self.redactor = redactor or Redactor()
        self.max_payload_chars = max_payload_chars
        self.max_metadata_bytes = max_metadata_bytes
        self.emit_lifecycle = emit_lifecycle
        self.demo = demo
        self._internal_errors = 0
        self._sampled_out = 0
        self._active: dict[str, _RunState] = {}
        self._agents_started: dict[str, _RunState] = {}
        self._lock = threading.Lock()
        self._closed = False
        self._warned_no_run = False
        if transport is None and endpoint:
            transport = HttpTransport(endpoint, api_key, timeout_s)
        self.enabled = bool(enabled and transport is not None)
        self._sender: BatchSender | None = None
        if self.enabled:
            assert transport is not None
            self._sender = BatchSender(transport, max_queue=max_queue, batch_size=batch_size,
                                       flush_interval_s=flush_interval_s, overflow=overflow,
                                       block_timeout_s=block_timeout_s, max_retries=max_retries)
        elif enabled:
            log.info("flight recorder disabled: no endpoint or transport configured")
        self._hb_stop = threading.Event()
        self._hb_thread: threading.Thread | None = None
        if self.enabled and heartbeat_interval_s:
            self._hb_thread = threading.Thread(target=self._heartbeat_loop,
                                               args=(heartbeat_interval_s,),
                                               name="flight-recorder-heartbeat", daemon=True)
            self._hb_thread.start()
        if register_atexit:
            ref = weakref.ref(self)
            atexit.register(lambda: (r := ref()) is not None and r.shutdown(timeout_s=2.0))

    def __repr__(self) -> str:
        return f"Recorder(enabled={self.enabled}, producer_id={self.producer_id!r})"

    def __enter__(self) -> Recorder:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.shutdown()

    # ----------------------------------------------------------------- span factories
    def run(self, agent: str | None = None, task: str | None = None, *, name: str | None = None,
            run_id: str | None = None, session_id: str | None = None,
            traceparent: str | None = None, metadata: dict[str, Any] | None = None) -> _RunSpan:
        """Start a run (root span). ``task`` additionally opens a top-level task span."""
        trace_id = _trace_id()
        md = dict(metadata or {})
        parent = _current.get()
        if traceparent and (m := _TRACEPARENT.match(traceparent.strip().lower())):
            if m.group(1) != "0" * 32:
                trace_id = m.group(1)
                md["remote_parent_span_id"] = m.group(2)
        elif parent is not None:  # nested run: same trace, linked by metadata
            trace_id = parent.run.trace_id
            md["parent_run_id"] = parent.run.run_id
            md["parent_span_id_in_parent_run"] = parent.span_id
        sampled = self.sample_rate >= 1.0 or random.random() < self.sample_rate
        if not sampled:
            self._sampled_out += 1
        rs = _RunState(run_id=_clean(run_id) if run_id else f"run-{uuid.uuid4()}",
                       trace_id=trace_id, agent_id=_clean(agent) if agent else
                       self.default_agent_id,
                       session_id=_clean(session_id) if session_id else self.session_id,
                       sampled=sampled, root_span_id=_span_id())
        label = name or task or "run"
        return _RunSpan(self, "run", _clean(label), None, {"_start_metadata": md}, None,
                        run_state=rs, task=task)

    def task(self, name: str, *, metadata: dict[str, Any] | None = None) -> Span:
        return self._child("task", name, {}, metadata)

    def tool_call(self, tool_name: str, *, args: Any = None, attempt: int | None = None,
                  retry_of: Span | str | None = None,
                  metadata: dict[str, Any] | None = None) -> Span:
        """Tool call span. ``args`` are recorded only with ``capture_payloads=True``."""
        f: dict[str, Any] = {"tool_name": _clean(tool_name)}
        self._retry_fields(f, attempt, retry_of)
        span = self._child("tool", tool_name, f, metadata)
        if args is not None:
            span.set_args(args)
        return span

    def model_call(self, model: str, *, provider: str | None = None, attempt: int | None = None,
                   retry_of: Span | str | None = None,
                   metadata: dict[str, Any] | None = None) -> Span:
        """Model call span. Record usage with ``span.set_usage(...)``. Prompts and
        responses are never captured automatically."""
        f: dict[str, Any] = {"model_name": _clean(model)}
        if provider:
            f["provider"] = _clean(provider, 100)
        self._retry_fields(f, attempt, retry_of)
        return self._child("model", model, f, metadata)

    def _retry_fields(self, f: dict[str, Any], attempt: int | None,
                      retry_of: Span | str | None) -> None:
        if attempt is not None and attempt >= 1:
            f["attempt"] = int(attempt)
        rid = retry_of.span_id if isinstance(retry_of, Span) else retry_of
        if rid:
            f["retry_of_span_id"] = rid

    def _child(self, kind: str, name: str, fields: dict[str, Any],
               metadata: dict[str, Any] | None) -> Span:
        ctx = _current.get()
        if ctx is None and not self._warned_no_run:
            self._warned_no_run = True
            log.warning("flight recorder: %s '%s' outside of recorder.run(); not recorded",
                        kind, name)
        return Span(self, kind, _clean(name), ctx, fields, metadata)

    # ----------------------------------------------------------------- decorators
    def traced_tool(self, name: str | None = None) -> Callable[[F], F]:
        return self._decorator(lambda fn: self.tool_call(name or fn.__name__))

    def traced_task(self, name: str | None = None) -> Callable[[F], F]:
        return self._decorator(lambda fn: self.task(name or fn.__name__))

    def traced_model(self, model: str, provider: str | None = None) -> Callable[[F], F]:
        return self._decorator(lambda fn: self.model_call(model, provider=provider))

    def traced_run(self, agent: str | None = None, task: str | None = None) -> Callable[[F], F]:
        return self._decorator(lambda fn: self.run(agent=agent, task=task, name=fn.__name__))

    @staticmethod
    def _decorator(make: Callable[[Callable[..., Any]], Span]) -> Callable[[F], F]:
        def deco(fn: F) -> F:
            if inspect.iscoroutinefunction(fn):
                @functools.wraps(fn)
                async def aw(*a: Any, **kw: Any) -> Any:
                    async with make(fn):
                        return await fn(*a, **kw)
                return aw  # type: ignore[return-value]

            @functools.wraps(fn)
            def w(*a: Any, **kw: Any) -> Any:
                with make(fn):
                    return fn(*a, **kw)
            return w  # type: ignore[return-value]
        return deco

    # ----------------------------------------------------------------- point events
    def emit(self, event_type: str | EventType, *, status: str | None = None,
             metadata: dict[str, Any] | None = None, **fields: Any) -> str | None:
        """Emit a point event on the current span. Unknown (future) uppercase types
        are allowed and default to status ``info``. Returns the event id or None."""
        ctx = _current.get()
        if ctx is None:
            return None
        et = str(event_type.value if isinstance(event_type, EventType) else event_type)
        if not _CUSTOM_TYPE.match(et):
            log.debug("flight recorder: invalid event type %r", et)
            return None
        return self._safe(self._emit, ctx, et, metadata=dict(metadata or {}), _status=status,
                          **fields)

    def heartbeat(self, **metadata: Any) -> str | None:
        ctx = _current.get()
        if ctx is None:
            return None
        root = _Ctx(ctx.run, ctx.run.root_span_id, None)
        return self._safe(self._emit, root, EventType.HEARTBEAT, metadata=metadata)

    def warning(self, message: str, **metadata: Any) -> str | None:
        return self.emit(EventType.WARNING, metadata={"message": message, **metadata})

    def retry_scheduled(self, *, attempt: int, delay_s: float | None = None,
                        reason: str | None = None, tool_name: str | None = None,
                        retry_of: Span | str | None = None) -> str | None:
        f: dict[str, Any] = {}
        if tool_name:
            f["tool_name"] = _clean(tool_name)
        self._retry_fields(f, attempt, retry_of)
        md: dict[str, Any] = {"delay_s": delay_s}
        if reason:
            md["reason"] = reason
        return self.emit(EventType.RETRY_SCHEDULED, metadata=md, **f)

    def approval_requested(self, approval_id: str, *, action: str,
                           **metadata: Any) -> str | None:
        """Informational record of an approval request. The recorder does not
        enforce or decide approvals."""
        return self.emit(EventType.APPROVAL_REQUESTED, approval_id=_clean(approval_id),
                         metadata={"action": action, **metadata})

    def approval_granted(self, approval_id: str, **metadata: Any) -> str | None:
        return self.emit(EventType.APPROVAL_GRANTED, approval_id=_clean(approval_id),
                         metadata=metadata)

    def approval_denied(self, approval_id: str, *, reason: str = "denied",
                        **metadata: Any) -> str | None:
        """``reason`` of ``expired`` or ``cancelled`` is displayed as that state."""
        return self.emit(EventType.APPROVAL_DENIED, approval_id=_clean(approval_id),
                         metadata={"reason": reason, **metadata})

    def checkpoint(self, checkpoint_id: str, *, storage_ref: str | None = None,
                   state_version: str | None = None, integrity_hash: str | None = None,
                   size_bytes: int | None = None, **metadata: Any) -> str | None:
        """Record checkpoint *metadata* only. Never pass serialized state here."""
        md = {k: v for k, v in (("storage_ref", storage_ref), ("state_version", state_version),
                                ("integrity_hash", integrity_hash), ("size_bytes", size_bytes))
              if v is not None}
        return self.emit(EventType.CHECKPOINT_CREATED, checkpoint_id=_clean(checkpoint_id),
                         metadata={**md, **metadata})

    def traceparent(self) -> str | None:
        """W3C traceparent for the current span, for propagation to other services."""
        ctx = _current.get()
        if ctx is None:
            return None
        return f"00-{ctx.run.trace_id}-{ctx.span_id}-{'01' if ctx.run.sampled else '00'}"

    @staticmethod
    def current_span_id() -> str | None:
        ctx = _current.get()
        return ctx.span_id if ctx else None

    # ----------------------------------------------------------------- control
    def flush(self, timeout_s: float = 5.0) -> bool:
        if not self._sender:
            return True
        try:
            return self._sender.flush(timeout_s)
        except Exception:
            return False

    def shutdown(self, timeout_s: float = 5.0) -> bool:
        """Emit AGENT_STOPPED, flush, and stop background threads. Idempotent."""
        with self._lock:
            if self._closed:
                return True
            self._closed = True
            agents = list(self._agents_started.values())
        self._hb_stop.set()
        for rs in agents:
            self._safe(self._emit, _Ctx(rs, rs.root_span_id, None), EventType.AGENT_STOPPED,
                       metadata={})
        if not self._sender:
            return True
        try:
            return self._sender.close(timeout_s)
        except Exception:
            return False

    def stats(self) -> dict[str, int]:
        s = dict(self._sender.stats) if self._sender else {}
        s["queue_size"] = self._sender.queue_size() if self._sender else 0
        s["internal_errors"] = self._internal_errors
        s["runs_sampled_out"] = self._sampled_out
        return s

    # ----------------------------------------------------------------- internals
    def _safe(self, fn: Callable[..., Any], *a: Any, **kw: Any) -> Any:
        try:
            return fn(*a, **kw)
        except Exception:
            self._internal_errors += 1
            log.debug("flight recorder internal error", exc_info=True)
            return None

    def _error_message(self, exc: BaseException) -> str | None:
        if not self.capture_error_messages:
            return None
        msg = str(exc)
        return self.redactor.text(_CONTROL.sub(" ", msg))[:1000] if msg else None

    def _on_run_start(self, rs: _RunState) -> None:
        with self._lock:
            self._active[rs.run_id] = rs
            need_lifecycle = (self.emit_lifecycle and rs.agent_id not in self._agents_started
                              and not self._closed)
            if need_lifecycle:
                # One lifecycle stream per (producer, agent); not a real run.
                life = _RunState(run_id=f"lifecycle-{self.producer_id}-{rs.agent_id}"[:200],
                                 trace_id=_trace_id(), agent_id=rs.agent_id,
                                 session_id=rs.session_id, sampled=True,
                                 root_span_id=_span_id())
                self._agents_started[rs.agent_id] = life
        if need_lifecycle:
            self._emit(_Ctx(life, life.root_span_id, None), EventType.AGENT_STARTED,
                       metadata={"sdk": "flight-recorder-python", "sdk_version": "0.1.0"})

    def _on_run_end(self, rs: _RunState) -> None:
        with self._lock:
            self._active.pop(rs.run_id, None)

    def _heartbeat_loop(self, interval: float) -> None:
        while not self._hb_stop.wait(interval):
            with self._lock:
                runs = list(self._active.values())
            for rs in runs:
                self._safe(self._emit, _Ctx(rs, rs.root_span_id, None), EventType.HEARTBEAT,
                           metadata={})

    def _metadata(self, md: dict[str, Any]) -> dict[str, Any]:
        out = self.redactor(_truncate(md, self.max_payload_chars))
        if not isinstance(out, dict):
            out = {}
        if self.demo:
            out["demo"] = True
        size = len(json.dumps(out, default=str))
        if size > self.max_metadata_bytes:
            out = {"_truncated": True, "_original_bytes": size}
            if self.demo:
                out["demo"] = True
        return out

    def _emit(self, ctx: _Ctx, event_type: str | EventType, *, metadata: dict[str, Any],
              _status: str | None = None, **fields: Any) -> str | None:
        if not self.enabled or not ctx.run.sampled or self._sender is None:
            return None
        et = str(event_type.value if isinstance(event_type, EventType) else event_type)
        status = STATUS_FOR.get(et) or (_status if _status in (
            "started", "succeeded", "failed", "pending", "info") else "info")
        eid = str(uuid.uuid4())
        rs = ctx.run
        ev: dict[str, Any] = {
            "event_id": eid, "schema_version": SCHEMA_VERSION, "producer_id": self.producer_id,
            "agent_id": rs.agent_id, "session_id": rs.session_id, "run_id": rs.run_id,
            "trace_id": rs.trace_id, "span_id": ctx.span_id,
            "parent_span_id": ctx.parent_span_id, "event_type": et,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "sequence_number": rs.next_seq(), "status": status,
            "metadata": self._metadata(metadata),
        }
        for k, v in fields.items():
            if v is None or k.startswith("_"):
                continue
            if k == "error_message":
                v = self.redactor.text(str(v))[:1000]
            ev[k] = v
        self._sender.enqueue(ev)
        return eid


def _truncate(v: Any, limit: int, depth: int = 0) -> Any:
    if isinstance(v, str):
        return v if len(v) <= limit else v[:limit] + f"...[truncated {len(v) - limit} chars]"
    if depth > 6:
        return "[TRUNCATED]"
    if isinstance(v, dict):
        return {str(k)[:200]: _truncate(x, limit, depth + 1) for k, x in list(v.items())[:200]}
    if isinstance(v, (list, tuple)):
        items = [_truncate(x, limit, depth + 1) for x in list(v)[:200]]
        if len(v) > 200:
            items.append(f"[{len(v) - 200} more items]")
        return items
    return v

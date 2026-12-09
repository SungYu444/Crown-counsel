"""Event transports and the bounded, batching background sender.

The sender never raises into the instrumented application. When the backend
is unavailable, events wait in a bounded in-memory queue; when the queue is
full the configured overflow policy applies and drops are counted. Events
that still cannot be delivered after retries are dropped and counted.
**Event loss is possible by design**: observability must not take the agent
down with it.
"""
from __future__ import annotations

import json
import logging
import random
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any, Literal, Protocol

log = logging.getLogger("flight_recorder")

OverflowPolicy = Literal["drop_oldest", "drop_newest", "block"]


class SendResult:
    __slots__ = ("ok", "retryable", "accepted", "duplicates", "rejected", "conflicts", "detail")

    def __init__(self, ok: bool, retryable: bool = False, accepted: int = 0, duplicates: int = 0,
                 rejected: int = 0, conflicts: int = 0, detail: str = "") -> None:
        self.ok, self.retryable, self.detail = ok, retryable, detail
        self.accepted, self.duplicates = accepted, duplicates
        self.rejected, self.conflicts = rejected, conflicts


class Transport(Protocol):
    def send(self, events: list[dict[str, Any]]) -> SendResult: ...


class HttpTransport:
    """POSTs batches to ``/api/events/batch`` using only the standard library."""

    def __init__(self, endpoint: str, api_key: str | None, timeout_s: float = 5.0) -> None:
        self.url = endpoint.rstrip("/") + "/api/events/batch"
        self._api_key = api_key
        self.timeout_s = timeout_s

    def __repr__(self) -> str:  # never show the key
        return f"HttpTransport(url={self.url!r})"

    def send(self, events: list[dict[str, Any]]) -> SendResult:
        body = json.dumps({"events": events}, separators=(",", ":"), default=str).encode()
        req = urllib.request.Request(self.url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        if self._api_key:
            req.add_header("Authorization", f"Bearer {self._api_key}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:  # noqa: S310
                return self._parse(resp.status, resp.read())
        except urllib.error.HTTPError as e:
            data = e.read() if e.fp else b""
            if e.code in (207, 422):
                return self._parse(e.code, data)
            if e.code == 413:
                return SendResult(False, False, detail="HTTP 413")
            retryable = e.code in (408, 429) or e.code >= 500
            return SendResult(False, retryable, detail=f"HTTP {e.code}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            return SendResult(False, True, detail=type(e).__name__)

    @staticmethod
    def _parse(status: int, data: bytes) -> SendResult:
        try:
            j = json.loads(data or b"{}")
        except ValueError:
            j = {}
        return SendResult(True, accepted=j.get("accepted", 0), duplicates=j.get("duplicates", 0),
                          rejected=j.get("rejected", 0), conflicts=j.get("conflicts", 0),
                          detail=f"HTTP {status}")


class FileTransport:
    """Appends events as JSON Lines (offline mode). Import later with
    ``flight-recorder-import``. The file contains already-redacted events."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def send(self, events: list[dict[str, Any]]) -> SendResult:
        try:
            with self._lock, self.path.open("a", encoding="utf-8") as f:
                for e in events:
                    f.write(json.dumps(e, separators=(",", ":"), default=str) + "\n")
            return SendResult(True, accepted=len(events))
        except OSError as e:
            return SendResult(False, True, detail=type(e).__name__)


class MemoryTransport:
    """Keeps events in memory. Useful for tests and local debugging."""

    def __init__(self, fail: bool = False) -> None:
        self.events: list[dict[str, Any]] = []
        self.fail = fail
        self.calls = 0

    def send(self, events: list[dict[str, Any]]) -> SendResult:
        self.calls += 1
        if self.fail:
            return SendResult(False, True, detail="simulated outage")
        self.events.extend(events)
        return SendResult(True, accepted=len(events))


class BatchSender:
    def __init__(self, transport: Transport, *, max_queue: int = 10_000, batch_size: int = 200,
                 flush_interval_s: float = 1.0, overflow: OverflowPolicy = "drop_oldest",
                 block_timeout_s: float = 0.5, max_retries: int = 4,
                 max_backoff_s: float = 10.0) -> None:
        if overflow not in ("drop_oldest", "drop_newest", "block"):
            raise ValueError("overflow must be drop_oldest, drop_newest or block")
        self.transport = transport
        self.max_queue = max(1, max_queue)
        self.batch_size = max(1, min(batch_size, 500))
        self.flush_interval_s = flush_interval_s
        self.overflow = overflow
        self.block_timeout_s = block_timeout_s
        self.max_retries = max_retries
        self.max_backoff_s = max_backoff_s
        self._q: deque[dict[str, Any]] = deque()
        self._cv = threading.Condition()
        self._inflight = 0
        self._stop = False
        self._flush_requested = False
        self.stats = {"enqueued": 0, "sent": 0, "duplicates": 0, "rejected_by_server": 0,
                      "conflicts": 0, "dropped_queue_full": 0, "dropped_send_failed": 0,
                      "send_attempts_failed": 0}
        self._last_warn = 0.0
        self._thread = threading.Thread(target=self._loop, name="flight-recorder-sender",
                                        daemon=True)
        self._thread.start()

    # -------------------------------------------------------------- producer side
    def enqueue(self, event: dict[str, Any]) -> bool:
        with self._cv:
            if self._stop:
                self.stats["dropped_queue_full"] += 1
                return False
            if len(self._q) >= self.max_queue:
                if self.overflow == "block":
                    deadline = time.monotonic() + self.block_timeout_s
                    while len(self._q) >= self.max_queue and not self._stop:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        self._cv.wait(remaining)
                if len(self._q) >= self.max_queue:
                    if self.overflow == "drop_oldest":
                        self._q.popleft()
                    else:  # drop_newest, or block timed out
                        self.stats["dropped_queue_full"] += 1
                        self._warn("event queue full; dropping events")
                        return False
                    self.stats["dropped_queue_full"] += 1
                    self._warn("event queue full; dropping oldest events")
            self._q.append(event)
            self.stats["enqueued"] += 1
            if len(self._q) >= self.batch_size:
                self._cv.notify_all()
            return True

    def queue_size(self) -> int:
        return len(self._q)

    def flush(self, timeout_s: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout_s
        with self._cv:
            self._flush_requested = True
            self._cv.notify_all()
            while (self._q or self._inflight) and self._thread.is_alive():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cv.wait(min(remaining, 0.05))
            return not self._q and not self._inflight

    def close(self, timeout_s: float = 5.0) -> bool:
        ok = self.flush(timeout_s)
        with self._cv:
            self._stop = True
            self._cv.notify_all()
        self._thread.join(timeout=max(0.1, timeout_s))
        return ok

    # -------------------------------------------------------------- sender thread
    def _loop(self) -> None:
        while True:
            with self._cv:
                if not self._q and not self._stop:
                    self._cv.wait(self.flush_interval_s)
                elif (len(self._q) < self.batch_size and not self._flush_requested
                      and not self._stop):
                    self._cv.wait(self.flush_interval_s)
                if self._stop and not self._q:
                    return
                batch = [self._q.popleft() for _ in range(min(self.batch_size, len(self._q)))]
                self._inflight = len(batch)
                if not self._q:
                    self._flush_requested = False
                self._cv.notify_all()  # wake blocked producers
            if batch:
                try:
                    self._send_with_retry(batch)
                except Exception:  # never let the sender thread die
                    log.debug("flight recorder sender error", exc_info=True)
                    self.stats["dropped_send_failed"] += len(batch)
            with self._cv:
                self._inflight = 0
                self._cv.notify_all()

    def _send_with_retry(self, batch: list[dict[str, Any]]) -> None:
        backoff = 0.25
        for attempt in range(self.max_retries + 1):
            res = self.transport.send(batch)
            if res.ok:
                self.stats["sent"] += res.accepted
                self.stats["duplicates"] += res.duplicates
                self.stats["rejected_by_server"] += res.rejected
                self.stats["conflicts"] += res.conflicts
                if res.rejected:
                    self._warn(f"backend rejected {res.rejected} event(s)")
                return
            self.stats["send_attempts_failed"] += 1
            if res.detail == "HTTP 413" and len(batch) > 1:
                mid = len(batch) // 2
                self._send_with_retry(batch[:mid])
                self._send_with_retry(batch[mid:])
                return
            if not res.retryable or attempt == self.max_retries or self._stop:
                break
            time.sleep(min(self.max_backoff_s, backoff) * (0.5 + random.random() / 2))
            backoff *= 2
        self.stats["dropped_send_failed"] += len(batch)
        self._warn(f"could not deliver {len(batch)} event(s): {res.detail}")

    def _warn(self, msg: str) -> None:
        now = time.monotonic()
        if now - self._last_warn > 30:  # rate-limit warnings
            self._last_warn = now
            log.warning("flight recorder: %s", msg)

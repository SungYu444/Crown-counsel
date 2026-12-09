"""In-process notification broker for Server-Sent Events.

Messages carry identifiers only (never event payloads). Each subscriber has a
bounded queue; when it overflows the subscriber gets a single ``resync``
message and should refetch, so slow clients cannot exhaust memory.
"""
from __future__ import annotations

import asyncio
import json
import threading
from typing import Any


class Broker:
    def __init__(self, queue_size: int = 100) -> None:
        self._subs: set[asyncio.Queue[str]] = set()
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queue_size = queue_size

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=self._queue_size)
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        with self._lock:
            self._subs.discard(q)

    def _deliver(self, msg: str) -> None:
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                # Drop backlog, tell the client to refetch.
                while not q.empty():
                    q.get_nowait()
                q.put_nowait(json.dumps({"type": "resync"}))

    def publish(self, payload: dict[str, Any]) -> None:
        """Thread-safe; callable from sync request handlers running in the threadpool."""
        if self._loop is None or self._loop.is_closed():
            return
        msg = json.dumps(payload, default=str)
        try:
            self._loop.call_soon_threadsafe(self._deliver, msg)
        except RuntimeError:
            pass


broker = Broker()

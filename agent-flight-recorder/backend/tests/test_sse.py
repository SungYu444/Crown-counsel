from __future__ import annotations

import asyncio
import json
import threading

from app.sse import Broker


def test_publish_from_thread_reaches_subscriber():
    async def main():
        b = Broker()
        b.bind_loop(asyncio.get_running_loop())
        q = b.subscribe()
        t = threading.Thread(target=b.publish, args=({"type": "events", "run_ids": ["r1"]},))
        t.start()
        t.join()
        msg = json.loads(await asyncio.wait_for(q.get(), 1))
        assert msg == {"type": "events", "run_ids": ["r1"]}
        b.unsubscribe(q)
        assert b.subscriber_count == 0
    asyncio.run(main())


def test_slow_subscriber_bounded_and_told_to_resync():
    async def main():
        b = Broker(queue_size=3)
        b.bind_loop(asyncio.get_running_loop())
        q = b.subscribe()
        for i in range(10):
            b.publish({"i": i})
        await asyncio.sleep(0.05)
        assert q.qsize() <= 3
        items = [json.loads(q.get_nowait()) for _ in range(q.qsize())]
        assert {"type": "resync"} in items
    asyncio.run(main())


def test_publish_without_loop_is_noop():
    Broker().publish({"x": 1})

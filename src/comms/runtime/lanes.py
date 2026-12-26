"""Where a tool call runs (R-TG6): off the event loop, in one of two lanes.

- **write**: one thread, first come first served. Every effect (a write tool, a campaign's
  delivery, the events that settle one) runs here, so two effects never overlap, as before.
- **read**: a few threads. Reads overlap each other and a write only while one of them waits for
  a provider; the connection's ``Turn`` keeps everything else to one thread at a time.

``exclusive`` runs a step on the loop's own thread between two writes: the operator's commands
and maintenance, which use the loop-bound legacy database or start tasks.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

from comms.core.turn import Turn

__all__ = ["READERS", "Lanes"]

READERS = 4


class Lanes:
    def __init__(self, turn: Turn) -> None:
        self._turn = turn
        self._writes = ThreadPoolExecutor(1, thread_name_prefix="write-lane")
        self._reads = ThreadPoolExecutor(READERS, thread_name_prefix="read-lane")
        self._running: set[Future[Any]] = set()

    def __repr__(self) -> str:
        return "Lanes()"

    def submit(self, step: Callable[[], Any], *, read_only: bool) -> Future[Any]:
        """Queue a step from any thread. A step still waiting when its caller goes away is
        dropped; one that started always finishes and records its outcome."""

        def turned() -> Any:
            with self._turn.held():
                return step()

        future = (self._reads if read_only else self._writes).submit(turned)
        self._running.add(future)
        future.add_done_callback(self._running.discard)
        return future

    async def run(self, step: Callable[[], Any], *, read_only: bool) -> Any:
        return await asyncio.wrap_future(self.submit(step, read_only=read_only))

    async def exclusive(self, step: Callable[[], Any]) -> Any:
        """Run ``step`` here, on the loop's thread, while the write lane is parked."""
        loop = asyncio.get_running_loop()
        parked: asyncio.Future[None] = loop.create_future()
        done = threading.Event()

        def reached() -> None:
            if not parked.done():
                parked.set_result(None)

        def park() -> None:
            loop.call_soon_threadsafe(reached)
            done.wait()

        def dropped(future: Future[Any]) -> None:
            if future.cancelled():  # the lanes closed first: never leave the caller waiting
                loop.call_soon_threadsafe(parked.cancel)

        self._writes.submit(park).add_done_callback(dropped)
        try:
            await parked
            with self._turn.held():
                return step()
        finally:
            done.set()

    async def close(self, *, timeout: float) -> bool:
        """Drop what has not started and wait for what has. False when a call is still out: the
        connection's close then keeps it from writing, and startup recovery settles it."""
        self._writes.shutdown(wait=False, cancel_futures=True)
        self._reads.shutdown(wait=False, cancel_futures=True)
        waiting = [asyncio.wrap_future(f) for f in tuple(self._running) if not f.done()]
        if not waiting:
            return True
        _done, pending = await asyncio.wait(waiting, timeout=timeout)
        return not pending

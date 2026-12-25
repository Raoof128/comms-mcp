"""One thread at a time works on ``comms.db``; a provider call is made without it (R-TG6).

The daemon holds one SQLite connection. Tool calls run on worker threads, so a slow provider no
longer stops the event loop, and each holds the connection's ``Turn`` for everything it does
except the provider call itself: ``provider_io`` hands the turn over for exactly that long. The
code between two provider calls therefore still runs alone, as it did on the one loop thread.

``provider_io`` does nothing when this thread holds no turn (tests, the CLI, the bot's long
poll), and never hands over a turn inside an open transaction: that transaction belongs to the
thread that opened it.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

__all__ = ["Turn", "TurnClosed", "provider_io"]

_THREAD = threading.local()


class TurnClosed(BaseException):
    """The connection closed while this thread was in a provider call. ``BaseException``, so no
    handler records an outcome it can no longer store: startup recovery settles the call."""


class Turn:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._depth = 0  # changed only by the thread that holds the lock
        self._closed = False
        self.in_transaction = False  # set by the connection, by the thread that holds the lock

    def __repr__(self) -> str:
        return "Turn()"

    def acquire(self) -> None:
        self._lock.acquire()
        self._depth += 1

    def release(self) -> None:
        self._depth -= 1
        self._lock.release()

    def close(self) -> None:
        self._closed = True

    @contextmanager
    def held(self) -> Iterator[None]:
        self.acquire()
        previous = getattr(_THREAD, "turn", None)
        _THREAD.turn = self
        try:
            yield
        finally:
            _THREAD.turn = previous
            self.release()

    def _hand_over(self) -> int:
        depth, self._depth = self._depth, 0
        for _ in range(depth):
            self._lock.release()
        return depth

    def _take_back(self, depth: int) -> None:
        for _ in range(depth):
            self._lock.acquire()
        self._depth = depth  # restored even when closed, so every holder's release balances
        if self._closed:
            raise TurnClosed


@contextmanager
def provider_io() -> Iterator[None]:
    """Around one provider call (or a wait before one): other threads may work meanwhile."""
    turn: Turn | None = getattr(_THREAD, "turn", None)
    if turn is None or turn.in_transaction:
        yield
        return
    depth = turn._hand_over()
    _THREAD.turn = None
    try:
        yield
    finally:
        _THREAD.turn = turn
        turn._take_back(depth)

"""Startup recovery and the supervised background workers (D39-PRE Task E5).

``startup_recovery`` runs once, before any listener: interrupted admin mutations settle (A19)
and campaigns left mid-delivery are reconciled, never resent (5b-4 recovery).

``Workers`` runs the daemon's loops, each step in its lane (``runtime/lanes.py``, R-TG6): a step
that makes or settles an effect in the one write lane, the relay's pull with the reads, and
maintenance on the event loop's own thread between two writes. The daemon holds one SQLite
connection, used by one thread at a time. Provider I/O happens outside any transaction (R18).
Without lanes (unit tests) every step runs on the event loop's thread.
A step's exception is classified by type in one table (owner amendment):

- **recoverable** (a provider or the network is down, a rate limit, a temporary refusal): logged
  once by a fixed code with no message text (text could hold provider data), then the loop
  backs off, doubling to at most 300 s and resetting on success; the daemon stays up;
- **safety** (audit, key-store or database integrity, a lost update-stream claim, and any type
  not in the table: fail closed): the integrity latch is set, every effect-making loop pauses,
  and the listeners keep serving reads while writes answer ``AUDIT_INTEGRITY_DEGRADED``.
  Effect-making loops pause while the latch is set and resume when it clears (the cutover's
  write hold, or an audit repair); they never exit on it.
  Database corruption also stops the daemon (``DaemonStop``), which exits nonzero.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import sqlcipher3

from comms.core.audit.integrity import is_degraded, latch_degraded
from comms.core.delivery.engine import Engine, ExecutorLease
from comms.core.delivery.recovery import recover
from comms.core.delivery.scheduling import run_due
from comms.runtime.adapters import Adapters
from comms.runtime.lanes import Lanes
from comms.runtime.state import CommsState
from comms.services.recovery import recover_mutations
from comms.transports.telegram.bot.http import BotRefused, BotTransportError
from comms.transports.telegram.bot.updates import PollingRefused
from comms.transports.telegram.telegram.deadline import DeadlineExceeded
from comms.transports.whatsapp.cloud.http import GraphRefused, GraphTransportError

__all__ = ["RECOVERABLE", "DaemonStop", "Loop", "Workers", "build_workers", "startup_recovery"]

_logger = logging.getLogger("comms.workers")
MAX_BACKOFF_S = 300.0
TOKEN_REFRESH_S = 21_600.0
PAUSE_CHECK_S = 1.0  # a paused loop re-checks the latch this often, whatever its own period
RECOVERABLE: tuple[type[BaseException], ...] = (
    BotTransportError,
    BotRefused,
    PollingRefused,
    GraphTransportError,
    GraphRefused,
    DeadlineExceeded,
    TimeoutError,
    ConnectionError,
)
_FATAL: tuple[type[BaseException], ...] = (sqlcipher3.dbapi2.DatabaseError,)


Lane = Literal["loop", "exclusive", "write", "read"]


class DaemonStop(Exception):
    """A worker met a failure the daemon cannot run through; the daemon exits nonzero."""


@dataclass(frozen=True)
class Loop:
    name: str
    step: Callable[[], Any]
    every: float
    effects: bool  # starts external effects: stops once the latch is set
    lane: Lane = "loop"
    not_before: float = 0.0  # monotonic deadline carried across adapter reloads


def startup_recovery(state: CommsState, lease: ExecutorLease, *, now: datetime) -> dict[str, int]:
    mutations = recover_mutations(state.writer)
    campaigns = recover(lease, state.conn, now=now)
    return {
        "mutations_settled": mutations.settled,
        "mutations_unknown": mutations.unknown,
        "mutations_resumable": mutations.resumable,
        "deliveries_marked_unknown": campaigns.marked_unknown,
        "campaigns_resumable": len(campaigns.resumable),
    }


class Workers:
    def __init__(
        self,
        conn: Any,
        loops: tuple[Loop, ...],
        *,
        clock: Callable[[], datetime],
        lanes: Lanes | None = None,
    ) -> None:
        self._conn, self.loops, self._clock, self._lanes = conn, loops, clock, lanes

    async def _step(self, loop: Loop, stop: asyncio.Event) -> bool:
        """Return whether this step ran, so a paused loop can resume promptly."""
        if self._lanes is None or loop.lane == "loop":
            result = loop.step()
            if inspect.isawaitable(result):  # e.g. the bot's long poll, waiting off the loop
                await result
            return True

        def run_if_current() -> bool:
            # Waiting for the lane can span an adapter reload or a failed audit. Check
            # again while holding the database turn, before invoking the old adapters.
            if stop.is_set() or (loop.effects and is_degraded(self._conn)):
                return False
            loop.step()
            return True

        if loop.lane == "exclusive":
            return await self._lanes.exclusive(run_if_current)
        return await self._lanes.run(run_if_current, read_only=loop.lane == "read")

    async def _run(self, loop: Loop, stop: asyncio.Event) -> None:
        period = loop.every
        delay = loop.not_before - time.monotonic()
        if delay > 0:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=delay)
        while not stop.is_set():
            if loop.effects and is_degraded(self._conn):
                # A8: no new external effect while the trail is degraded; pause, never exit, so
                # the loop resumes when the latch clears (the cutover's hold, an audit repair)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=min(loop.every, PAUSE_CHECK_S))
                continue
            try:
                if not await self._step(loop, stop):
                    continue
            except RECOVERABLE:
                _logger.warning("worker_failed name=%s class=recoverable", loop.name)
                period = min(period * 2, MAX_BACKOFF_S)
            except _FATAL:
                _logger.error("worker_failed name=%s class=fatal", loop.name)
                raise DaemonStop from None
            except Exception:  # noqa: BLE001 -- anything else is a safety failure: fail closed
                _logger.error("worker_failed name=%s class=safety", loop.name)
                latch_degraded(self._conn, reason="WORKER_SAFETY_FAILURE", now=self._clock())
                period = min(period * 2, MAX_BACKOFF_S)
            else:
                period = loop.every
            try:
                await asyncio.wait_for(stop.wait(), timeout=period)
            except TimeoutError:
                pass

    async def run(self, stop: asyncio.Event) -> None:
        try:
            async with asyncio.TaskGroup() as group:
                for loop in self.loops:
                    group.create_task(self._run(loop, stop))
        except* DaemonStop:
            raise DaemonStop from None


def _deliver_sending(conn: Any, engine: Engine, lease: ExecutorLease) -> None:
    """Execute every SENDING campaign with pending jobs (a send only freezes; this delivers)."""
    sending = [
        row[0]
        for row in conn.execute(
            "SELECT DISTINCT c.ref FROM campaigns c JOIN delivery_jobs j"
            " ON j.generation_id = c.current_generation_id"
            " WHERE c.lifecycle = 'SENDING' AND j.state = 'PENDING' ORDER BY c.ref"
        )
    ]
    for cmp in sending:
        if is_degraded(conn):
            break  # the previous campaign may have paused while waiting for a provider
        engine.execute(lease, cmp)


def build_workers(
    state: CommsState,
    adapters: Adapters,
    lease: ExecutorLease,
    *,
    clock: Callable[[], datetime],
    intervals: Mapping[str, float] | None = None,
    maintenance: Callable[[], Any] | None = None,
    refresh_tokens: Callable[[], Any] | None = None,
    refresh_after: float = 0.0,
    lanes: Lanes | None = None,
) -> Workers:
    every = {"deliver": 5.0, "schedule": 15.0, "bot_updates": 5.0, "webhook_inbox": 2.0,
             "retention": 86_400.0, "relay": 60.0, "token_refresh": TOKEN_REFRESH_S}  # fmt: skip
    every.update(intervals or {})
    conn = state.conn
    engine = Engine(conn, adapters.delivery, clock=clock)
    loops = [
        Loop(
            "deliver",
            lambda: _deliver_sending(conn, engine, lease),
            every["deliver"],
            True,
            "write",
        ),
        Loop(
            "schedule",
            lambda: run_due(lease, conn, engine, now=clock()),
            every["schedule"],
            True,
            "write",
        ),
    ]
    if adapters.poller is not None:
        loops.append(
            Loop("bot_updates", adapters.poller.poll_once_async, every["bot_updates"], False)
        )
    if maintenance is not None:  # the maintenance runner (A37): retention, daily; doctor wants 7
        loops.append(Loop("retention", maintenance, every["retention"], True, "exclusive"))
    if refresh_tokens is not None:  # A49 and A50: check configured accounts four times a day
        loops.append(
            Loop(
                "token_refresh",
                refresh_tokens,
                every["token_refresh"],
                True,
                "exclusive",
                not_before=refresh_after,
            )
        )
    if adapters.worker is not None:
        loops.append(
            Loop("webhook_inbox", adapters.worker.run_once, every["webhook_inbox"], False, "write")
        )
    if adapters.relay is not None:  # A48: brings home what the relay held; no external effect
        loops.append(Loop("relay", adapters.relay.run_once, every["relay"], False, "read"))
    return Workers(conn, tuple(loops), clock=clock, lanes=lanes)

"""Bot API update polling with an atomic, persisted offset (comms v0.3 Task C12; A24).

``poll_once`` reads the mode and offset, makes one ``getUpdates`` long poll with no
transaction open, then ingests each update in its own transaction together with the offset
advance past it, so an update is retained exactly once and a failure leaves both unchanged.
An update already retained is a harmless duplicate. The adapter polls or takes a webhook, never
both: a configured webhook mode, or Telegram's own 409 for an active webhook, refuses polling.

An update whose handling fails is skipped, with the offset advanced past it, so it cannot be
fetched for ever and block the queue; a database failure is never skipped. A full page is
followed at once by short polls, at most ``MAX_PAGES`` pages a step.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import sqlcipher3

from comms.core import timeutil
from comms.core.storage.db import write_tx
from comms.transports.telegram.bot.http import BotApi, BotResponse, BotTransportError

__all__ = [
    "ALLOWED_UPDATES",
    "BotPoller",
    "PollReport",
    "PollingRefused",
    "set_update_mode",
    "state",
]

ALLOWED_UPDATES = (
    "message",
    "edited_message",
    "channel_post",
    "edited_channel_post",
    "my_chat_member",
    "chat_member",
    "chat_join_request",
)
LONG_POLL_SECONDS = 25
# Telegram holds an empty getUpdates open for up to LONG_POLL_SECONDS: the read must outlast it.
POLL_READ_TIMEOUT_S = LONG_POLL_SECONDS + 10
PAGE_SIZE = 100  # getUpdates' default and largest page
MAX_PAGES = 10
_DB_ERRORS = (sqlite3.Error, sqlcipher3.dbapi2.Error)
_log = logging.getLogger(__name__)
Mode = Literal["polling", "webhook"]


class PollingRefused(Exception):
    """Polling is not this installation's update mode (A24). Fixed message."""

    def __init__(self) -> None:
        super().__init__("bot updates are delivered by webhook; polling is refused")


@dataclass(frozen=True)
class PollReport:
    outcome: Literal["ok", "unavailable", "malformed"]
    ingested: int = 0
    duplicates: int = 0
    skipped: int = 0

    def __add__(self, later: PollReport) -> PollReport:
        return PollReport(
            later.outcome,
            self.ingested + later.ingested,
            self.duplicates + later.duplicates,
            self.skipped + later.skipped,
        )


def state(conn: Any) -> tuple[Mode, int]:
    row = conn.execute("SELECT mode, next_offset FROM bot_update_offset WHERE id = 1").fetchone()
    return (row[0], int(row[1])) if row else ("polling", 0)


def set_update_mode(conn: Any, mode: str, *, now: datetime) -> None:
    if mode not in ("polling", "webhook"):
        raise ValueError("update mode is polling or webhook")
    with write_tx(conn):
        conn.execute(
            "INSERT INTO bot_update_offset (id, mode, next_offset, updated_at) VALUES (1, ?, 0, ?)"
            " ON CONFLICT (id) DO UPDATE SET mode = excluded.mode, updated_at = excluded.updated_at",
            (mode, timeutil.iso(now)),
        )


def _kind(update: Mapping[str, Any]) -> tuple[str, int | None]:
    kind = next((k for k in ALLOWED_UPDATES if isinstance(update.get(k), dict)), "unrecognised")
    chat = update[kind].get("chat") if kind != "unrecognised" else None
    chat_id = chat.get("id") if isinstance(chat, dict) else None
    return kind, chat_id if type(chat_id) is int else None


class BotPoller:
    def __init__(
        self,
        api: BotApi,
        conn: Any,
        *,
        clock: Callable[[], datetime],
        on_update: Callable[[Any, Mapping[str, Any]], None] | None = None,
    ) -> None:
        self._api, self._conn, self._clock, self._on_update = api, conn, clock, on_update

    def poll_once(self) -> PollReport:
        report, more = self._finish(self._fetch(self._begin()))
        for _ in range(MAX_PAGES - 1):
            if not more:
                break
            page, more = self._finish(self._fetch(self._begin(wait=0)))
            report += page
        return report

    async def poll_once_async(self) -> PollReport:
        """The daemon's worker step: the long poll waits in a thread, so the one event loop keeps
        serving; the offset read and every write stay on the loop's thread (one connection)."""
        params = self._begin()
        report, more = self._finish(await asyncio.to_thread(self._fetch, params))
        for _ in range(MAX_PAGES - 1):
            if not more:
                break
            params = self._begin(wait=0)
            page, more = self._finish(await asyncio.to_thread(self._fetch, params))
            report += page
        return report

    def _begin(self, *, wait: int = LONG_POLL_SECONDS) -> dict[str, Any]:
        mode, offset = state(self._conn)
        if mode != "polling":
            raise PollingRefused
        return {"offset": offset, "timeout": wait, "allowed_updates": list(ALLOWED_UPDATES)}

    def _fetch(self, params: dict[str, Any]) -> BotResponse | None:
        """The network call alone: no database access, so it may run off the loop."""
        try:
            return self._api.call("getUpdates", params, timeout=POLL_READ_TIMEOUT_S)
        except BotTransportError:
            return None

    def _finish(self, response: BotResponse | None) -> tuple[PollReport, bool]:
        """One page's report, and whether more is likely waiting."""
        updates = None if response is None else self._updates(response)
        if updates is None:
            return PollReport("unavailable"), False
        ingested = duplicates = skipped = unnamed = 0
        for update in updates:
            update_id = update.get("update_id") if isinstance(update, dict) else None
            if type(update_id) is not int or not 0 <= update_id < 2**62:
                unnamed += 1  # nothing to acknowledge it by; a later id passes it
                continue
            try:
                if self._ingest(update, update_id):
                    ingested += 1
                else:
                    duplicates += 1
            except _DB_ERRORS:
                raise  # ours, not the update's: fetch it again
            except Exception:  # noqa: BLE001 -- one bad update must not block the queue
                with write_tx(self._conn):
                    self._advance(update_id, timeutil.iso(self._clock()))
                skipped += 1
                _log.warning("BOT_UPDATE_SKIPPED")  # no provider text
        outcome: Literal["ok", "malformed"] = "malformed" if unnamed else "ok"
        report = PollReport(outcome, ingested, duplicates, skipped)
        return report, not unnamed and len(updates) >= PAGE_SIZE

    def _updates(self, response: BotResponse) -> list[Any] | None:
        envelope = response.envelope
        if envelope is not None and envelope.get("error_code") == 409:
            raise PollingRefused  # Telegram: a webhook is active
        if response.http_status != 200 or envelope is None or envelope.get("ok") is not True:
            return None
        result = envelope.get("result")
        return result if isinstance(result, list) else None

    def _ingest(self, update: Mapping[str, Any], update_id: int) -> bool:
        kind, chat_id = _kind(update)
        now = timeutil.iso(self._clock())
        with write_tx(self._conn):
            inserted = self._conn.execute(
                "INSERT INTO bot_updates (update_id, chat_id, kind, payload, received_at)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT (update_id) DO NOTHING",
                (update_id, chat_id, kind, _payload(update), now),
            ).rowcount
            if inserted and self._on_update is not None:
                self._on_update(self._conn, update)
            self._advance(update_id, now)
        return bool(inserted)

    def _advance(self, update_id: int, now: str) -> None:
        self._conn.execute(
            "INSERT INTO bot_update_offset (id, mode, next_offset, updated_at)"
            " VALUES (1, 'polling', ?, ?) ON CONFLICT (id) DO UPDATE SET"
            " next_offset = max(next_offset, excluded.next_offset), updated_at = excluded.updated_at",
            (update_id + 1, now),
        )


def _payload(update: Mapping[str, Any]) -> str:
    """Strict JSON only: the retained payloads are queried by SQLite's JSON functions."""
    return json.dumps(update, sort_keys=True, allow_nan=False)

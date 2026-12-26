"""Instagram DM reads and the messaging window (proposed A49, sections 5.1, 7; D-I8) ✅ 🧪 GI-8.

A conversation's counterpart becomes an ``igp_`` (R-IG2); a message carries no ref. Message
details are readable only for the 20 most recent messages, one call each, so they are fetched
sequentially at the Conversations API's 2 calls per second per account. The window is computed
from the counterpart's latest message: inside 24 hours a reply is allowed; the 7-day
Click-to-Direct window is not visible without webhooks, so it is treated as closed (D-I8) ℹ️.

Only the message fields Meta documents for this API are read (``id``, ``created_time``,
``from``, ``to``, ``message``), so a share, attachment or story reply without text is only
known to be ``non_text``.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, Literal

from comms.core.errors import CommsError
from comms.core.turn import provider_io
from comms.transports.instagram import store
from comms.transports.instagram.accounts import AccountRuntime
from comms.transports.instagram.classify import graph_read
from comms.transports.instagram.media import clean, provider_id

_THREAD = re.compile(r"\A[A-Za-z0-9_=-]{16,512}\Z")

__all__ = [
    "MAX_DETAILS",
    "PRIVATE_REPLY_WINDOW",
    "WINDOW",
    "Throttle",
    "conversation_id",
    "conversation_items",
    "instant",
    "message_items",
    "window_state",
]

WINDOW = timedelta(hours=24)
PRIVATE_REPLY_WINDOW = timedelta(days=7)  # Meta: one private reply, within 7 days of the comment
MAX_DETAILS = 20  # Meta: details for the 20 most recent messages only
_MESSAGE_FIELDS = "id,created_time,from,to,message"


class Throttle:
    """At most ``rate`` calls per second per account (2 for the Conversations API)."""

    def __init__(self, rate: float = 2.0, *, sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic) -> None:  # fmt: skip
        self._gap, self._sleep, self._monotonic = 1.0 / rate, sleep, monotonic
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, account: str) -> None:
        with self._lock:  # take the next slot, then wait for it without the lock
            now = self._monotonic()
            due = max(now, self._last.get(account, now - self._gap) + self._gap)
            self._last[account] = due
        if due > now:
            with provider_io():
                self._sleep(due - now)


def _participants(raw: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    block = raw.get("participants")
    data = block.get("data") if isinstance(block, dict) else None
    return [p for p in (data or []) if isinstance(p, dict)]


def _counterpart(raw: Mapping[str, Any], runtime: AccountRuntime, own: str) -> str | None:
    """The one other participant's numeric id; ``None`` for a thread that is not one person."""
    others = [
        p for p in _participants(raw)
        if str(p.get("id")) != runtime.user_id and p.get("username") != own
    ]  # fmt: skip
    if len(others) != 1:
        return None  # groups are unsupported: one counterpart
    try:
        return provider_id(others[0].get("id"))
    except CommsError:
        return None


def conversation_items(
    conn: Any, runtime: AccountRuntime, data: list[Any], own: str, *, now: datetime
) -> tuple[list[dict[str, Any]], int]:
    """The page's conversations, and how many threads could not be read and were skipped."""
    found: list[tuple[Mapping[str, Any], str]] = []
    for raw in data:
        if isinstance(raw, dict) and (ident := _counterpart(raw, runtime, own)) is not None:
            found.append((raw, ident))
    refs = store.object_refs(
        conn, runtime.account_id, "person", [ident for _raw, ident in found], now=now
    )
    items = []
    for person, (raw, ident) in zip(refs, found, strict=True):
        name = next(p.get("username") for p in _participants(raw) if str(p.get("id")) == ident)
        items.append(
            {
                "person": person,
                "updated_time": clean(raw.get("updated_time"), 32),
                "untrusted": {"username": clean(name, 64)},
            }
        )
    return items, len(data) - len(items)


def conversation_id(runtime: AccountRuntime, igsid: str, throttle: Throttle) -> str:
    """The conversation with one person (``GET /me/conversations?user_id=<IGSID>``)."""
    throttle.wait(runtime.ref)
    body = graph_read(
        lambda: runtime.api.get(
            "me", "conversations", params={"platform": "instagram", "user_id": igsid}
        )
    )
    data = body.get("data")
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        raise CommsError("NOT_FOUND")
    ident = data[0].get("id")
    if not isinstance(ident, str) or not _THREAD.match(ident):
        raise CommsError("PROVIDER_UNAVAILABLE")
    return ident


def _listing(
    runtime: AccountRuntime, conversation: str, throttle: Throttle
) -> list[tuple[str, Any]]:
    """``(message id, listed created_time)``, newest first, at most ``MAX_DETAILS``."""
    throttle.wait(runtime.ref)
    body = graph_read(lambda: runtime.api.get(conversation, params={"fields": "messages"}))
    block = body.get("messages")
    listed = block.get("data") if isinstance(block, dict) else None
    found = []
    for entry in (listed or [])[:MAX_DETAILS]:
        if not isinstance(entry, dict):
            continue
        message = entry.get("id")
        if isinstance(message, str) and _THREAD.match(message):
            found.append((message, entry.get("created_time")))
    return found


def _message(
    runtime: AccountRuntime, message: str, igsid: str, throttle: Throttle
) -> dict[str, Any]:
    throttle.wait(runtime.ref)
    detail = graph_read(_detail(runtime, message))
    raw_sender = detail.get("from")
    sender = raw_sender.get("id") if isinstance(raw_sender, dict) else None
    direction = "unknown" if sender is None else "in" if str(sender) == igsid else "out"
    text = clean(detail.get("message"), 1000)
    return {
        "at": clean(detail.get("created_time"), 32),
        "direction": direction,
        "kind": "text" if text else "non_text",
        "untrusted_text": text,
    }


def message_items(
    runtime: AccountRuntime, conversation: str, igsid: str, limit: int, throttle: Throttle
) -> list[dict[str, Any]]:
    """The ``limit`` most recent messages, newest first."""
    listed = _listing(runtime, conversation, throttle)[:limit]
    return [_message(runtime, message, igsid, throttle) for message, _at in listed]


def _detail(runtime: AccountRuntime, message: str) -> Callable[[], Any]:
    return lambda: runtime.api.get(message, params={"fields": _MESSAGE_FIELDS})


def instant(value: Any) -> datetime | None:
    """A Graph timestamp, or None."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return None
    return parsed


def window_state(
    runtime: AccountRuntime, conversation: str, igsid: str, now: datetime, throttle: Throttle
) -> Literal["open", "closed", "unknown"]:
    """Whether the counterpart wrote within 24 hours, newest message first, stopping at their
    first message or the first one 24 hours old. ``unknown`` when that cannot be told: all
    ``MAX_DETAILS`` readable messages are recent and not theirs, or a recent one names no
    sender or time."""
    listed = _listing(runtime, conversation, throttle)
    unsure = False
    for message, listed_at in listed:
        at = instant(listed_at)
        if at is not None and now - at >= WINDOW:
            break  # no need to read it
        item = _message(runtime, message, igsid, throttle)
        at = instant(item["at"])
        if at is not None and now - at >= WINDOW:
            break
        if item["direction"] == "in" and at is not None:
            return "open"
        unsure = unsure or at is None or item["direction"] != "out"
    else:
        unsure = unsure or len(listed) >= MAX_DETAILS
    return "unknown" if unsure else "closed"

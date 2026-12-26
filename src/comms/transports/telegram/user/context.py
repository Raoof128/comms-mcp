"""The MTProto context source (comms v0.3 Task C20; P §19–21; A32).

The Phase-4 read engine without its authority wrapper: the adapter's reviewed read primitives
(``fetch_history``, ``search_peer``, ``fetch_participants``, whose page ends come from
Telegram's own signal, ``_page_end``) bounded by the same §13.2 ``PageBudget`` (bytes and
32,000 codepoints) and field clamps. No policy, disclosure budget, ref store or project
snapshot is consulted here; the Part D context service owns those. Everything is
``telegram_live``; provider text sits under ``untrusted`` (A32), and an item whose text was cut
says ``truncated``. When the page budget cuts a page short, the cursor resumes at the first item
left out.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Coroutine, Mapping
from datetime import UTC, datetime
from typing import Any, Protocol

from comms.core import timeutil
from comms.core.providers.protocols import ContextPage, ContextQuery, ContextRefused
from comms.transports.telegram.args import take, text
from comms.transports.telegram.page_bounds import NAME_MAX, TEXT_MAX, PageBudget, centred, clamp
from comms.transports.telegram.peers import marked_chat_id, unmark_chat_id
from comms.transports.telegram.telegram.deadline import Deadline, WorkBudget
from comms.transports.telegram.telegram.errors import GatewayError

__all__ = ["UserContext"]

ACTOR = "telegram_user"
PROVENANCE = "telegram_live"
MAX_LIMIT = 100
MAX_AROUND = 50
READ_TIMEOUT_S = 15.0
_MARK_KIND = {"user": "user", "chat": "group", "channel": "channel"}
_REFUSAL = {"NOT_ACCESSIBLE": "NOT_AUTHORIZED", "MESSAGE_NOT_FOUND": "TARGET_NOT_FOUND"}
_PASSED_ON = frozenset({"SESSION_REVOKED", "ACCOUNT_UNAVAILABLE", "AUTH_REQUIRED"})


class ReadSession(Protocol):
    def readiness(self) -> str | None: ...

    async def fetch_history(self, peer_type: str, peer_id: int, **kw: Any) -> Any: ...

    async def search_peer(self, peer_type: str, peer_id: int, query: str, **kw: Any) -> Any: ...

    async def fetch_replies(
        self, peer_type: str, peer_id: int, topic_id: int, **kw: Any
    ) -> list[Any]: ...  # R-TG4: a message's thread

    async def fetch_participants(
        self, peer_type: str, peer_id: int, *, offset: int, limit: int, timeout: float
    ) -> tuple[list[tuple[int, str, str | None]], int | None]: ...

    async def fetch_admins(
        self, peer_type: str, peer_id: int, *, timeout: float
    ) -> list[tuple[int, str, str | None]]: ...

    async def fetch_participant(
        self, peer_type: str, peer_id: int, user_id: int, *, timeout: float
    ) -> tuple[str | None, str]: ...

    async def default_permissions(
        self, peer_type: str, peer_id: int, *, timeout: float
    ) -> dict[str, bool]: ...

    async def exported_invites(self, peer_type: str, peer_id: int, **kw: Any) -> Any: ...

    async def join_requests(self, peer_type: str, peer_id: int, **kw: Any) -> Any: ...

    async def forum_topics(self, peer_id: int, **kw: Any) -> Any: ...

    async def admin_log(self, peer_id: int, **kw: Any) -> Any: ...


Runner = Callable[[Coroutine[Any, Any, Any]], Any]


def _limit(value: object) -> bool:
    return type(value) is int and 1 <= value <= MAX_LIMIT


def _cursor(value: object) -> bool:
    return isinstance(value, str) and value.isascii() and value.isdigit() and int(value) > 0


def _span(value: object) -> bool:
    return type(value) is int and 0 <= value <= MAX_AROUND


class UserContext:
    def __init__(self, session: ReadSession, *, run: Runner, clock: Callable[[], datetime]) -> None:
        self._session, self._run, self._clock = session, run, clock

    def __repr__(self) -> str:
        return "UserContext(<redacted>)"

    def read(self, query: ContextQuery) -> ContextPage:
        if query.target.actor != ACTOR:
            raise ValueError("not a telegram_user destination")
        peer = unmark_chat_id(query.target.identity)
        kind, args = query.kind, query.args
        if kind == "recent":
            fields = take(args, {}, {"limit": _limit, "cursor": _cursor})
        elif kind == "around":
            fields = take(args, {"message_id": _cursor_int}, {"before": _span, "after": _span})
        elif kind == "thread":  # R-TG4: the replies to one message, by messages.getReplies
            fields = take(args, {"message_id": _cursor_int}, {"limit": _limit, "cursor": _cursor})
        elif kind == "search":
            fields = take(args, {"query": text(1, 256)}, {"limit": _limit, "cursor": _cursor})
        elif kind == "members":
            fields = take(args, {}, {"limit": _limit, "cursor": _cursor})
        elif kind == "admins":  # G6: the cursor is how many were already given
            fields = take(args, {}, {"cursor": _cursor})
        elif kind == "permissions":  # G6
            fields = take(args, {}, {})
        elif kind == "member":  # G6: one member's standing, by marked user id
            fields = take(args, {"user_id": _cursor}, {})
        elif kind in ("invites", "join_requests", "topics", "admin_log"):  # G6 lists
            fields = take(args, {}, {"limit": _limit, "cursor": _offset})
        elif kind == "topic":  # G6: one topic by id
            fields = take(args, {"topic_id": _cursor}, {})
        elif kind == "from":  # G6: one sender's messages in a group (a person's activity)
            fields = take(args, {"sender": _cursor}, {"limit": _limit, "cursor": _cursor})
        else:
            raise ContextRefused("PROVIDER_UNSUPPORTED")
        refused = self._session.readiness()
        if refused is not None:
            raise ContextRefused(refused if refused in _PASSED_ON else "UNAVAILABLE")
        try:
            return self._run(self._read(kind, peer, fields))  # type: ignore[no-any-return]
        except GatewayError as failed:
            raise ContextRefused(_REFUSAL.get(failed.code, "UNAVAILABLE")) from None

    async def _list(
        self, kind: str, peer: tuple[str, int], fields: Mapping[str, Any], observed: str
    ) -> ContextPage:
        """G6's lists: invites, join requests, forum topics (or one), the admin log. Each item
        still carries its provider ids; the group reads service maps them to refs."""
        limit = fields.get("limit", 50)
        raw = json.loads(fields["cursor"]) if "cursor" in fields else None
        stamp = {"source": PROVENANCE, "observed_at": observed}
        items: list[dict[str, Any]]
        after: Any
        resume: list[Any]  # resume[i] is the offset that continues after items[i]
        if kind == "invites":
            invites, after = await self._session.exported_invites(
                *peer,
                offset=(datetime.fromtimestamp(raw[0], UTC), str(raw[1])) if raw else None,
                limit=limit,
                timeout=READ_TIMEOUT_S,
            )
            items = [
                {**stamp, "link": i.link, "usage": i.usage or 0, "usage_limit": i.usage_limit,
                 "expires_at": _stamp(i.expire_date), "revoked": bool(i.revoked),
                 "primary": bool(i.permanent), "request_needed": bool(i.request_needed),
                 "requested": i.requested, "untrusted": {"title": i.title} if i.title else {}}
                for i in invites
            ]  # fmt: skip
            resume = [_position(i.date, i.link) for i in invites]
            after = [int(after[0].timestamp()), after[1]] if after else None
        elif kind == "join_requests":
            rows, after = await self._session.join_requests(
                *peer,
                offset=(datetime.fromtimestamp(raw[0], UTC), int(raw[1])) if raw else None,
                limit=limit,
                timeout=READ_TIMEOUT_S,
            )
            items = [
                {**stamp, "user_id": uid, "requested_at": _stamp(date),
                 "untrusted": {"name": clamp(name, NAME_MAX)[0]} if name else {}}
                for uid, date, name in rows
            ]  # fmt: skip
            resume = [_position(date, uid) for uid, date, _name in rows]
            after = [int(after[0].timestamp()), after[1]] if after else None
        elif kind in ("topics", "topic"):
            if peer[0] != "channel":
                return ContextPage((), PROVENANCE)  # a basic group has no topics
            ids = [int(fields["topic_id"])] if kind == "topic" else None
            topics, after = await self._session.forum_topics(
                peer[1],
                offset=(datetime.fromtimestamp(raw[0], UTC), int(raw[1]), int(raw[2]))
                if raw
                else None,
                ids=ids,
                limit=limit,
                timeout=READ_TIMEOUT_S,
            )
            items = [
                {**stamp, "topic_id": x.id, "closed": bool(x.closed), "pinned": bool(x.pinned),
                 "hidden": bool(x.hidden), "untrusted": {"name": clamp(x.title, NAME_MAX)[0]}}
                for x in topics
            ]  # fmt: skip
            # a topic read by id is one row and has no offset
            resume = [] if ids else [_position(x.date, x.top_message, x.id) for x in topics]
            after = [int(after[0].timestamp()), after[1], after[2]] if after else None
        else:  # admin_log: event kinds only, no content; a basic group has none
            if peer[0] != "channel":
                return ContextPage((), PROVENANCE)
            max_id = int(raw[0]) if raw else 0
            events = await self._session.admin_log(
                peer[1], max_id=max_id, limit=limit, timeout=READ_TIMEOUT_S
            )
            items = [
                {**stamp, "event_id": eid, "at": _stamp(date), "user_id": uid, "action": action}
                for eid, date, uid, action in events
            ]  # fmt: skip
            resume = [[eid, 0] for eid, _date, _uid, _action in events]
            after = [min(e[0] for e in events), 0] if len(events) == limit and events else None
        return _page(
            items,
            json.dumps(after) if after else None,
            [json.dumps(position) for position in resume] or None,
        )

    async def _read(
        self, kind: str, peer: tuple[str, int], fields: Mapping[str, Any]
    ) -> ContextPage:
        observed = timeutil.iso(self._clock())
        common: dict[str, Any] = {
            "client_ref": "comms",
            "deadline": Deadline(READ_TIMEOUT_S),
            "budget": WorkBudget(max_rpcs=1),
        }
        if kind in ("invites", "join_requests", "topics", "topic", "admin_log"):
            return await self._list(kind, peer, fields, observed)
        if kind == "thread":
            if peer[0] == "user":
                raise ContextRefused("PROVIDER_UNSUPPORTED")  # a private chat has no threads
            root = int(fields["message_id"])
            views = await self._session.fetch_replies(
                *peer, root, offset_id=int(fields.get("cursor", 0)), add_offset=0,
                limit=fields.get("limit", 20), min_id=0, max_id=0, **common,
            )  # fmt: skip
            # A short page is not the end (channels withhold messages), so page on until an
            # empty one; a reply right after the root leaves nothing older.
            oldest = min((view.message_id for view in views), default=0)
            older = str(oldest) if oldest > root + 1 else None
            return _messages([_message(view, observed) for view in views], older)
        if kind == "from":
            if peer[0] == "user":
                raise ContextRefused("PROVIDER_UNSUPPORTED")
            result = await self._session.search_peer(
                *peer, "", min_date=None, max_date=None,
                offset_id=int(fields.get("cursor", 0)), limit=fields.get("limit", 20),
                from_user=int(fields["sender"]), **common,
            )  # fmt: skip
            items = [_message(view, observed) for view in result.views]
            next_cursor = str(result.next_offset) if result.next_offset is not None else None
            return _messages(items, next_cursor)
        if kind == "admins":
            rows = await self._session.fetch_admins(*peer, timeout=READ_TIMEOUT_S)
            given = int(fields.get("cursor", 0))
            items = [_member(row, observed) for row in rows[given:]]
            return _page(items, None, [str(given + n) for n in range(1, len(items) + 1)])
        if kind == "member":
            user_id = int(fields["user_id"])
            role, status = await self._session.fetch_participant(
                *peer, user_id, timeout=READ_TIMEOUT_S
            )
            item = {"source": PROVENANCE, "observed_at": observed, "user_id": user_id,
                    "role": role, "status": status}  # fmt: skip
            return ContextPage((item,), PROVENANCE)
        if kind == "permissions":
            permissions = await self._session.default_permissions(*peer, timeout=READ_TIMEOUT_S)
            item = {"source": PROVENANCE, "observed_at": observed, "permissions": permissions}
            return ContextPage((item,), PROVENANCE)
        if kind == "members":
            offset = int(fields.get("cursor", 0))
            rows, more = await self._session.fetch_participants(
                *peer, offset=offset, limit=fields.get("limit", 50), timeout=READ_TIMEOUT_S
            )
            items = [_member(row, observed) for row in rows]
            # A row the adapter skipped makes this offset low, never high: a repeat, not a gap.
            resume = [str(offset + n) for n in range(1, len(items) + 1)]
            return _page(items, str(more) if more is not None else None, resume)
        if kind == "search":
            result = await self._session.search_peer(
                *peer,
                fields["query"],
                min_date=None,
                max_date=None,
                offset_id=int(fields.get("cursor", 0)),
                limit=fields.get("limit", 20),
                **common,
            )
            views, below = result.views, result.next_offset
        elif kind == "around":
            before, after = fields.get("before", 10), fields.get("after", 10)
            views, _below = await self._session.fetch_history(
                *peer,
                offset_id=fields["message_id"],
                add_offset=-(after + 1),
                max_id=0,
                limit=before + after + 1,
                **common,
            )
            below = None
        else:
            views, below = await self._session.fetch_history(
                *peer,
                offset_id=int(fields.get("cursor", 0)),
                max_id=0,
                limit=fields.get("limit", 20),
                **common,
            )
        items = [_message(view, observed) for view in views]
        if kind == "around":
            anchor = fields["message_id"]
            before_it = [i for i in items if i["message_id"] <= anchor]
            after_it = [i for i in reversed(items) if i["message_id"] > anchor]
            window, cut = centred(_budget(), before_it, after_it)
            return ContextPage(window, PROVENANCE, truncated=cut)
        return _messages(items, str(below) if below is not None else None)


def _offset(value: object) -> bool:
    """A list cursor this source made: a small JSON array (G6), held in a ``cur_`` handle."""
    if not isinstance(value, str) or len(value) > 512:
        return False
    try:
        parsed = json.loads(value)
    except ValueError:
        return False
    return isinstance(parsed, list) and 2 <= len(parsed) <= 3


def _stamp(value: datetime | None) -> str | None:
    return None if value is None else timeutil.iso(value)


def _cursor_int(value: object) -> bool:
    return type(value) is int and value > 0


def _budget() -> PageBudget:
    return PageBudget({"items": [], "provenance": PROVENANCE, "next_cursor": "9" * 64})


def _page(
    items: list[dict[str, Any]], next_cursor: str | None, resume: list[str] | None
) -> ContextPage:
    """Keep the longest prefix within the §13.2 caps. When rows are left out the cursor resumes
    after the last one kept (``resume[i]`` continues after ``items[i]``); ``None`` is a read
    with no cursor."""
    budget = _budget()
    kept = []
    for item in items:
        if not budget.take(item):
            break
        kept.append(item)
    if len(kept) < len(items) and resume and kept:
        next_cursor = resume[len(kept) - 1]
    return ContextPage(tuple(kept), PROVENANCE, next_cursor)


def _messages(items: list[dict[str, Any]], next_cursor: str | None) -> ContextPage:
    return _page(items, next_cursor, [str(item["message_id"]) for item in items])


def _position(date: datetime | None, *rest: object) -> list[Any]:
    """One list row as the offset Telegram pages from."""
    return [int(date.timestamp()) if date else 0, *rest]


def _message(view: Any, observed: str) -> dict[str, Any]:
    body, cut = clamp(view.text, TEXT_MAX)
    name, _cut = clamp(view.sender_display_name or view.post_author, NAME_MAX)
    sender = view.sender
    untrusted = {k: v for k, v in (("text", body), ("sender_name", name)) if v is not None}
    return {
        "source": PROVENANCE,
        "observed_at": observed,
        "message_id": view.message_id,
        "sent_at": view.sent_at,
        "outgoing": view.outgoing,
        "sender_kind": view.sender_kind,
        "sender_id": marked_chat_id(f"{_MARK_KIND[sender[0]]}:{sender[1]}") if sender else None,
        "reply_to_id": view.reply_to_id,
        "forum_topic": view.forum_topic,
        "has_media": view.has_media,
        "media_kind": view.media_kind,
        "edited": view.edited,
        "untrusted": untrusted,
        **({"album": True} if getattr(view, "album", False) else {}),
        **({"truncated": True} if cut else {}),
        **_media(getattr(view, "media_facts", None)),
    }


def _media(facts: Any) -> dict[str, Any]:
    """A47 (H2): the facts the engine records under the message's ``med_``; the locator is
    the message itself, so no file reference leaves the adapter."""
    if facts is None:
        return {}
    kind, mime, size = facts
    return {"media": {"kind": kind, "mime": mime, "size": size}}


def _member(row: tuple[int, str, str | None], observed: str) -> dict[str, Any]:
    user_id, role, name = row
    clamped, _cut = clamp(name, NAME_MAX)
    return {
        "source": PROVENANCE,
        "observed_at": observed,
        "user_id": user_id,
        "role": role,
        "untrusted": {"name": clamped} if clamped else {},
    }

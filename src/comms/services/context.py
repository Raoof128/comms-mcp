"""The context engine (comms v0.3 Task D8; P §19–22, §71; A32).

It reads through the per-actor context sources and returns pages whose every item carries its
``source`` and ``observed_at`` (P §21) and refs, never a provider identity: a provider message
id becomes a durable ``cmg_`` ref (D1b), the group is named by its ``grp_`` ref, and chat,
sender and update ids are dropped. Provider text is moved into ``untrusted_text`` (A32).
``search`` is held to P §71's bounds — results, groups examined, provider requests, messages
examined, elapsed time — and names the bound that stopped it; it never spans actors or accounts
unless ``across_accounts`` is set.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from types import MappingProxyType
from typing import Any

from comms.core import timeutil
from comms.core.campaigns.directory import destination_id, recipient_of_identity
from comms.core.campaigns.history import identity_history
from comms.core.errors import CommsError
from comms.core.objects import message_identity, object_ref, record_media
from comms.core.providers.capability import Capability, CapabilityState
from comms.core.providers.protocols import (
    ContextPage,
    ContextQuery,
    ContextRefused,
    ContextSource,
    ProviderTarget,
)
from comms.services.capability import STATE_CODE, CapabilityService

__all__ = ["INCLUDES", "SEARCH_BOUNDS", "ContextEngine"]

SEARCH_BOUNDS = MappingProxyType(
    {"results": 50, "groups": 10, "requests": 20, "messages": 2000, "seconds": 20.0}
)
INCLUDES = frozenset(
    {"messages", "members", "admins", "topics", "capabilities", "linked_audiences", "campaigns"}
)
_SERVED = frozenset({"messages", "members", "admins"})  # the rest arrive with D15
# P §20–21: what each transport's sources may call themselves. WhatsApp has no provider
# history (the Cloud API is not a chat-search database), so its messages are only ever the archive.
_PROVENANCE = MappingProxyType(
    {
        "telegram": frozenset({"telegram_live", "telegram_local"}),
        "whatsapp": frozenset({"whatsapp_webhook_archive"}),
    }
)
# G8: WhatsApp group facts (never its messages) are read live from the Groups API.
_WHATSAPP_LIVE_KINDS = frozenset({"members", "member", "join_requests", "invites"})
_IDENTITIES = frozenset(
    {"message_id", "sender_id", "from_id", "chat_id", "update_id", "user_id", "media_key"}
)
# A47 (H2): where a Telegram ``med_`` comes from, by the actor that read it
_MEDIA_ORIGIN = MappingProxyType(
    {"telegram_user": "telegram_message", "telegram_bot": "telegram_bot_update"}
)
_MAX_PAGE = 100


class ContextEngine:
    def __init__(
        self,
        conn: Any,
        sources: Mapping[str, ContextSource],
        *,
        clock: Callable[[], datetime],
        monotonic: Callable[[], float],
        capability: CapabilityService | None = None,
    ) -> None:
        self._conn, self._sources, self._clock = conn, dict(sources), clock
        self._monotonic, self._capability = monotonic, capability

    # -- Telegram source choice (D10; P §12, §20) ------------------------------------------

    def recent_for(
        self,
        group: str,
        targets: Mapping[str, ProviderTarget],
        *,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Live provider history when the user account can read the group, else the bot's
        locally retained updates (labelled ``telegram_local``)."""
        target = self.reader(targets, Capability.HISTORY_READ, fallback=True)
        return self.recent(group, target, limit=limit, cursor=cursor)

    def search_for(
        self,
        groups: Sequence[tuple[str, Mapping[str, ProviderTarget]]],
        query: str,
        *,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Search is provider history: the user actor only, never quietly the bot's updates."""
        chosen = [
            (group, self.reader(targets, Capability.HISTORY_SEARCH, fallback=False))
            for group, targets in groups
        ]
        return self.search(chosen, query, limit=limit)

    def summarize_source(
        self, subject: str, targets: Mapping[str, ProviderTarget]
    ) -> dict[str, Any]:
        """Which sources can serve this subject's context, and why not (P §20)."""
        sources = []
        user = targets.get("telegram_user")
        if user is not None:
            reason = None
            if "telegram_user" not in self._sources or self._capability is None:
                reason = "NOT_CONFIGURED"
            else:
                state = self._capability.state("telegram_user", user, Capability.HISTORY_READ)
                if state is not CapabilityState.AVAILABLE:
                    reason = STATE_CODE.get(state, "CAPABILITY_UNAVAILABLE")
            sources.append(("telegram_live", reason))
        if "telegram_bot" in targets:
            configured = "telegram_bot" in self._sources
            sources.append(("telegram_local", None if configured else "NOT_CONFIGURED"))
        if "whatsapp_cloud" in targets:
            configured = "whatsapp_cloud" in self._sources
            sources.append(("whatsapp_webhook_archive", None if configured else "NOT_CONFIGURED"))
        sources.append(("campaign_store", None))
        return {
            "group_ref": subject,
            "sources": [
                {"source": name, "available": reason is None, "reason": reason}
                for name, reason in sources
            ],
        }

    def reader(
        self, targets: Mapping[str, ProviderTarget], capability: Capability, *, fallback: bool
    ) -> ProviderTarget:
        """The target a read uses; the one copy of the rule (E11c). A WhatsApp group is read from
        the comms webhook archive, a local source with no provider capability (G1). A Telegram
        group: the user account when it has a source and the capability, else (with
        ``fallback``) the bot."""
        whatsapp = targets.get("whatsapp_cloud")
        if whatsapp is not None:
            if "whatsapp_cloud" not in self._sources:
                raise CommsError("NOT_CONFIGURED")
            return whatsapp
        user = targets.get("telegram_user")
        code = "NOT_CONFIGURED"
        if user is not None and "telegram_user" in self._sources and self._capability is not None:
            state = self._capability.state("telegram_user", user, capability)
            if state is CapabilityState.AVAILABLE:
                return user
            code = STATE_CODE.get(state, "CAPABILITY_UNAVAILABLE")
        bot = targets.get("telegram_bot")
        if fallback and bot is not None and "telegram_bot" in self._sources:
            return bot
        raise CommsError(code)

    # -- WhatsApp and campaign-store sources (D11; P §20) -----------------------------------

    def archive(
        self, subject: str, target: ProviderTarget, *, limit: int = 20, cursor: str | None = None
    ) -> dict[str, Any]:
        """The WhatsVault / webhook archive for one WhatsApp conversation."""
        if target.transport != "whatsapp":
            raise CommsError("INVALID_ARGUMENT")
        return self.recent(subject, target, limit=limit, cursor=cursor)

    def campaign_history(
        self, subject: str, target: ProviderTarget, *, limit: int = 20, cursor: str | None = None
    ) -> dict[str, Any]:
        """Outbound campaign records for the target's delivery identity, newest first."""
        before = None
        if cursor is not None:
            if not (isinstance(cursor, str) and cursor.isdigit() and len(cursor) <= 18):
                raise CommsError("INVALID_ARGUMENT")
            before = int(cursor)
        rows, more = identity_history(
            self._conn, target.transport, target.identity, limit=_limit(limit), before=before
        )
        observed = timeutil.iso(self._clock())
        items = [
            {**row, "source": "campaign_store", "observed_at": observed, "group_ref": subject}
            for row in rows
        ]
        return {
            "group_ref": subject,
            "source": "campaign_store",
            "items": items,
            "next_cursor": None if more is None else str(more),
        }

    def recent(
        self, group: str, target: ProviderTarget, *, limit: int = 20, cursor: str | None = None
    ) -> dict[str, Any]:
        return self._page(group, target, "recent", {"limit": _limit(limit), **_cursor(cursor)})

    def members(
        self, group: str, target: ProviderTarget, *, cursor: str | None = None
    ) -> dict[str, Any]:
        """One page of the member list; ``cursor`` is the source's own position."""
        return self._page(group, target, "members", {"limit": _MAX_PAGE, **_cursor(cursor)})

    def from_sender(
        self,
        group: str,
        target: ProviderTarget,
        sender: str,
        *,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """One sender's messages in a group (G5: a person's group activity)."""
        return self._page(
            group, target, "from", {"sender": sender, "limit": _limit(limit), **_cursor(cursor)}
        )

    def around_message(
        self,
        group: str,
        target: ProviderTarget,
        message_id: int | str,
        *,
        before: int = 10,
        after: int = 10,
    ) -> dict[str, Any]:
        """The window around one message; ``truncated`` says its far ends were left out."""
        args = {"message_id": message_id, "before": before, "after": after}
        page = self._read(target, "around", args)
        return {**self._shaped(group, target, page), "truncated": page.truncated}

    def thread(
        self,
        group: str,
        target: ProviderTarget,
        message_id: int | str,
        *,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        args = {"message_id": message_id, "limit": _limit(limit), **_cursor(cursor)}
        return self._page(group, target, "thread", args)

    def get(
        self,
        group: str,
        target: ProviderTarget,
        *,
        include: Sequence[str] = ("messages",),
        message_limit: int = 20,
    ) -> dict[str, Any]:
        wanted = set(include)
        if not wanted or not wanted <= INCLUDES:
            raise CommsError("INVALID_ARGUMENT")
        if not wanted <= _SERVED:
            raise CommsError("PROVIDER_UNSUPPORTED")
        result: dict[str, Any] = {"group_ref": group}
        parts = {
            "messages": lambda: self.recent(group, target, limit=message_limit),
            "members": lambda: self.members(group, target),
            # G6: read as admins, not derived from a member page the bot cannot produce
            "admins": lambda: self.admins(group, target),
        }
        for part in ("messages", "members", "admins"):
            if part not in wanted:
                continue
            try:
                result[part] = parts[part]()
            except CommsError as refused:
                # a part this source cannot serve at all is left out when another part is
                # served (G6: the bot has no member list); any other failure refuses the read
                if refused.code != "PROVIDER_UNSUPPORTED" or len(wanted) == 1:
                    raise
        if set(result) == {"group_ref"}:
            raise CommsError("PROVIDER_UNSUPPORTED")
        return result

    def admins(
        self, group: str, target: ProviderTarget, *, cursor: str | None = None
    ) -> dict[str, Any]:
        """Administrators only, whatever the source returns (a role, never message text)."""
        page = self._page(group, target, "admins", _cursor(cursor))
        items = [
            {k: v for k, v in i.items() if k != "untrusted_text"}
            for i in page["items"]
            if i.get("role") in ("creator", "admin")
        ]
        return {**page, "items": items}

    def read(self, target: ProviderTarget, kind: str, args: Mapping[str, Any]) -> ContextPage:
        """One raw provider read of any kind, provenance-checked, for the group reads service
        (G6); it maps every identity to a ref before anything leaves."""
        return self._read(target, kind, args)

    def search(
        self,
        groups: Sequence[tuple[str, ProviderTarget]],
        query: str,
        *,
        limit: int = 20,
        across_accounts: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(query, str) or not query.strip() or len(query) > 256:
            raise CommsError("INVALID_ARGUMENT")
        if type(limit) is not int or not 1 <= limit <= SEARCH_BOUNDS["results"]:
            raise CommsError("INVALID_ARGUMENT")
        if not groups or len(groups) > SEARCH_BOUNDS["groups"]:
            raise CommsError("INVALID_ARGUMENT")
        if not across_accounts and len({(t.transport, t.actor) for _g, t in groups}) > 1:
            raise CommsError("INVALID_ARGUMENT")  # P §71: never implicitly across accounts
        started = self._monotonic()
        items: list[dict[str, Any]] = []
        requests = examined = 0
        stopped_by = None
        for group, target in groups:
            cursor = None
            while stopped_by is None:
                if requests >= SEARCH_BOUNDS["requests"]:
                    stopped_by = "requests"
                elif self._monotonic() - started >= SEARCH_BOUNDS["seconds"]:
                    stopped_by = "seconds"
                elif examined >= SEARCH_BOUNDS["messages"]:
                    stopped_by = "messages"
                if stopped_by is not None:
                    break
                args = {
                    "query": query,
                    "limit": min(_MAX_PAGE, limit - len(items)),
                    **_cursor(cursor),
                }
                page = self._read(target, "search", args)
                requests += 1
                examined += len(page.items)
                items += [self._item(group, target, item) for item in page.items]
                if len(items) >= limit:
                    items, stopped_by = items[:limit], "results"
                cursor = page.next_cursor
                if cursor is None:
                    break
            if stopped_by is not None:
                break
        return {
            "items": items,
            "stopped_by": stopped_by,
            "requests": requests,
            "groups": len(groups),
        }

    # -- shared ---------------------------------------------------------------------------

    def _page(
        self, group: str, target: ProviderTarget, kind: str, args: Mapping[str, Any]
    ) -> dict[str, Any]:
        return self._shaped(group, target, self._read(target, kind, args))

    def _shaped(self, group: str, target: ProviderTarget, page: ContextPage) -> dict[str, Any]:
        return {
            "group_ref": group,
            "source": page.provenance,
            "items": [self._item(group, target, item) for item in page.items],
            "next_cursor": page.next_cursor,
        }

    def _read(self, target: ProviderTarget, kind: str, args: Mapping[str, Any]) -> ContextPage:
        source = self._sources.get(target.actor)
        if source is None:
            raise CommsError("NOT_CONFIGURED")
        try:
            page = source.read(ContextQuery(target, kind, dict(args)))
        except ContextRefused as refused:
            raise CommsError(_REFUSALS.get(refused.code, "PROVIDER_UNAVAILABLE")) from None
        except ValueError:
            raise CommsError("INVALID_ARGUMENT") from None
        allowed = _PROVENANCE.get(target.transport, frozenset())
        if target.transport == "whatsapp" and kind in _WHATSAPP_LIVE_KINDS:
            allowed = frozenset({"whatsapp_live"})
        if page.provenance not in allowed or any(
            item.get("source") != page.provenance for item in page.items
        ):
            raise CommsError("PROVIDER_UNAVAILABLE")  # a mislabelled source fails closed
        return page

    def _item(self, group: str, target: ProviderTarget, item: Mapping[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in item.items()
               if k not in _IDENTITIES and k not in ("untrusted", "media")}  # fmt: skip
        reply = out.pop("reply_to_id", None)
        untrusted = dict(item.get("untrusted") or {})
        out["untrusted_text"] = untrusted.pop("text", None)
        out["untrusted"] = untrusted
        out["group_ref"] = group
        if item.get("user_id") is not None:  # G8: a person by ref, when in the directory
            out["recipient"] = recipient_of_identity(
                self._conn, target.transport, str(item["user_id"])
            )
        if item.get("message_id") is not None:
            out["message_ref"] = self._message_ref(target, item["message_id"])
            media = self._media(target, item)
            if media is not None:
                out["media_ref"] = media
        if reply is not None:  # the message it answers, by ref as any other (R-CAT1)
            out["reply_to_ref"] = self._message_ref(target, reply)
        return out

    def _message_ref(self, target: ProviderTarget, message_id: Any) -> str:
        return object_ref(
            self._conn, "message", target.transport, target.actor,
            destination_id(self._conn, target.destination_ref),
            message_identity(target.identity, message_id), now=self._clock(),
        )  # fmt: skip

    def _media(self, target: ProviderTarget, item: Mapping[str, Any]) -> str | None:
        """A47 (H2): a Telegram photo's or document's ``med_``. The user account's identity is
        the message's locator (its file reference is fetched again whenever it is used); the
        bot's is the ``file_unique_id``, since one file has several ``file_id``s (Gf4)."""
        facts, origin = item.get("media"), _MEDIA_ORIGIN.get(target.actor)
        if not isinstance(facts, Mapping) or origin is None or target.transport != "telegram":
            return None
        if target.actor == "telegram_bot":
            key = item.get("media_key")
        else:
            key = message_identity(target.identity, item["message_id"])
        kind, mime, size = facts.get("kind"), facts.get("mime"), facts.get("size")
        if (
            not isinstance(key, str)
            or not key
            or not isinstance(kind, str)
            or not isinstance(mime, str)
        ):
            return None
        now = self._clock()
        ref = object_ref(self._conn, "media", "telegram", target.actor,
                         destination_id(self._conn, target.destination_ref), key, now=now)  # fmt: skip
        record_media(self._conn, ref, kind, mime, size if type(size) is int else None, origin,
                     now=now)  # fmt: skip
        return ref


# A source's refusal code → the service error (P §54).
_REFUSALS = MappingProxyType(
    {
        "PROVIDER_UNSUPPORTED": "PROVIDER_UNSUPPORTED",
        "NOT_AUTHORIZED": "NOT_AUTHORIZED",
        "TARGET_NOT_FOUND": "NOT_FOUND",
        "SESSION_REVOKED": "ACCOUNT_INELIGIBLE",
        "ACCOUNT_UNAVAILABLE": "ACCOUNT_INELIGIBLE",
        "AUTH_REQUIRED": "NOT_CONFIGURED",
        "NOT_CONFIGURED": "NOT_CONFIGURED",
    }
)


def _limit(value: object) -> int:
    if type(value) is not int or not 1 <= value <= _MAX_PAGE:
        raise CommsError("INVALID_ARGUMENT")
    return value


def _cursor(cursor: str | None) -> dict[str, str]:
    return {"cursor": cursor} if cursor is not None else {}

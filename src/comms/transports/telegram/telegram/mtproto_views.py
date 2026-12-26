"""Neutral views of Telegram's answers: dialogs, messages, media facts, updates and page ends.

Part of the adapter package that may import Telethon. No Telethon object leaves it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from telethon import utils
from telethon.tl import types

from comms.core.providers.protocols import ProviderResult
from comms.transports.telegram.telegram.errors import GatewayError
from comms.transports.telegram.telegram.updates_view import NeutralUpdate


def identity_of(peer: Any) -> tuple[str, int]:
    """Canonical ``(type, id)`` for a Telethon Peer/User/Chat/Channel."""
    if isinstance(peer, types.PeerUser | types.User):
        return "user", int(getattr(peer, "user_id", None) or peer.id)
    if isinstance(peer, types.PeerChat | types.Chat | types.ChatForbidden):
        return "chat", int(getattr(peer, "chat_id", None) or peer.id)
    if isinstance(peer, types.PeerChannel | types.Channel | types.ChannelForbidden):
        return "channel", int(getattr(peer, "channel_id", None) or peer.id)
    raise GatewayError("NOT_ACCESSIBLE")


class _OneUpdate:
    """One raw update in the shape ``neutral_updates`` reads (an ``Updates`` container)."""

    def __init__(self, update: Any) -> None:
        self.updates = (update,)


def _marked(peer: Any) -> str | None:
    try:
        return str(utils.get_peer_id(peer))
    except (TypeError, ValueError):
        return None


def neutral_updates(raw: Any) -> list[NeutralUpdate]:
    """The updates a consumer acts on (C21): ``updateMessageID`` and new messages, in order.
    Everything else (typing, read receipts, a send's own short result) is not an event."""
    found = []
    for update in getattr(raw, "updates", None) or ():
        if isinstance(update, types.UpdateMessageID):
            found.append(
                NeutralUpdate("message_id", message_id=update.id, random_id=update.random_id)
            )
        elif isinstance(update, types.UpdateNewMessage | types.UpdateNewChannelMessage):
            message = update.message
            if not isinstance(message, types.Message) or message.peer_id is None:
                continue
            sender = getattr(message, "from_id", None)
            payload = {
                "text": message.message,
                "sender_id": _marked(sender) if sender is not None else None,
                "sent_at": _iso(message.date),
            }
            found.append(
                NeutralUpdate("message", _marked(message.peer_id), message.id, None, payload)
            )
    return found


@dataclass(frozen=True)
class DialogView:
    peer_type: str
    peer_id: int
    chat_type: str
    display_name: str
    username: str | None
    unread_count: int
    is_archived: bool
    is_muted: bool
    last_message_at: str | None
    read_outbox_max_id: int
    top_message_id: int
    is_forum: bool = False

    @property
    def identity(self) -> str:
        return f"{self.peer_type}:{self.peer_id}"


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _chat_type(entity: Any) -> str:
    if isinstance(entity, types.User):
        return "private"
    if isinstance(entity, types.Chat | types.ChatForbidden):
        return "group"
    if isinstance(entity, types.Channel) and entity.megagroup:
        return "supergroup"
    return "channel"


def _display_name(entity: Any) -> str:
    if isinstance(entity, types.User):
        if entity.deleted:
            return "Deleted Account"
        name = " ".join(part for part in (entity.first_name, entity.last_name) if part)
        return name or "(no name)"
    return getattr(entity, "title", None) or "(no title)"


def _views(result: Any) -> list[DialogView]:
    entities: dict[tuple[str, int], Any] = {}
    for entity in [*result.users, *result.chats]:
        entities[identity_of(entity)] = entity
    tops = {(identity_of(m.peer_id), m.id): m for m in result.messages}
    views: list[DialogView] = []
    for dialog in result.dialogs:
        if not isinstance(dialog, types.Dialog):
            continue  # folder entries are not chats
        key = identity_of(dialog.peer)
        entity = entities.get(key)
        if entity is None:
            continue
        top = tops.get((key, dialog.top_message))
        mute_until = getattr(dialog.notify_settings, "mute_until", None)
        views.append(
            DialogView(
                peer_type=key[0],
                peer_id=key[1],
                chat_type=_chat_type(entity),
                display_name=_display_name(entity),
                username=getattr(entity, "username", None),
                unread_count=int(dialog.unread_count or 0),
                is_archived=dialog.folder_id == 1,
                is_muted=bool(mute_until and mute_until > datetime.now(UTC)),
                last_message_at=_iso(getattr(top, "date", None)),
                read_outbox_max_id=int(dialog.read_outbox_max_id or 0),
                top_message_id=int(dialog.top_message or 0),
                is_forum=bool(getattr(entity, "forum", False)),
            )
        )
    return views


@dataclass(frozen=True)
class MessageView:
    message_id: int
    sent_at: str
    outgoing: bool
    text: str | None
    sender_kind: str
    sender: tuple[str, int] | None
    sender_display_name: str | None
    post_author: str | None
    forum_topic: bool
    reply_to_id: int | None
    has_media: bool
    media_kind: str | None
    edited: bool
    # Topic classification for get_context (design §4.1). Never exposed: the
    # contract carries only forum_topic, and raw topic ids must not leave.
    reply_to_top_id: int | None = None
    topic_root: bool = False
    # A47 (H2): ``(kind, mime, size)`` of a photo or a document, the facts its ``med_`` records
    media_facts: tuple[str, str, int | None] | None = None
    album: bool = False  # one of several files sent together (Telegram's grouped_id)


def _photo_bytes(size: Any) -> int | None:
    if isinstance(size, types.PhotoSizeProgressive):
        return max(size.sizes) if size.sizes else None
    if isinstance(size, types.PhotoCachedSize):
        return len(size.bytes)
    return int(size.size) if isinstance(size, types.PhotoSize) else None


def _media_facts(media: Any) -> tuple[str, str, int | None] | None:
    """A photo (always a JPEG; its largest size, the one ``utils.get_input_location`` picks) or
    any document, with its declared MIME type; anything else has no ``med_`` (A47)."""
    if isinstance(media, types.MessageMediaPhoto) and isinstance(media.photo, types.Photo):
        full = [s for s in media.photo.sizes if _photo_bytes(s) is not None]
        if not full:
            return None
        largest = max(full, key=lambda s: s.w * s.h)
        return "photo", "image/jpeg", _photo_bytes(largest)
    if isinstance(media, types.MessageMediaDocument) and isinstance(media.document, types.Document):
        mime = media.document.mime_type if 3 <= len(media.document.mime_type or "") <= 128 else None
        return "document", mime or "application/octet-stream", int(media.document.size)
    return None


def _uploaded_media(identity: str, kind: str) -> Any:
    """A47 (H5): an uploaded file's ``InputMedia`` from its stored ref, or a refusal."""
    parts = identity.split(":")
    numbers = len(parts) == 5 and all(p.lstrip("-").isdigit() for p in parts[2:4])
    if not numbers:
        return ProviderResult("FAILED", "NOT_FOUND")
    _tag, held_kind, file_id, access_hash, reference = parts
    if held_kind != kind:
        return ProviderResult("FAILED", "INVALID_ARGUMENT")  # a file never changes kind (Gf5)
    try:
        ref = bytes.fromhex(reference)
    except ValueError:
        return ProviderResult("FAILED", "NOT_FOUND")
    if kind == "photo":
        return types.InputMediaPhoto(types.InputPhoto(int(file_id), int(access_hash), ref))
    return types.InputMediaDocument(types.InputDocument(int(file_id), int(access_hash), ref))


def _media_kind(media: Any) -> str | None:
    if media is None or isinstance(media, types.MessageMediaEmpty):
        return None
    return type(media).__name__.removeprefix("MessageMedia").lower() or "unknown"


def _sender(
    message: Any, chat: tuple[str, int], entities: dict[tuple[str, int], Any]
) -> tuple[str, tuple[str, int] | None]:
    if isinstance(message, types.MessageService):
        return "service", None
    from_peer = getattr(message, "from_id", None)
    if from_peer is None:
        if chat[0] == "user":
            return "user", (None if message.out else chat)
        if chat[0] == "channel" and not getattr(entities.get(chat), "megagroup", False):
            return "channel", chat
        return "unknown", None
    try:
        identity = identity_of(from_peer)
    except GatewayError:
        return "unknown", None
    if identity == chat and chat[0] == "channel":
        if getattr(entities.get(chat), "megagroup", False):
            return "anonymous_admin", None
        return "channel", chat
    return identity[0], identity


def _message_view(
    message: Any, chat: tuple[str, int], entities: dict[tuple[str, int], Any]
) -> MessageView:
    kind, sender = _sender(message, chat, entities)
    service = isinstance(message, types.MessageService)
    reply = getattr(message, "reply_to", None)
    reply_to_id = None
    reply_to_top_id = None
    forum_topic = False
    if isinstance(reply, types.MessageReplyHeader):
        forum_topic = bool(reply.forum_topic)
        if reply.reply_to_peer_id is None and reply.reply_to_msg_id:
            reply_to_id = int(reply.reply_to_msg_id)
        if reply.reply_to_top_id:
            reply_to_top_id = int(reply.reply_to_top_id)
    topic_root = service and isinstance(
        getattr(message, "action", None), types.MessageActionTopicCreate
    )
    media_kind = None if service else _media_kind(getattr(message, "media", None))
    entity = entities.get(sender) if sender is not None else None
    return MessageView(
        message_id=int(message.id),
        sent_at=_iso(message.date) or "1970-01-01T00:00:00Z",
        outgoing=bool(message.out),
        text=None if service else (message.message or None),
        sender_kind=kind,
        sender=sender,
        sender_display_name=_display_name(entity) if entity is not None else None,
        post_author=getattr(message, "post_author", None),
        forum_topic=forum_topic,
        reply_to_id=reply_to_id,
        has_media=media_kind is not None,
        media_kind=media_kind,
        edited=bool(getattr(message, "edit_date", None)) and not bool(message.edit_hide),
        reply_to_top_id=reply_to_top_id,
        topic_root=topic_root,
        media_facts=None if service else _media_facts(getattr(message, "media", None)),
        album=getattr(message, "grouped_id", None) is not None,
    )


@dataclass(frozen=True)
class SearchPage:
    """One per-peer search page: views plus Telegram's own completeness signals."""

    views: list[MessageView]
    exhausted: bool
    inexact: bool
    next_offset: int | None
    examined: int = 0  # entries Telegram returned, before dropping deleted or foreign ones


def _page_end(result: Any, limit: int, chat: tuple[str, int]) -> tuple[int | None, bool]:
    """``(next offset, or None on the last page; whether another chat's entry appeared)``.

    One copy of the stop rule, for history and search alike. A short page is
    *not* the end: Telethon 1.45.0 (``client/messages.py:213-225``) documents
    that channels withhold messages, so it stops only on an empty page, a
    non-slice ``messages.Messages`` (everything), or a highest id within the
    limit (ids start at 1). The offset comes from this chat's own entries
    only, so a foreign entry can never steer it past hits.
    """
    raw = list(result.messages)
    foreign = any(getattr(m, "peer_id", None) is not None and not _belongs(m, chat) for m in raw)
    own = [int(m.id) for m in raw if getattr(m, "peer_id", None) is None or _belongs(m, chat)]
    last = not own or isinstance(result, types.messages.Messages) or max(own) <= limit
    return (None if last else min(own)), foreign


def _belongs(message: Any, chat: tuple[str, int]) -> bool:
    try:
        return identity_of(message.peer_id) == chat
    except GatewayError:
        return False

"""Pure builders for the user account's administrative requests, and the rights they read.

Part of the adapter package that may import Telethon. A builder makes one request; only
``telethon_adapter`` sends it, once and only when the operation's allowlist names it.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from telethon import utils
from telethon.tl import functions, types

from comms.core.providers.capability import Capability
from comms.core.providers.protocols import ProviderResult
from comms.transports.telegram.admin_profiles import MTPROTO_RIGHT, PROFILES
from comms.transports.telegram.telegram.errors import GatewayError
from comms.transports.telegram.telegram.mtproto_refusals import _PeerMissing
from comms.transports.telegram.telegram.rights import SelfRights

if TYPE_CHECKING:
    from comms.transports.telegram.telegram.telethon_adapter import TelethonSession

_ALL_ADMIN_RIGHTS = frozenset(
    name for name in inspect.signature(types.ChatAdminRights.__init__).parameters if name != "self"
)


def _flags(tl: Any) -> frozenset[str]:
    """The true boolean flags of a rights object (``ChatAdminRights``/``ChatBannedRights``)."""
    if tl is None:
        return frozenset()
    return frozenset(k for k, v in tl.to_dict().items() if v is True)


def _channel_rights(result: Any, channel_id: int, chats: list[Any]) -> SelfRights:
    channel = next((c for c in chats if getattr(c, "id", None) == channel_id), None)
    if not isinstance(channel, types.Channel):
        raise GatewayError("NOT_ACCESSIBLE")
    kind: Any = "megagroup" if channel.megagroup else "broadcast"
    forum = bool(channel.forum)
    defaults = _flags(channel.default_banned_rights)
    part = result.participant
    if isinstance(part, types.ChannelParticipantCreator):
        return SelfRights(kind, "creator", _ALL_ADMIN_RIGHTS, frozenset(), forum)
    if isinstance(part, types.ChannelParticipantAdmin):
        return SelfRights(kind, "admin", _flags(part.admin_rights), frozenset(), forum)
    if isinstance(part, types.ChannelParticipantBanned):
        own = _flags(part.banned_rights)
        status: Any = "banned" if "view_messages" in own else "restricted"
        return SelfRights(kind, status, frozenset(), own | defaults, forum)
    if isinstance(part, types.ChannelParticipantLeft):
        return SelfRights(kind, "left", frozenset(), frozenset(), forum)
    return SelfRights(kind, "member", frozenset(), defaults, forum)


def _chat_rights(result: Any, chat_id: int) -> SelfRights:
    chat = next((c for c in result.chats if getattr(c, "id", None) == chat_id), None)
    if isinstance(chat, types.ChatForbidden):
        return SelfRights("chat", "banned")
    if not isinstance(chat, types.Chat):
        raise GatewayError("NOT_ACCESSIBLE")
    if chat.left or chat.deactivated:
        return SelfRights("chat", "left")
    if chat.creator:
        return SelfRights("chat", "creator", _ALL_ADMIN_RIGHTS)
    if chat.admin_rights is not None:
        return SelfRights("chat", "admin", _flags(chat.admin_rights))
    return SelfRights("chat", "member", frozenset(), _flags(chat.default_banned_rights))


# P §26 permission names → the MTProto ChatBannedRights flags they lift (restrict is exact:
# a permission not named is allowed).
_BANNED_FOR_PERMISSION: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "can_send_messages": ("send_messages", "send_plain"),
        "can_send_audios": ("send_audios",),
        "can_send_documents": ("send_docs",),
        "can_send_photos": ("send_photos",),
        "can_send_videos": ("send_videos",),
        "can_send_video_notes": ("send_roundvideos",),
        "can_send_voice_notes": ("send_voices",),
        "can_send_polls": ("send_polls",),
        "can_send_other_messages": ("send_stickers", "send_gifs", "send_games", "send_inline"),
        "can_add_web_page_previews": ("embed_links",),
        "can_change_info": ("change_info",),
        "can_invite_users": ("invite_users",),
        "can_pin_messages": ("pin_messages",),
        "can_manage_topics": ("manage_topics",),
    }
)


def _until(spec: Mapping[str, Any]) -> datetime | None:
    until = spec.get("until_date")
    return datetime.fromtimestamp(until, UTC) if until else None


def _add(session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]) -> Any:
    if peer_type == "channel":
        channel = session._admin_channel(peer_id)
        return functions.channels.InviteToChannelRequest(
            channel, [session._admin_user(spec["user_id"])]
        )
    return functions.messages.AddChatUserRequest(
        peer_id, session._admin_user(spec["user_id"]), fwd_limit=0
    )


def _ban(session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]) -> Any:
    if peer_type == "channel":
        channel = session._admin_channel(peer_id)
        user = session._admin_user(spec["user_id"])
        rights = types.ChatBannedRights(until_date=_until(spec), view_messages=True)
        return functions.channels.EditBannedRequest(channel, user, rights)
    return functions.messages.DeleteChatUserRequest(peer_id, session._admin_user(spec["user_id"]))


def _unban(session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]) -> Any:
    if peer_type != "channel":
        session._admin_user(spec["user_id"])
        return ProviderResult(
            "SUCCEEDED", None, detail={"no_op": True}
        )  # basic groups: no ban list
    channel = session._admin_channel(peer_id)
    user = session._admin_user(spec["user_id"])
    return functions.channels.EditBannedRequest(
        channel, user, types.ChatBannedRights(until_date=None)
    )


def _restrict(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    if peer_type != "channel":
        return ProviderResult("FAILED", "UNAVAILABLE")  # basic groups have no per-member rights
    channel = session._admin_channel(peer_id)
    user = session._admin_user(spec["user_id"])
    return functions.channels.EditBannedRequest(
        channel, user, _banned(spec["permissions"], _until(spec))
    )


def _admin_rights(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    granted = {MTPROTO_RIGHT[r]: v for r, v in spec["rights"].items()}
    if peer_type == "channel":
        channel = session._admin_channel(peer_id)
        user = session._admin_user(spec["user_id"])
        return functions.channels.EditAdminRequest(
            channel, user, types.ChatAdminRights(**granted), ""
        )
    user = session._admin_user(spec["user_id"])
    if not any(granted.values()):
        return functions.messages.EditChatAdminRequest(peer_id, user, False)
    if spec["rights"] != PROFILES["full_admin"]:
        return ProviderResult("FAILED", "RIGHTS_NOT_EXPRESSIBLE")  # basic admins are all-or-nothing
    return functions.messages.EditChatAdminRequest(peer_id, user, True)


def _banned(permissions: Mapping[str, bool], until: datetime | None = None) -> Any:
    flags = {
        flag: True
        for permission, allowed in permissions.items()
        if not allowed
        for flag in _BANNED_FOR_PERMISSION[permission]
    }
    return types.ChatBannedRights(until_date=until, **flags)


def _title(session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]) -> Any:
    if peer_type == "channel":
        return functions.channels.EditTitleRequest(session._admin_channel(peer_id), spec["title"])
    return functions.messages.EditChatTitleRequest(peer_id, spec["title"])


def _about(session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]) -> Any:
    return functions.messages.EditChatAboutRequest(
        session._admin_peer(peer_type, peer_id), spec["description"]
    )


def _default_rights(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    # What is not named is turned off, as the Bot API reads it: never a right for everyone that
    # the caller did not ask for (R-TG5).
    exact = {**dict.fromkeys(_BANNED_FOR_PERMISSION, False), **spec["permissions"]}
    return functions.messages.EditChatDefaultBannedRightsRequest(
        session._admin_peer(peer_type, peer_id), _banned(exact)
    )


def _invite_args(spec: Mapping[str, Any]) -> dict[str, Any]:
    expire = spec.get("expire_date")
    return {
        "request_needed": spec.get("creates_join_request"),
        "expire_date": datetime.fromtimestamp(expire, UTC) if expire else None,
        "usage_limit": spec.get("member_limit"),
        "title": spec.get("name"),
    }


def _invite_create(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    peer = session._admin_peer(peer_type, peer_id)
    return functions.messages.ExportChatInviteRequest(peer, **_invite_args(spec))


def _invite_reset(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    """A new primary link that revokes the old (G6), as the Bot API's exportChatInviteLink."""
    peer = session._admin_peer(peer_type, peer_id)
    return functions.messages.ExportChatInviteRequest(peer, legacy_revoke_permanent=True)


def _member_peer(session: TelethonSession, user_id: int) -> Any:
    try:
        return session.input_peer("user", user_id)
    except GatewayError:
        raise _PeerMissing("TARGET_NOT_FOUND") from None


def _member_tag(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    """A regular member's tag (A46); an empty tag clears it."""
    return functions.messages.EditChatParticipantRankRequest(
        peer=session._admin_peer(peer_type, peer_id),
        participant=_member_peer(session, spec["user_id"]),
        rank=spec["tag"],
    )


def _reaction_remove(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    return functions.messages.DeleteParticipantReactionRequest(
        peer=session._admin_peer(peer_type, peer_id),
        msg_id=spec["message_id"],
        participant=_member_peer(session, spec["user_id"]),
    )


def _reactions_clear(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    return functions.messages.DeleteParticipantReactionsRequest(
        peer=session._admin_peer(peer_type, peer_id),
        participant=_member_peer(session, spec["user_id"]),
    )


def _chat_photo(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    photo = types.InputChatUploadedPhoto(file=spec["uploaded"])
    if peer_type == "channel":
        return functions.channels.EditPhotoRequest(session._admin_channel(peer_id), photo)
    return functions.messages.EditChatPhotoRequest(peer_id, photo)


def _invite_edit(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    peer = session._admin_peer(peer_type, peer_id)
    return functions.messages.EditExportedChatInviteRequest(
        peer, spec["invite_link"], **_invite_args(spec)
    )


def _invite_revoke(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    peer = session._admin_peer(peer_type, peer_id)
    return functions.messages.EditExportedChatInviteRequest(peer, spec["invite_link"], revoked=True)


def _join(approved: bool) -> Callable[..., Any]:
    def build(
        session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
    ) -> Any:
        peer = session._admin_peer(peer_type, peer_id)
        user = session._admin_user(spec["user_id"])
        return functions.messages.HideChatJoinRequestRequest(peer, user, approved=approved)

    return build


def _emoji_id(spec: Mapping[str, Any]) -> int | None:
    emoji = spec.get("icon_custom_emoji_id")
    return int(emoji) if emoji else None


def _topic_create(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    return functions.messages.CreateForumTopicRequest(
        session._admin_peer(peer_type, peer_id),
        spec["name"],
        icon_color=spec.get("icon_color"),
        icon_emoji_id=_emoji_id(spec),
    )


def _topic_state(closed: bool | None) -> Callable[..., Any]:
    def build(
        session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
    ) -> Any:
        return functions.messages.EditForumTopicRequest(
            session._admin_peer(peer_type, peer_id),
            spec["message_thread_id"],
            title=spec.get("name"),
            icon_emoji_id=_emoji_id(spec),
            closed=closed,
        )

    return build


def _group_create(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    broadcast = spec["kind"] == "broadcast"
    return functions.channels.CreateChannelRequest(
        spec["title"],
        spec.get("about", ""),
        broadcast=True if broadcast else None,
        megagroup=None if broadcast else True,
        forum=True if spec.get("forum") else None,
    )


def _group_delete(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    if peer_type == "channel":
        return functions.channels.DeleteChannelRequest(session._admin_channel(peer_id))
    return functions.messages.DeleteChatRequest(peer_id)


def _group_migrate(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    if peer_type != "chat":
        return ProviderResult("FAILED", "UNAVAILABLE")  # already a supergroup or channel
    return functions.messages.MigrateChatRequest(peer_id)


_ENTITIES: Mapping[str, Any] = MappingProxyType(
    {
        "bold": types.MessageEntityBold,
        "italic": types.MessageEntityItalic,
        "underline": types.MessageEntityUnderline,
        "strikethrough": types.MessageEntityStrike,
        "spoiler": types.MessageEntitySpoiler,
        "code": types.MessageEntityCode,
        "pre": lambda offset, length: types.MessageEntityPre(offset, length, language=""),
        "blockquote": types.MessageEntityBlockquote,
    }
)


def _entities(options: Mapping[str, Any]) -> list[Any] | None:
    """``message_args.formatted``'s entities as MTProto's; None when there are none."""
    return [
        types.MessageEntityTextUrl(e["offset"], e["length"], e["url"])
        if e["type"] == "text_link"
        else _ENTITIES[e["type"]](e["offset"], e["length"])
        for e in options.get("entities") or ()
    ] or None


def _replied(reply_to: int | None, topic: int | None) -> Any:
    """What a message answers: a topic is written to by replying to it, and a reply inside one
    names both (core.telegram.org/constructor/inputReplyToMessage)."""
    if reply_to is None:
        return None if topic is None else types.InputReplyToMessage(reply_to_msg_id=topic)
    return types.InputReplyToMessage(
        reply_to_msg_id=reply_to, top_msg_id=None if topic == reply_to else topic
    )


def _message_edit(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    peer = session._admin_peer(peer_type, peer_id)
    options = spec.get("options") or {}
    return functions.messages.EditMessageRequest(
        peer, spec["message_id"], message=spec["text"], entities=_entities(options),
        no_webpage=options.get("no_webpage"),
    )  # fmt: skip


def _message_delete(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    if peer_type == "channel":  # always for everyone in a supergroup or channel
        channel = session._admin_channel(peer_id)
        return functions.channels.DeleteMessagesRequest(channel, [spec["message_id"]])
    return functions.messages.DeleteMessagesRequest([spec["message_id"]], revoke=spec["revoke"])


def _message_pin(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    peer = session._admin_peer(peer_type, peer_id)
    return functions.messages.UpdatePinnedMessageRequest(
        peer, spec["message_id"], unpin=True if not spec["pinned"] else None
    )


def _mark_read(
    session: TelethonSession, peer_type: str, peer_id: int, spec: Mapping[str, Any]
) -> Any:
    """A47: ``messages.readHistory`` on a person's peer, up to one message."""
    try:
        peer = session.input_peer("user", peer_id)  # from the entity cache only
    except GatewayError:
        raise _PeerMissing("DESTINATION_NOT_FOUND") from None
    return functions.messages.ReadHistoryRequest(peer, max_id=spec["message_id"])


def _delete_scope(peer_type: str, spec: Mapping[str, Any]) -> str:
    """The scope a delete actually had (P §72): a basic-group delete without revoke is local."""
    return "everyone" if peer_type == "channel" or spec.get("revoke") else "local"


def _invite_link(result: Any) -> str | None:
    link = getattr(result, "link", None) if isinstance(result, types.ChatInviteExported) else None
    return link if isinstance(link, str) and link else None


def _topic_id(result: Any) -> str | None:
    for update in getattr(result, "updates", None) or ():
        message = getattr(update, "message", None)
        if message is not None and isinstance(
            getattr(message, "action", None), types.MessageActionTopicCreate
        ):
            return str(message.id)
    return None


def _new_channel(result: Any) -> str | None:
    channels = [c for c in getattr(result, "chats", None) or () if isinstance(c, types.Channel)]
    return str(utils.get_peer_id(channels[0])) if len(channels) == 1 else None


_CREATED_REF: Mapping[Capability, Callable[[Any], str | None]] = MappingProxyType(
    {
        Capability.INVITE_CREATE: _invite_link,
        Capability.GROUP_INVITE_RESET: _invite_link,
        Capability.TOPIC_CREATE: _topic_id,
        Capability.GROUP_CREATE: _new_channel,
        Capability.GROUP_MIGRATE: _new_channel,
    }
)

_ADMIN_BUILDERS: Mapping[Capability, Callable[..., Any]] = MappingProxyType(
    {
        Capability.CHAT_SET_TITLE: _title,
        Capability.CHAT_SET_DESCRIPTION: _about,
        Capability.CHAT_SET_PERMISSIONS: _default_rights,
        Capability.CHAT_SET_PHOTO: _chat_photo,  # G8
        Capability.INVITE_CREATE: _invite_create,
        Capability.INVITE_EDIT: _invite_edit,
        Capability.INVITE_REVOKE: _invite_revoke,
        Capability.GROUP_INVITE_RESET: _invite_reset,
        Capability.MEMBER_TAG: _member_tag,  # A46
        Capability.REACTION_REMOVE: _reaction_remove,
        Capability.REACTION_CLEAR: _reactions_clear,
        Capability.JOIN_REQUEST_APPROVE: _join(True),
        Capability.JOIN_REQUEST_REJECT: _join(False),
        Capability.TOPIC_CREATE: _topic_create,
        Capability.TOPIC_EDIT: _topic_state(None),
        Capability.TOPIC_CLOSE: _topic_state(True),
        Capability.TOPIC_REOPEN: _topic_state(False),
        Capability.GROUP_CREATE: _group_create,
        Capability.GROUP_DELETE: _group_delete,
        Capability.GROUP_MIGRATE: _group_migrate,
        Capability.MEMBER_ADD: _add,
        Capability.MEMBER_BAN: _ban,
        Capability.MEMBER_UNBAN: _unban,
        Capability.MEMBER_RESTRICT: _restrict,
        Capability.ADMIN_PROMOTE: _admin_rights,
        Capability.ADMIN_DEMOTE: _admin_rights,
        Capability.MESSAGE_EDIT: _message_edit,
        Capability.MESSAGE_DELETE: _message_delete,
        Capability.MESSAGE_PIN: _message_pin,
        Capability.MESSAGE_MARK_READ: _mark_read,
    }
)


_ROLE: Mapping[type, str] = MappingProxyType(
    {
        types.ChannelParticipantCreator: "creator",
        types.ChannelParticipantAdmin: "admin",
        types.ChannelParticipantBanned: "restricted",
        types.ChatParticipantCreator: "creator",
        types.ChatParticipantAdmin: "admin",
    }
)


def _standing(part: Any) -> tuple[str | None, str]:
    """A participant's ``(role, status)`` (G6)."""
    if isinstance(part, types.ChannelParticipantLeft):
        return None, "left"
    if isinstance(part, types.ChannelParticipantBanned):
        rights = getattr(part, "banned_rights", None)
        if rights is not None and rights.view_messages:
            return None, "banned"
        return "member", "restricted"
    return _ROLE.get(type(part), "member"), "member"

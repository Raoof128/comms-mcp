"""The reviewed MTProto requests: which request classes each gateway operation may send.

Data only, with no Telethon import. ``telethon_adapter`` enforces it on every request; each class
is classified for side effects in docs/verification/telegram-rpc-review.md.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from comms.core.providers.capability import Capability

# Design §3.3 as revised by the gauntlet: every request class the gateway may
# put on the wire, per operation. Each is classified for side effects in
# docs/verification/telegram-rpc-review.md. Nothing else is ever sent.
OPERATIONS: dict[str, frozenset[str]] = {
    "admin.login": frozenset(
        {
            "auth.SendCodeRequest",
            "auth.SignInRequest",
            "account.GetPasswordRequest",
            "auth.CheckPasswordRequest",
            "help.GetConfigRequest",  # the explicit, budgeted DC switch reads the DC list
        }
    ),
    "admin.status": frozenset({"updates.GetStateRequest", "users.GetUsersRequest"}),
    "admin.discover": frozenset({"messages.GetDialogsRequest"}),
    # comms v0.3 B14: the one administrative RPC. One send, never retried, only from the
    # auth handler's revoke flow (telegram/admin_rpc.py); no read path may carry it.
    "admin.revoke": frozenset({"auth.LogOutRequest"}),
    "mcp.retrieval": frozenset(
        {
            "messages.GetPeerDialogsRequest",
            "messages.GetHistoryRequest",
            "messages.GetMessagesRequest",
            "channels.GetMessagesRequest",
            "messages.GetRepliesRequest",  # 4c: get_context inside a forum topic
            "messages.SearchRequest",  # 4c: per-peer search, never SearchGlobal
        }
    ),
    # A47 (H3): a Telegram file, by its message. The message is fetched again for a fresh file
    # reference, then upload.getFile in slices; a file on another DC is fetched over Telethon's
    # borrowed sender, whose creation sends help.getConfig (an empty DC cache) and
    # auth.exportAuthorization through this same allowlist (Gx1). auth.importAuthorization goes
    # raw on the new sender inside InvokeWithLayer, pinned by tests/telegram/test_update_rpcs.py.
    # A47 (Gf6): the one part upload, shared by a group's photo (G8) and a media send (H4);
    # its own operation, so no write or admin set holds the other's requests
    "file.upload": frozenset({"upload.SaveFilePartRequest", "upload.SaveBigFilePartRequest"}),
    "media.download": frozenset(
        {
            "messages.GetMessagesRequest",
            "channels.GetMessagesRequest",
            "upload.GetFileRequest",
            "auth.ExportAuthorizationRequest",
            "help.GetConfigRequest",
        }
    ),
}
# comms v0.3 C14 (A21): the request classes each capability may put on the wire for the user
# actor, in three disjoint sets. Each capability is its own operation, so the recorder allows
# exactly that capability's classes and nothing else. Classified in telegram-rpc-review.md.
READ_RPCS: Mapping[Capability, frozenset[str]] = MappingProxyType(
    {
        Capability.HISTORY_READ: frozenset(
            {
                "messages.GetHistoryRequest",
                "messages.GetMessagesRequest",
                "channels.GetMessagesRequest",
                "messages.GetRepliesRequest",
            }
        ),
        Capability.HISTORY_SEARCH: frozenset({"messages.SearchRequest"}),
        Capability.MEMBER_LIST: frozenset(
            {"channels.GetParticipantsRequest", "messages.GetFullChatRequest"}
        ),
        Capability.MEMBER_GET: frozenset(
            {
                "channels.GetParticipantRequest",
                "messages.GetFullChatRequest",
                # R-TG2: getParticipant may omit the channel from ``chats`` (a creator's own
                # answer did, live); the channel's kind, forum flag and defaults then come from
                # one peer-dialog read, already reviewed for retrieval.
                "messages.GetPeerDialogsRequest",
            }
        ),
        Capability.ADMIN_LIST: frozenset(
            {"channels.GetParticipantsRequest", "messages.GetFullChatRequest"}
        ),
        Capability.ADMIN_LOG_READ: frozenset({"channels.GetAdminLogRequest"}),
        Capability.INVITE_LIST: frozenset({"messages.GetExportedChatInvitesRequest"}),
        Capability.JOIN_REQUEST_LIST: frozenset({"messages.GetChatInviteImportersRequest"}),
        Capability.TOPIC_LIST: frozenset(
            {"messages.GetForumTopicsRequest", "messages.GetForumTopicsByIDRequest"}  # G6
        ),
    }
)
WRITE_RPCS: Mapping[Capability, frozenset[str]] = MappingProxyType(
    {
        Capability.MESSAGE_SEND: frozenset({"messages.SendMessageRequest"}),
        Capability.MESSAGE_EDIT: frozenset({"messages.EditMessageRequest"}),
        Capability.MESSAGE_DELETE: frozenset(
            {"messages.DeleteMessagesRequest", "channels.DeleteMessagesRequest"}
        ),
        Capability.MESSAGE_FORWARD: frozenset({"messages.ForwardMessagesRequest"}),
        Capability.MESSAGE_PIN: frozenset({"messages.UpdatePinnedMessageRequest"}),
        # A47 (the owner lifted one prohibition): a person's conversation, and nothing else;
        # channels.readHistory and every other read-acknowledge request stay absent
        Capability.MESSAGE_MARK_READ: frozenset({"messages.ReadHistoryRequest"}),
        # A47 (H4): the file's parts, then the keyed send; a held file's message is fetched
        # again under the read operation ``media.download`` (no write set holds a read)
        Capability.MESSAGE_SEND_MEDIA: frozenset({"messages.SendMediaRequest"}),
        # A47 (H5): a file the account keeps for later sends, uploaded to itself
        Capability.MEDIA_UPLOAD: frozenset({"messages.UploadMediaRequest"}),
    }
)
_BAN = frozenset({"channels.EditBannedRequest"})
_EDIT_INVITE = frozenset({"messages.EditExportedChatInviteRequest"})
_JOIN_REQUEST = frozenset({"messages.HideChatJoinRequestRequest"})
_TOPIC_EDIT = frozenset({"messages.EditForumTopicRequest"})
_ADMIN_RIGHTS = frozenset({"channels.EditAdminRequest", "messages.EditChatAdminRequest"})
ADMIN_RPCS: Mapping[Capability, frozenset[str]] = MappingProxyType(
    {
        Capability.MEMBER_ADD: frozenset(
            {"messages.AddChatUserRequest", "channels.InviteToChannelRequest"}
        ),
        Capability.MEMBER_REMOVE: frozenset({"messages.DeleteChatUserRequest", *_BAN}),
        Capability.MEMBER_BAN: frozenset({"messages.DeleteChatUserRequest", *_BAN}),  # basic: kick
        Capability.MEMBER_UNBAN: _BAN,
        Capability.MEMBER_RESTRICT: _BAN,
        Capability.ADMIN_PROMOTE: _ADMIN_RIGHTS,
        Capability.ADMIN_DEMOTE: _ADMIN_RIGHTS,
        Capability.INVITE_CREATE: frozenset({"messages.ExportChatInviteRequest"}),
        Capability.INVITE_EDIT: _EDIT_INVITE,
        Capability.INVITE_REVOKE: _EDIT_INVITE,
        Capability.GROUP_INVITE_RESET: frozenset({"messages.ExportChatInviteRequest"}),  # G6
        Capability.MEMBER_TAG: frozenset({"messages.EditChatParticipantRankRequest"}),  # A46
        Capability.REACTION_REMOVE: frozenset({"messages.DeleteParticipantReactionRequest"}),
        Capability.REACTION_CLEAR: frozenset({"messages.DeleteParticipantReactionsRequest"}),
        Capability.JOIN_REQUEST_APPROVE: _JOIN_REQUEST,
        Capability.JOIN_REQUEST_REJECT: _JOIN_REQUEST,
        Capability.CHAT_SET_TITLE: frozenset(
            {"messages.EditChatTitleRequest", "channels.EditTitleRequest"}
        ),
        Capability.CHAT_SET_DESCRIPTION: frozenset({"messages.EditChatAboutRequest"}),
        Capability.CHAT_SET_PHOTO: frozenset(
            # G8: the photo goes up in upload.saveFilePart parts first, then is set
            {
                "messages.EditChatPhotoRequest",
                "channels.EditPhotoRequest",
            }
        ),
        Capability.CHAT_SET_PERMISSIONS: frozenset({"messages.EditChatDefaultBannedRightsRequest"}),
        Capability.TOPIC_CREATE: frozenset({"messages.CreateForumTopicRequest"}),
        Capability.TOPIC_EDIT: _TOPIC_EDIT,
        Capability.TOPIC_CLOSE: _TOPIC_EDIT,
        Capability.TOPIC_REOPEN: _TOPIC_EDIT,
        Capability.GROUP_CREATE: frozenset(
            {"channels.CreateChannelRequest", "messages.CreateChatRequest"}
        ),
        Capability.GROUP_DELETE: frozenset(
            {"channels.DeleteChannelRequest", "messages.DeleteChatRequest"}
        ),
        Capability.GROUP_MIGRATE: frozenset({"messages.MigrateChatRequest"}),
    }
)


def capability_operation(capability: Capability) -> str:
    """The recorder operation for one capability's RPCs (``cap.<capability id>``)."""
    return f"cap.{capability.value}"


for _rpcs in (READ_RPCS, WRITE_RPCS, ADMIN_RPCS):
    for _cap, _names in _rpcs.items():
        OPERATIONS[capability_operation(_cap)] = _names
REVIEWED_REQUESTS: frozenset[str] = frozenset().union(*OPERATIONS.values())
# comms v0.3 B14: the session's one self-administration RPC (not a capability).
SESSION_RPCS: frozenset[str] = OPERATIONS["admin.revoke"]

# D39-PRE E10a: what Telethon 1.45.0 sends on its own, outside ``_call_reviewed``. ``connect``
# sends ``help.GetConfig`` (wrapped in ``InvokeWithLayer``) and, whenever its saved update
# state is empty, ``users.GetUsers`` (``get_me``) then ``updates.GetState`` and
# ``updates.GetDifference`` (``_on_login``), whether or not updates are received. With
# ``receive_updates`` the update loop adds ``updates.GetDifference`` and
# ``updates.GetChannelDifference`` on a gap. All are reads of the account's own state; none
# changes anything at Telegram. Reviewed in docs/verification/telegram-rpc-review.md and pinned
# against Telethon's source by tests/telegram/test_update_rpcs.py.
UPDATE_RPCS: frozenset[str] = frozenset(
    {
        "help.GetConfigRequest",
        "users.GetUsersRequest",
        "updates.GetStateRequest",
        "updates.GetDifferenceRequest",
        "updates.GetChannelDifferenceRequest",
    }
)


def qualified(request: Any) -> str:
    """``<module>.<Class>`` of a TL request, looking through ``Invoke*`` wrappers."""
    while type(request).__name__.startswith("InvokeWith") and hasattr(request, "query"):
        request = request.query
    return f"{type(request).__module__.rsplit('.', 1)[-1]}.{type(request).__name__}"

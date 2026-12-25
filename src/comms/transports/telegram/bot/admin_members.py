"""Bot API membership requests (comms v0.3 Task C9): ban, unban, restrict — one call each.

``member.remove`` is deliberately absent: it is the ``(member.ban, member.unban)`` saga in
``SEMANTICS``, run step by step by the executor (A41, G10). Lifting a restriction is
``member.restrict`` with the permissions granted again.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from comms.core.providers.capability import Capability as C
from comms.transports.telegram import chat_specs as specs
from comms.transports.telegram.args import (
    CHAT_PERMISSIONS,
    boolean,
    lifted,
    non_negative_int,
    permissions,
    positive_int,
    take,
)

__all__ = ["MEMBER_REQUESTS"]

# ChatPermissions fields comms has no name for, so no caller can refuse them.
_UNNAMEABLE = frozenset({"can_react_to_messages", "can_edit_tag"})
_SENDS = frozenset(p for p in CHAT_PERMISSIONS if p.startswith("can_send_")) | {
    "can_add_web_page_previews"
}


def _ban(chat_id: int, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    optional = {"until_date": non_negative_int, "revoke_messages": boolean}
    return "banChatMember", {"chat_id": chat_id, **take(args, {"user_id": positive_int}, optional)}


def _unban(chat_id: int, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    fields = take(args, {"user_id": positive_int}, {"only_if_banned": boolean})
    return "unbanChatMember", {"chat_id": chat_id, **fields}


def _restrict(chat_id: int, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    required = {"user_id": positive_int, "permissions": permissions}
    fields = take(lifted(args), required, {"until_date": non_negative_int})
    fields["permissions"] = _explicit(fields["permissions"])
    # independent: otherwise one allowed permission implies others a caller refused
    independent = {"use_independent_chat_permissions": True}
    return "restrictChatMember", {"chat_id": chat_id, **fields, **independent}


def _explicit(named: Mapping[str, bool]) -> dict[str, bool]:
    """Every permission, so both actors mean the same by one comms call. The Bot API reads an
    omitted field as refused; the user account (``_banned``) reads it as allowed, and its
    ``can_send_messages: false`` is MTProto's ``send_messages``, which stops every send."""
    every = dict.fromkeys(sorted(CHAT_PERMISSIONS | _UNNAMEABLE), True) | dict(named)
    if not every["can_send_messages"]:
        every.update(dict.fromkeys(_SENDS, False))
    return every


def _tag(chat_id: int, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    return "setChatMemberTag", {"chat_id": chat_id, **specs.member_tag(args)}


def _reaction(chat_id: int, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    return "deleteMessageReaction", {"chat_id": chat_id, **specs.member_reaction(args)}


def _reactions(chat_id: int, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    return "deleteAllMessageReactions", {"chat_id": chat_id, **specs.member(args)}


MEMBER_REQUESTS = {
    C.MEMBER_BAN: _ban,
    C.MEMBER_UNBAN: _unban,
    C.MEMBER_RESTRICT: _restrict,
    C.MEMBER_TAG: _tag,  # A46
    C.REACTION_REMOVE: _reaction,
    C.REACTION_CLEAR: _reactions,
}

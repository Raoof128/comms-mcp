"""Bot API message writes (comms v0.3 Task D14; P §23, §72): send, edit, delete.

``message.send`` is a ``MESSAGE_SEND`` without a provider key (resolve-only on ambiguity); its
provider ref is the new ``message_id``. The bot cannot delete a message only for itself, so a
local delete is not performed here, and a successful delete is reported as ``everyone``.
Pinning is in ``admin_chat``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from comms.core.providers.capability import Capability as C
from comms.transports.telegram import chat_specs as specs
from comms.transports.telegram.args import boolean, positive_int, take, text
from comms.transports.telegram.media_args import send_media_fields
from comms.transports.telegram.message_args import GENERAL_TOPIC, formatted, split_options

__all__ = ["DELETE_SCOPE", "MESSAGE_REQUESTS"]

DELETE_SCOPE = "everyone"
TEXT_MAX = 4096


def _dressed(options: Mapping[str, Any]) -> dict[str, Any]:
    """The options' Bot API parameters, only those that change something (R-CAT1)."""
    params: dict[str, Any] = {}
    if options.get("silent"):
        params["disable_notification"] = True
    if options.get("link_preview") is False:
        params["link_preview_options"] = {"is_disabled": True}
    if options.get("message_thread_id", GENERAL_TOPIC) != GENERAL_TOPIC:
        params["message_thread_id"] = options["message_thread_id"]
    return params


def _send(chat_id: int, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    rest, options = split_options(args, "format", "silent", "link_preview", "message_thread_id")
    fields = take(rest, {"text": text(1, TEXT_MAX)}, {"reply_to_message_id": positive_int})
    body, entities = formatted(fields["text"], options)
    params: dict[str, Any] = {"chat_id": chat_id, "text": body, **_dressed(options)}
    if entities:
        params["entities"] = entities
    if "reply_to_message_id" in fields:
        params["reply_parameters"] = {"message_id": fields["reply_to_message_id"]}
    return "sendMessage", params


def _edit(chat_id: int, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    rest, options = split_options(args, "format", "link_preview")
    fields = take(rest, {"message_id": positive_int, "text": text(1, TEXT_MAX)}, {})
    body, entities = formatted(fields["text"], options)
    params = {"chat_id": chat_id, "message_id": fields["message_id"], "text": body}
    if entities:
        params["entities"] = entities
    return "editMessageText", {**params, **_dressed(options)}


def _delete(chat_id: int, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    fields = take(args, {"message_id": positive_int}, {"revoke": boolean})
    if fields.get("revoke") is False:
        raise NotImplementedError("the bot cannot delete a message only for itself")
    return "deleteMessage", {"chat_id": chat_id, "message_id": fields["message_id"]}


def _forward(chat_id: int, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    fields = specs.forward(args)
    return "forwardMessage", {"chat_id": chat_id, "from_chat_id": int(fields["from_chat"]),
                              "message_id": fields["message_id"]}  # fmt: skip


PHOTO_MAX = 10 * 1024 * 1024  # the Bot API's multipart photo limit


def send_media(chat_id: int, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """A47 (H4): ``sendPhoto`` or ``sendDocument``, from bytes or from a held file; the file
    itself is attached by ``BotAdmin``. Checked before any call."""
    args, options = split_options(args, "format", "silent", "message_thread_id")
    kind, caption = send_media_fields(args)
    caption, entities = formatted(caption, options)
    if kind == "photo" and len(args.get("data", b"")) > PHOTO_MAX:
        raise ValueError("photo refused")  # at most 10 MB
    params: dict[str, Any] = {"chat_id": chat_id, **_dressed(options)}
    if caption:
        params["caption"] = caption
    if entities:
        params["caption_entities"] = entities
    return ("sendPhoto" if kind == "photo" else "sendDocument"), params


MESSAGE_REQUESTS = {
    C.MESSAGE_SEND: _send,
    C.MESSAGE_EDIT: _edit,
    C.MESSAGE_DELETE: _delete,
    C.MESSAGE_FORWARD: _forward,  # G7: the new message's id is its provider ref
    C.MESSAGE_SEND_MEDIA: send_media,  # A47 (H4)
}

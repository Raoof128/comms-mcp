"""MTProto message writes (comms v0.3 Task D14; P §23, §72): send, edit, delete, pin; and
(A47) marking a person's conversation read.

``message.send`` is keyed: its ``random_id`` comes from the operation key (A20), so a retry
with the same key is one message on Telegram, and it runs through ``user.send`` with its one
reconciliation. A delete asks for everyone unless ``revoke`` is false; a supergroup or channel
delete is always for everyone, and the adapter reports the scope it actually performed.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from comms.core.providers import media
from comms.core.providers.capability import Capability as C
from comms.transports.telegram import chat_specs as specs
from comms.transports.telegram.args import boolean, positive_int, take, text
from comms.transports.telegram.media_args import send_media_fields
from comms.transports.telegram.message_args import GENERAL_TOPIC, formatted, split_options

__all__ = ["MESSAGE_SPECS", "TEXT_MAX"]

TEXT_MAX = 4096


def _dressed(fields: dict[str, Any], key: str, options: Mapping[str, Any]) -> dict[str, Any]:
    """``fields`` with its text parsed, and the options that change something under
    ``options`` (R-CAT1); a plain message is ``fields`` itself."""
    body, entities = formatted(fields[key], options)
    dress: dict[str, Any] = {"entities": entities} if entities else {}
    if options.get("silent"):
        dress["silent"] = True
    if options.get("link_preview") is False:
        dress["no_webpage"] = True
    if options.get("message_thread_id", GENERAL_TOPIC) != GENERAL_TOPIC:
        dress["topic"] = options["message_thread_id"]
    return {**fields, key: body, **({"options": dress} if dress else {})}


def _send(args: Mapping[str, Any]) -> dict[str, Any]:
    rest, options = split_options(args, "format", "silent", "link_preview", "message_thread_id")
    fields = take(rest, {"text": text(1, TEXT_MAX)}, {"reply_to_message_id": positive_int})
    return _dressed(fields, "text", options)


def _edit(args: Mapping[str, Any]) -> dict[str, Any]:
    rest, options = split_options(args, "format", "link_preview")
    fields = take(rest, {"message_id": positive_int, "text": text(1, TEXT_MAX)}, {})
    return _dressed(fields, "text", options)


def _delete(args: Mapping[str, Any]) -> dict[str, Any]:
    fields = take(args, {"message_id": positive_int}, {"revoke": boolean})
    return {"message_id": fields["message_id"], "revoke": fields.get("revoke", True)}


def _mark_read(args: Mapping[str, Any]) -> dict[str, Any]:
    return take(args, {"message_id": positive_int}, {})  # A47: read up to this message


def _pin(args: Mapping[str, Any]) -> dict[str, Any]:
    return take(args, {"message_id": positive_int, "pinned": boolean}, {})


def send_media(args: Mapping[str, Any]) -> dict[str, Any]:
    """A47 (H4): a photo or a document from bytes or from a held file, checked before any
    call; the caption is empty when none is given."""
    args, options = split_options(args, "format", "silent", "message_thread_id")
    kind, caption = send_media_fields(args)
    fields: dict[str, Any] = {"kind": kind, "caption": caption}
    if "data" in args:
        fields.update(data=args["data"], mime=args["mime"])
    elif ":" in args["media_id"]:
        fields["media_id"] = args["media_id"]
    else:
        raise ValueError("operation arguments are malformed")
    return _dressed(fields, "caption", options)


def media_upload(args: Mapping[str, Any]) -> dict[str, Any]:
    """A47 (H5): a file the account uploads to itself, by kind."""
    data, mime, kind = args.get("data"), args.get("mime"), args.get("kind")
    if set(args) != {"data", "mime", "kind"} or kind not in media.KINDS:
        raise ValueError("operation arguments are malformed")
    if not isinstance(data, bytes) or not data or not isinstance(mime, str):
        raise ValueError("operation arguments are malformed")
    if kind == "photo" and media.image_type(data) is None:
        raise ValueError("photo refused")
    return {"data": data, "mime": mime, "kind": kind}


MESSAGE_SPECS = {
    C.MESSAGE_SEND: _send,
    C.MESSAGE_EDIT: _edit,
    C.MESSAGE_DELETE: _delete,
    C.MESSAGE_PIN: _pin,
    C.MESSAGE_MARK_READ: _mark_read,  # A47: a person's conversation only (``UserAdmin``)
    C.MESSAGE_SEND_MEDIA: send_media,  # A47 (H4): keyed by random_id, like a send
    C.MESSAGE_FORWARD: specs.forward,  # G7: keyed like a send (random_id from the op key)
}

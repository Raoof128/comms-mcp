"""The one shape check for a Telegram media send (spec A47, H4), for both actors.

A ``photo`` or a ``document``, from exactly one of ``data`` (with its ``mime``) or a held
``media_id``. The caption rule and the image sniff are ``core.providers.media``'s. An actor adds
only its own limits (the Bot API's photo size, MTProto's ``media_id`` shape).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from comms.core.providers import media

__all__ = ["send_media_fields"]

_FIELDS = frozenset({"kind", "caption", "data", "mime", "media_id"})


def send_media_fields(args: Mapping[str, Any]) -> tuple[str, str]:
    """``(kind, caption)``, the caption empty when none is given; else ``ValueError``."""
    kind = args.get("kind")
    if kind not in media.KINDS or set(args) - _FIELDS or ("data" in args) == ("media_id" in args):
        raise ValueError("operation arguments are malformed")
    caption = media.caption(args.get("caption", ""))
    if "data" in args:
        data, mime = args["data"], args.get("mime")
        if not isinstance(data, bytes) or not data or not isinstance(mime, str):
            raise ValueError("operation arguments are malformed")
        if kind == "photo" and media.image_type(data) is None:
            raise ValueError("photo refused")  # a JPEG or PNG
    elif not isinstance(args["media_id"], str) or not args["media_id"]:
        raise ValueError("operation arguments are malformed")
    return kind, caption

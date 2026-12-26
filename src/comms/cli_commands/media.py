"""``comms media stage <path>``: stage one local file from the owner's terminal (R-CAT1).

The same two tools a client calls, in one command: ``comms_media_stage_begin`` and one
``comms_media_stage_chunk`` per 32 KiB. The staged ``upl_`` belongs to the CLI, as every staged
file belongs to the client that began it, so it is used by a CLI command
(``comms message send-media --upload upl_…``) within its five minutes.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import mimetypes
from collections.abc import Callable
from pathlib import Path
from typing import Any

from comms.core import refs
from comms.mcp.catalog import TOOL_CATALOG

__all__ = ["StageRefused", "add_media_parser", "stage"]

_BEGIN = next(s for s in TOOL_CATALOG if s.name == "comms_media_stage_begin")
_MAX_BYTES = _BEGIN.input_schema["properties"]["size"]["maximum"]  # the tool's own limit
Call = Callable[[str, dict[str, Any]], dict[str, Any]]


class StageRefused(ValueError):
    """The file could not be staged; the message is fixed or the daemon's own code."""


def add_media_parser(sub: Any) -> None:
    media = sub.add_parser("media", help="stage a local file", allow_abbrev=False)
    verbs = media.add_subparsers(dest="media_verb", required=True)
    command = verbs.add_parser("stage", help="stage one file for a send", allow_abbrev=False)
    command.add_argument("path", type=Path)
    command.add_argument("--mime", default=None, help="the file's type, when its name hides it")
    command.add_argument("--runtime-dir", default=None)


def _structured(call: Call, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    data = call(tool, {**arguments, "request_id": refs.mint("request")})
    if data.get("error") is not None or not isinstance(data.get("upload"), str):
        raise StageRefused(str(data.get("error") or "the daemon did not stage the file"))
    return data


def stage(args: argparse.Namespace, call: Call) -> dict[str, Any]:
    """Stage ``args.path``; ``call`` runs one tool and returns its answer."""
    path: Path = args.path
    mime = args.mime or mimetypes.guess_type(path.name)[0]
    if mime is None:
        raise StageRefused("the file's type is unknown: name it with --mime")
    try:
        if not path.is_file() or not 0 < path.stat().st_size <= _MAX_BYTES:
            raise StageRefused("a file of 1 byte to 16 MiB is needed")
        data = path.read_bytes()
    except OSError:
        raise StageRefused("the file cannot be read") from None
    begun = _structured(
        call, _BEGIN.name,
        {"mime": mime, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()},
    )  # fmt: skip
    upload, step = begun["upload"], int(begun["chunk_max"])
    for seq, start in enumerate(range(0, len(data), step)):
        piece = base64.b64encode(data[start : start + step]).decode()
        _structured(
            call, "comms_media_stage_chunk", {"upload": upload, "seq": seq, "data_b64": piece}
        )
    return {"upload": upload, "mime": mime, "size": len(data), "expires_in": begun["expires_in"]}

"""How a Telegram message is dressed, for both actors (R-CAT1): ``format``, ``silent``,
``link_preview`` and the forum topic.

``format: "html"`` is parsed here, once, into the plain text and its entities, so the bot and
the user account send the same message and a bad tag is refused before any call. The tags are
Telegram's own names for bold, italic, underline, strikethrough, spoiler, code, pre, blockquote
and an http(s) link; anything else is ``ValueError``. Offsets count UTF-16 units, as Telegram
does. Pure: no provider types.
"""

from __future__ import annotations

from collections.abc import Mapping
from html.parser import HTMLParser
from typing import Any

from comms.transports.telegram.args import Check, boolean, positive_int, take

__all__ = ["GENERAL_TOPIC", "formatted", "split_options"]

GENERAL_TOPIC = 1  # written to as a plain message: Telegram takes no topic id for it
_TAGS: Mapping[str, str] = {
    "b": "bold", "strong": "bold", "i": "italic", "em": "italic", "u": "underline",
    "s": "strikethrough", "del": "strikethrough", "tg-spoiler": "spoiler", "code": "code",
    "pre": "pre", "blockquote": "blockquote", "a": "text_link",
}  # fmt: skip
_OPTIONS: Mapping[str, Check] = {
    "format": lambda value: value in ("plain", "html"),
    "silent": boolean,
    "link_preview": boolean,
    "message_thread_id": positive_int,
}


def _units(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text, self.at = "", 0
        self.entities: list[dict[str, Any]] = []
        self._open: list[tuple[str, int, str | None]] = []

    def handle_data(self, data: str) -> None:
        self.text += data
        self.at += _units(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _TAGS:
            raise ValueError("unknown tag")
        url = None
        if tag == "a":
            url = attrs[0][1] if len(attrs) == 1 and attrs[0][0] == "href" else None
            if url is None or not url.startswith(("https://", "http://")):
                raise ValueError("a link needs one http(s) href")
        elif attrs:
            raise ValueError("a tag takes no attributes")
        self._open.append((tag, self.at, url))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        raise ValueError("unknown tag")

    def handle_endtag(self, tag: str) -> None:
        if not self._open or self._open[-1][0] != tag:
            raise ValueError("tags do not nest")
        _tag, start, url = self._open.pop()
        if self.at > start:
            entity = {"type": _TAGS[tag], "offset": start, "length": self.at - start}
            self.entities.append({**entity, "url": url} if url is not None else entity)

    def handle_comment(self, data: str) -> None:
        raise ValueError("unknown tag")

    def handle_decl(self, decl: str) -> None:
        raise ValueError("unknown tag")

    def handle_pi(self, data: str) -> None:
        raise ValueError("unknown tag")

    def unknown_decl(self, data: str) -> None:
        raise ValueError("unknown tag")

    def finish(self) -> None:
        self.close()
        if self._open:
            raise ValueError("a tag is not closed")


def formatted(raw: str, options: Mapping[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """``(text, entities)`` as Telegram takes them; ``raw`` itself unless ``format`` is html."""
    if options.get("format") != "html" or not raw:
        return raw, []
    parser = _Parser()
    parser.feed(raw)
    parser.finish()
    if not parser.text.strip():
        raise ValueError("no text")
    return parser.text, sorted(parser.entities, key=lambda e: (e["offset"], -e["length"]))


def split_options(args: Mapping[str, Any], *allowed: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(the other arguments, the checked options)``; an option not ``allowed`` stays with the
    others, where the operation's own check refuses it."""
    options = take({k: args[k] for k in allowed if k in args}, {}, _OPTIONS)
    return {k: v for k, v in args.items() if k not in options}, options

"""R-CAT1: format, silent, link_preview and the forum topic, for both Telegram actors."""

import json

import httpx
import pytest
from telethon.tl import types

from comms.core.providers.capability import Capability as C
from comms.transports.telegram.bot.admin_messages import MESSAGE_REQUESTS
from comms.transports.telegram.bot.http import BotApi
from comms.transports.telegram.message_args import formatted
from comms.transports.telegram.telegram.telethon_adapter import _entities, _replied
from comms.transports.telegram.user.admin_messages import MESSAGE_SPECS
from tests.transports.telegram_bot.helpers import Secrets

HTML = '<b>Sale</b> 🎉 <a href="https://example.com/?a=1&amp;b=2">here</a> &lt;now&gt;'
PLAIN = "Sale 🎉 here <now>"
ENTITIES = [
    {"type": "bold", "offset": 0, "length": 4},
    {"type": "text_link", "offset": 8, "length": 4, "url": "https://example.com/?a=1&b=2"},
]  # the emoji is two UTF-16 units
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 16
DRESSED = {"format": "html", "silent": True, "link_preview": False, "message_thread_id": 9}


def test_html_is_text_and_entities_with_utf16_offsets():
    assert formatted(HTML, {"format": "html"}) == (PLAIN, ENTITIES)
    assert formatted(HTML, {}) == formatted(HTML, {"format": "plain"}) == (HTML, [])
    text, nested = formatted("<b>a<i>b</i></b>", {"format": "html"})
    assert text == "ab" and [e["type"] for e in nested] == ["bold", "italic"]


@pytest.mark.parametrize(
    "bad",
    [
        "<script>x</script>", "<b>open", "<b><i>x</b></i>", "</b>", "<br/>", "<b class='x'>x</b>",
        "<a>x</a>", '<a href="javascript:x">x</a>', '<a href="https://x" id="y">x</a>',
        "<!-- x -->y", "<b> </b>",
    ],
)  # fmt: skip
def test_bad_markup_is_refused_for_both_actors(bad):
    with pytest.raises(ValueError):
        formatted(bad, {"format": "html"})
    args = {"text": bad, "format": "html"}
    with pytest.raises(ValueError):
        MESSAGE_REQUESTS[C.MESSAGE_SEND](-1001, args)
    with pytest.raises(ValueError):
        MESSAGE_SPECS[C.MESSAGE_SEND](args)


def test_the_bot_sends_the_documented_parameters():
    method, params = MESSAGE_REQUESTS[C.MESSAGE_SEND](
        -1001, {"text": HTML, "reply_to_message_id": 5, **DRESSED}
    )
    assert method == "sendMessage"
    assert params == {
        "chat_id": -1001, "text": PLAIN, "entities": ENTITIES, "disable_notification": True,
        "link_preview_options": {"is_disabled": True}, "message_thread_id": 9,
        "reply_parameters": {"message_id": 5},
    }  # fmt: skip
    plain = {"text": "hi", "message_thread_id": 1, "silent": False, "link_preview": True}
    _method, general = MESSAGE_REQUESTS[C.MESSAGE_SEND](-1001, plain)
    assert general == {"chat_id": -1001, "text": "hi"}  # General takes no topic id
    _method, edit = MESSAGE_REQUESTS[C.MESSAGE_EDIT](
        -1001, {"message_id": 5, "text": HTML, "format": "html", "link_preview": False}
    )
    assert edit["entities"] == ENTITIES and edit["link_preview_options"] == {"is_disabled": True}


@pytest.mark.parametrize("table", ["bot", "user"])
def test_an_edit_takes_no_topic_and_no_silence(table):
    for extra in ({"silent": True}, {"message_thread_id": 9}):
        args = {"message_id": 5, "text": "hi", **extra}
        with pytest.raises(ValueError):
            if table == "bot":
                MESSAGE_REQUESTS[C.MESSAGE_EDIT](-1001, args)
            else:
                MESSAGE_SPECS[C.MESSAGE_EDIT](args)


def test_a_multipart_send_carries_its_entities_as_json():
    seen = []

    def answer(request):
        seen.append(request.read())
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    method, params = MESSAGE_REQUESTS[C.MESSAGE_SEND_MEDIA](
        -1001,
        {"kind": "photo", "data": PNG, "mime": "image/png", "caption": "<b>Hi</b>",
         "format": "html", "silent": True},
    )  # fmt: skip
    api = BotApi(Secrets(), version=1, transport=httpx.MockTransport(answer))
    api.call_multipart(method, params, {"photo": ("photo.png", PNG, "image/png")})
    (body,) = seen
    assert json.dumps([{"type": "bold", "offset": 0, "length": 2}]).encode() in body
    assert b"\r\n\r\ntrue\r\n" in body and b"True" not in body


def test_the_user_account_builds_the_same_message():
    spec = MESSAGE_SPECS[C.MESSAGE_SEND]({"text": HTML, **DRESSED})
    assert spec["text"] == PLAIN
    assert spec["options"] == {
        "entities": ENTITIES, "silent": True, "no_webpage": True, "topic": 9,
    }  # fmt: skip
    bold, link = _entities(spec["options"])
    assert isinstance(bold, types.MessageEntityBold) and (bold.offset, bold.length) == (0, 4)
    assert isinstance(link, types.MessageEntityTextUrl) and link.url.endswith("a=1&b=2")
    assert MESSAGE_SPECS[C.MESSAGE_SEND]({"text": "hi"}) == {"text": "hi"}
    every = "".join(
        f"<{t}>x</{t}>" for t in ("b", "i", "u", "s", "tg-spoiler", "code", "pre", "blockquote")
    )
    entities = formatted(every, {"format": "html"})[1]
    assert len({type(e) for e in _entities({"entities": entities})}) == 8


def test_a_topic_is_answered_and_a_reply_in_it_names_both():
    assert _replied(None, None) is None
    assert (_replied(None, 9).reply_to_msg_id, _replied(None, 9).top_msg_id) == (9, None)
    assert (_replied(5, 9).reply_to_msg_id, _replied(5, 9).top_msg_id) == (5, 9)
    assert _replied(9, 9).top_msg_id is None and _replied(5, None).top_msg_id is None

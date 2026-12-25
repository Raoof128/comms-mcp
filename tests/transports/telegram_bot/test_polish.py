"""Audit polish of the bot transport: poll recovery and drain, retained items, page bounds,
file lookup, partial info and exact restrictions."""

import json
import logging

import httpx
import pytest

from comms.core.canonical import jcs_dumps
from comms.core.providers.capability import Capability as C
from comms.core.providers.protocols import (
    ContextQuery,
    ContextRefused,
    ProviderTarget,
    SemanticOperation,
)
from comms.transports.net import DownloadRefused
from comms.transports.telegram import media_args
from comms.transports.telegram.args import CHAT_PERMISSIONS
from comms.transports.telegram.bot.admin import BotAdmin
from comms.transports.telegram.bot.context import BotContext
from comms.transports.telegram.bot.http import BotApi
from comms.transports.telegram.bot.media import BotMedia
from comms.transports.telegram.bot.updates import BotPoller, state
from comms.transports.telegram.page_bounds import DATA_BYTES_MAX
from tests.core import schema_fixtures as fx
from tests.transports.telegram_bot.helpers import Secrets, routed
from tests.transports.telegram_bot.test_updates import NOW

GROUP = ProviderTarget("telegram", "telegram_bot", "dst_g", "-77")


@pytest.fixture
def conn(tmp_path):
    return fx.migrated(tmp_path)


def _api(handler):
    return BotApi(Secrets(), version=1, transport=httpx.MockTransport(handler))


def _ok(result):
    return httpx.Response(200, json={"ok": True, "result": result})


def _update(n, key="message", **body):
    message = {"message_id": n, "date": 1758800000, "chat": {"id": -77}, "from": {"id": 42}}
    return {"update_id": n, key: {**message, **body}}


def _pages(*pages, seen=None):
    queue = list(pages)

    def handler(request):
        if seen is not None:
            seen.append(json.loads(request.content))
        return _ok(queue.pop(0) if queue else [])

    return _api(handler)


def _retain(conn, *updates):
    BotPoller(_pages(list(updates)), conn, clock=lambda: NOW).poll_once()


def _ids(conn):
    return [r[0] for r in conn.execute("SELECT update_id FROM bot_updates ORDER BY update_id")]


# -- updates ---------------------------------------------------------------------------------


def test_an_update_whose_handling_raises_is_skipped_and_counted(conn, caplog):
    def hook(_conn, update):
        if update["update_id"] == 2:
            raise RuntimeError("provider text SECRET")

    api = _pages([_update(1), _update(2), _update(3)])
    with caplog.at_level(logging.WARNING):
        report = BotPoller(api, conn, clock=lambda: NOW, on_update=hook).poll_once()
    assert (report.outcome, report.ingested, report.skipped) == ("ok", 2, 1)
    assert _ids(conn) == [1, 3] and state(conn) == ("polling", 4)
    assert "BOT_UPDATE_SKIPPED" in caplog.text and "SECRET" not in caplog.text


def test_an_update_the_database_cannot_bind_is_skipped(conn):
    bad = {"update_id": 5, "message": {"chat": {"id": 2**70}}}
    report = BotPoller(_pages([bad]), conn, clock=lambda: NOW).poll_once()
    assert report.skipped == 1 and state(conn) == ("polling", 6)


def test_a_database_failure_from_the_hook_keeps_the_offset(conn):
    def hook(c, _update):
        c.execute("SELECT * FROM no_such_table")

    with pytest.raises(Exception, match="no such table"):
        BotPoller(_pages([_update(1)]), conn, clock=lambda: NOW, on_update=hook).poll_once()
    assert state(conn) == ("polling", 0)


def test_valid_updates_after_an_entry_without_an_id_are_still_taken(conn):
    api = _pages([_update(1), "junk", _update(3)])
    report = BotPoller(api, conn, clock=lambda: NOW).poll_once()
    assert (report.outcome, report.ingested) == ("malformed", 2) and state(conn) == ("polling", 4)


def test_a_full_page_is_drained_at_once_with_short_polls(conn):
    seen = []
    first = [_update(n) for n in range(1, 101)]
    api = _pages(first, [_update(101)], seen=seen)
    report = BotPoller(api, conn, clock=lambda: NOW).poll_once()
    assert (report.outcome, report.ingested) == ("ok", 101)
    assert [(p["offset"], p["timeout"]) for p in seen] == [(0, 25), (101, 0)]


def test_the_drain_is_bounded_per_step(conn):
    seen = []
    pages = [[_update(p * 100 + n) for n in range(1, 101)] for p in range(12)]
    report = BotPoller(_pages(*pages, seen=seen), conn, clock=lambda: NOW).poll_once()
    assert len(seen) == 10 and report.ingested == 1000


async def test_the_async_step_drains_too(conn):
    api = _pages([_update(n) for n in range(1, 101)], [_update(101)])
    report = await BotPoller(api, conn, clock=lambda: NOW).poll_once_async()
    assert report.ingested == 101 and state(conn) == ("polling", 102)


# -- retained items --------------------------------------------------------------------------


def _context(conn, handler=None):
    return BotContext(_api(handler or (lambda r: _ok(True))), conn, clock=lambda: NOW)


def _recent(conn, **args):
    return _context(conn).read(ContextQuery(GROUP, "recent", args))


@pytest.mark.parametrize(
    "body,kind",
    [
        ({"photo": [{"file_unique_id": "u", "width": 1, "height": 1}]}, "photo"),
        ({"document": {"file_unique_id": "u"}}, "document"),
        ({"video": {}}, "video"),
        ({"voice": {}}, "voice"),
        ({"audio": {}}, "audio"),
        ({"animation": {}, "document": {"file_unique_id": "u"}}, "animation"),
        ({"video_note": {}}, "video_note"),
        ({"sticker": {}}, "sticker"),
    ],
)
def test_every_media_kind_is_named(conn, body, kind):
    _retain(conn, _update(1, **body))
    (item,) = _recent(conn).items
    assert (item["has_media"], item["media_kind"]) == (True, kind)


def test_only_downloadable_media_carries_the_media_facts(conn):
    _retain(conn, _update(1, video={"file_unique_id": "v"}))
    (item,) = _recent(conn).items
    assert "media" not in item and "media_key" not in item


def test_reply_edit_and_album(conn):
    _retain(
        conn,
        _update(1, text="plain"),
        _update(2, reply_to_message={"message_id": 1}, media_group_id="9", edit_date=1),
        _update(3, key="edited_message", text="x"),
    )
    edited, reply, plain = _recent(conn).items
    assert (plain["has_media"], plain["media_kind"], plain["edited"]) == (False, None, False)
    assert plain["reply_to_id"] is None and "album" not in plain and "truncated" not in plain
    assert (reply["reply_to_id"], reply["edited"], reply["album"]) == (1, True, True)
    assert edited["edited"] is True


def test_long_text_is_clamped_and_marked(conn):
    _retain(conn, _update(1, text="a" * 5000))
    (item,) = _recent(conn).items
    assert len(item["untrusted"]["text"]) == 4096 and item["truncated"] is True


def test_a_cut_page_resumes_at_the_first_row_left_out(conn):
    _retain(conn, *[_update(n, text="x" * 4096) for n in range(1, 31)])
    seen, cursor = [], None
    while True:
        page = _recent(conn, limit=100, **({"cursor": cursor} if cursor else {}))
        assert len(jcs_dumps(list(page.items))) <= DATA_BYTES_MAX and page.items
        seen += [i["update_id"] for i in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break
    assert seen == list(range(30, 0, -1))


def test_a_cut_window_keeps_the_anchor_and_its_nearest_neighbours(conn):
    _retain(conn, *[_update(n, text="x" * 4096) for n in range(1, 31)])
    query = ContextQuery(GROUP, "around", {"message_id": 15, "before": 14, "after": 15})
    page = _context(conn).read(query)
    ids = [i["message_id"] for i in page.items]
    assert page.truncated is True  # R-CAT2: a cut window says so
    assert 15 in ids and len(ids) < 30
    assert ids == list(range(ids[0], ids[-1] - 1, -1)) and abs((ids[0] - 15) - (15 - ids[-1])) <= 1


# -- info --------------------------------------------------------------------------------------


def _info(conn, answers):
    def handler(request):
        method = request.url.path.rsplit("/", 1)[1]
        answer = answers[method]
        return answer if isinstance(answer, httpx.Response) else _ok(answer)

    return _context(conn, handler).read(ContextQuery(GROUP, "info")).items


def _refused(description, code=400):
    body = {"ok": False, "error_code": code, "description": description}
    return httpx.Response(code, json=body)


def test_refused_secondary_lookups_leave_null_parts(conn):
    (chat,) = _info(
        conn,
        {
            "getChat": {"type": "private", "first_name": "S"},
            "getChatAdministrators": _refused(
                "Bad Request: there are no administrators in the private chat"
            ),
            "getChatMemberCount": _refused("Forbidden: whatever", 403),
        },
    )
    assert (chat["member_count"], chat["admin_count"]) == (None, None)


def test_info_counts_the_administrators_it_lists(conn):
    items = _info(
        conn,
        {
            "getChat": {"type": "group"},
            "getChatAdministrators": [{"status": "creator", "user": {"id": 1}}],
            "getChatMemberCount": 3,
        },
    )
    assert (items[0]["member_count"], items[0]["admin_count"], len(items)) == (3, 1, 2)


def test_a_refused_getchat_still_refuses_the_read(conn):
    with pytest.raises(ContextRefused):
        _info(conn, {"getChat": _refused("Bad Request: chat not found")})


# -- media lookup ------------------------------------------------------------------------------


def test_the_file_id_is_found_by_structure_not_by_text(conn):
    decoy = json.dumps({"file_unique_id": "uniq", "file_id": "DECOY"})
    _retain(
        conn,
        _update(1, document={"file_unique_id": "uniq", "file_id": "OLD"}),
        _update(2, photo=[{"file_unique_id": "uniq", "file_id": "NEW"}]),
        *[_update(n, text=decoy) for n in range(3, 40)],
    )
    assert BotMedia(_api(lambda r: _ok(True)), conn).file_id("uniq") == "NEW"
    with pytest.raises(DownloadRefused):
        BotMedia(_api(lambda r: _ok(True)), conn).file_id("uni")


@pytest.mark.parametrize(
    "description,code",
    [
        ("Bad Request: file is too big", "PROVIDER_UNSUPPORTED"),
        ("Bad Request: invalid file_id", "NOT_FOUND"),
    ],
)
def test_getfile_refusals(conn, description, code):
    _retain(conn, _update(1, document={"file_unique_id": "uniq", "file_id": "F"}))
    with pytest.raises(DownloadRefused) as refused:
        BotMedia(_api(lambda r: _refused(description)), conn).retrieve("uniq")
    assert refused.value.code == code


# -- restrict and media arguments --------------------------------------------------------------


@pytest.mark.parametrize(
    "given", [{"can_send_messages": False}, {"can_send_other_messages": False}, "all"]
)
def test_restrict_sends_every_permission_independently(given):
    seen = []
    admin = BotAdmin(
        BotApi(Secrets(), version=1, transport=routed({"restrictChatMember": "admin_true"}, seen))
    )
    op = SemanticOperation(C.MEMBER_RESTRICT, {"user_id": 42, "permissions": given})
    admin.invoke(op, GROUP, "k")
    sent = json.loads(seen[0].content)
    named = {} if given == "all" else given
    every = CHAT_PERMISSIONS | {"can_react_to_messages", "can_edit_tag"}
    expected = {**dict.fromkeys(every, True), **named}
    if not expected["can_send_messages"]:  # MTProto's send_messages stops every send
        expected.update({p: False for p in every if p.startswith(("can_send_", "can_add_"))})
    assert sent["permissions"] == expected
    assert sent["use_independent_chat_permissions"] is True


def test_the_shared_media_send_check():
    assert media_args.send_media_fields({"kind": "document", "media_id": "x"}) == ("document", "")
    for bad in (
        {"kind": "video", "media_id": "x"},
        {"kind": "photo"},
        {"kind": "photo", "data": b"GIF", "mime": "image/gif"},
        {"kind": "document", "media_id": "x", "extra": 1},
        {"kind": "document", "media_id": "x", "caption": None},
    ):
        with pytest.raises(ValueError):
            media_args.send_media_fields(bad)

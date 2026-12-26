"""Audit fixes to the proposed A49 Instagram actor: untrusted text, identity, DM reads and the
window, publishing truth, paging, deleted posts, argument order and doctor findings."""

from datetime import timedelta

import httpx
import pytest

from comms.core.errors import CommsError
from comms.core.storage.db import write_tx
from comms.transports.instagram import doctor, store
from comms.transports.instagram.media import MEDIA_FIELDS, clean, page_of
from tests.core.campaign_helpers import NOW
from tests.transports.instagram.fakes import OTHER_USER_ID, TOKEN, USER_ID, USERNAME
from tests.transports.instagram.world import CLIENT, ig_world

from .test_instagram_publish import (
    CREATION,
    IMAGE,
    MEDIA_PATH,
    PUBLISH_PATH,
    _create,
    _posts,
    _publish,
    _quota,
    _req,
    _status,
    _valid,
)

THREAD = "aWdfZAG06MTpJR01lc3NhZA2VUaHJlYWQ6MTc4NDE0"
IGSID = "9876543210"
SEND_PATH = f"/v25.0/{USER_ID}/messages"
MEDIA_ID = "17900000000000001"


def _json(status, body):
    return lambda _request: httpx.Response(status, json=body)


@pytest.fixture
def world(tmp_path):
    w = ig_world(tmp_path)
    yield w
    w["conn"].close()


def _route(world, method, path, status, body):
    world["fake"].routes[(method, path)] = _json(status, body)


def _stamp(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%S+0000")


def _thread_of(person):
    return {"id": THREAD, "participants": {"data": [
        {"id": USER_ID, "username": USERNAME}, {"id": person, "username": "customer"}]}}  # fmt: skip


def _conversations(world, threads):
    def answer(request):
        if request.url.params.get("user_id"):
            return httpx.Response(200, json={"data": [{"id": THREAD}]})
        return httpx.Response(200, json={"data": threads})

    world["fake"].routes[("GET", "/v25.0/me/conversations")] = answer


def _person(world):
    _conversations(world, [_thread_of(IGSID)])
    return world["service"].conversation_list(CLIENT, {})["items"][0]["person"]


def _messages(world, messages, *, listed_times=True):
    """``messages``: newest first, ``(sender or None, hours_ago, text or None)``."""
    listing = []
    for i, (sender, hours, text) in enumerate(messages):
        ident = f"aWdfZAG1faXRlbToxOklHTWVzc2FnZA{i:04d}"
        listing.append({"id": ident, **({"created_time": _stamp(hours)} if listed_times else {})})
        detail = {"id": ident, "created_time": _stamp(hours), "to": {"data": []}}
        if sender is not None:
            detail["from"] = {"id": sender}
        if text is not None:
            detail["message"] = text
        _route(world, "GET", f"/v25.0/{ident}", 200, detail)
    _route(world, "GET", f"/v25.0/{THREAD}", 200, {"messages": {"data": listing}})


def _send(world, person, text="hi"):
    return _valid("message_send", world["service"].message_send(
        CLIENT, {"account": "main", "person": person, "text": text, "request_id": _req()}))  # fmt: skip


def _details(world):
    return [r for r in world["fake"].requests if "/v25.0/aWdfZAG1f" in r.url.path]


# -- 1: untrusted text ------------------------------------------------------------------------


def test_clean_keeps_the_persian_half_space_and_joined_emoji_only():
    kept = "\u0645\u06cc\u200c\u0631\u0648\u0645 \U0001f468\u200d\U0001f469"
    assert clean(kept, 50) == kept
    bidi = "".join(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))
    assert clean(f"a{bidi}\u200b\ufeff\x00\x1bb", 50) == "ab"
    assert clean("one\r\ntwo\rthree\nfour", 50) == "one\ntwo\nthree\nfour"


# -- 2: whoami --------------------------------------------------------------------------------


def test_whoami_asks_meta_every_time_and_still_blocks_a_mismatch(world):
    def me_calls():
        return sum(r.url.path.endswith("/me") for r in world["fake"].requests)

    world["service"].whoami({})
    assert me_calls() == 1
    world["service"].whoami({})
    assert me_calls() == 2
    _route(world, "GET", "/v25.0/me/media", 200, {"data": []})  # other reads keep the cache
    world["service"].media_list(CLIENT, {})
    assert me_calls() == 2
    world["fake"].user_id[TOKEN] = OTHER_USER_ID
    with pytest.raises(CommsError) as refused:
        world["service"].whoami({})
    assert refused.value.code == "IDENTITY_MISMATCH"
    with pytest.raises(CommsError):
        world["service"].media_list(CLIENT, {})


# -- 3: conversations -------------------------------------------------------------------------


def test_a_malformed_thread_is_skipped_and_counted(world):
    group = {"id": THREAD, "participants": {"data": [{"id": "1"}, {"id": "2"}]}}
    _conversations(world, [group, _thread_of("not-an-id"), "junk", _thread_of(IGSID)])
    out = _valid("conversation_list", world["service"].conversation_list(CLIENT, {}))
    assert len(out["items"]) == 1 and out["skipped"] == 3


def test_messages_say_their_kind_and_an_unknown_sender(world):
    person = _person(world)
    _messages(world, [(None, 1, "x"), (IGSID, 2, None), (USER_ID, 3, "hello")])
    out = _valid(
        "conversation_messages", world["service"].conversation_messages({"person": person})
    )
    assert [(i["direction"], i["kind"]) for i in out["items"]] == [
        ("unknown", "text"), ("in", "non_text"), ("out", "text")]  # fmt: skip


# -- 4: the window ----------------------------------------------------------------------------


def test_a_counterpart_behind_many_own_messages_still_opens_the_window(world):
    person = _person(world)
    _messages(world, [(USER_ID, 1, "me")] * 9 + [(IGSID, 2, "them")])
    _route(world, "POST", SEND_PATH, 200, {"message_id": "aWdfZAG1faXRlbToxOk1lc3NhZ2UwMDAy"})
    assert _send(world, person)["result"] == "SUCCEEDED"


@pytest.mark.parametrize("listed_times", [True, False])
def test_the_scan_stops_at_the_first_old_message(world, listed_times):
    person = _person(world)
    messages = [(USER_ID, 1, "me"), (USER_ID, 30, "old")] + [(IGSID, 31, "x")] * 5
    _messages(world, messages, listed_times=listed_times)
    out = _send(world, person)
    assert (out["result"], out["code"]) == ("FAILED", "WINDOW_CLOSED")
    assert len(_details(world)) == (1 if listed_times else 2) and _posts(world) == []


@pytest.mark.parametrize(
    "messages",
    [[(USER_ID, 1, "me")] * 25, [(None, 1, "who")], [(USER_ID, 1, "me"), (None, 2, "who")]],
)
def test_an_undetermined_window_sends_nothing_and_claims_nothing(world, messages):
    person = _person(world)
    _messages(world, messages)
    out = _send(world, person)
    assert (out["result"], out["code"], out["op_ref"]) == ("FAILED", "CAPABILITY_UNAVAILABLE", None)
    assert _posts(world) == [] and len(_details(world)) <= 20


def test_fewer_than_twenty_own_messages_is_closed(world):
    person = _person(world)
    _messages(world, [(USER_ID, 1, "me")] * 19)
    assert _send(world, person)["code"] == "WINDOW_CLOSED"


# -- 5: a published container with no known media ---------------------------------------------


def test_a_published_container_with_no_known_media_says_so(world):
    _quota(world)
    _route(world, "POST", MEDIA_PATH, 200, {"id": CREATION})
    container = _create(world)["container"]
    _status(world, CREATION, "PUBLISHED")
    request_id = _req()
    out = _valid("publish", _publish(world, container, request_id))
    assert (out["result"], out["code"], out["media"]) == ("SUCCEEDED", None, None)
    again = _publish(world, container, request_id)
    assert (again["result"], again["media"], again["replayed"]) == ("SUCCEEDED", None, True)
    reads = len(world["fake"].requests)
    later = _publish(world, container)
    assert (later["result"], later["media"]) == ("SUCCEEDED", None)
    assert len(world["fake"].requests) == reads and _posts(world, PUBLISH_PATH) == []


# -- 6, 7, 11: paging, deleted posts, fields --------------------------------------------------


@pytest.mark.parametrize(
    "paging",
    [
        {"next": "u"},
        {"next": "u", "cursors": {"after": "no spaces"}},
        {"next": "u", "cursors": {"after": "a" * 513}},
    ],
)
def test_a_next_page_that_cannot_be_named_fails_closed(paging):
    with pytest.raises(CommsError) as refused:
        page_of({"data": [], "paging": paging})
    assert refused.value.code == "PROVIDER_UNAVAILABLE"


@pytest.mark.parametrize(
    ("error", "code"),
    [({"code": 100, "error_subcode": 33}, "NOT_FOUND"), ({"code": 100}, "INVALID_ARGUMENT")],
)
def test_a_deleted_post_is_not_found(world, error, code):
    _route(world, "GET", "/v25.0/me/media", 200, {"data": [{"id": MEDIA_ID}]})
    media = world["service"].media_list(CLIENT, {})["items"][0]["media"]
    _route(world, "GET", f"/v25.0/{MEDIA_ID}", 400, {"error": error})
    for call in (
        lambda: world["service"].media_get({"media": media}),
        lambda: world["service"].media_insights({"media": media, "metrics": ["reach"]}),
    ):
        with pytest.raises(CommsError) as refused:
            call()
        assert refused.value.code == code


def test_no_cdn_address_is_requested():
    fields = MEDIA_FIELDS.split(",")
    assert "thumbnail_url" not in fields and "media_url" not in fields


# -- 8: doctor --------------------------------------------------------------------------------


class _Row:
    expires_at = "2030-01-01T00:00:00Z"
    user_id = USER_ID


@pytest.mark.parametrize(
    ("raised", "code"),
    [("NOT_AUTHORIZED", "IG_TOKEN_REJECTED"), ("PROVIDER_UNAVAILABLE", "IG_IDENTITY_UNCHECKED")],
)
def test_doctor_tells_a_rejected_token_from_no_answer(raised, code):
    def identity(_alias):
        raise CommsError(raised)

    (report,) = doctor.findings(["main"], {"main": (_Row(), True)}, identity, now=NOW)
    assert report["codes"] == [code] and code in doctor.CODES


# -- 9: one transaction a page ----------------------------------------------------------------


def test_refs_for_a_page_are_one_transaction_and_stable(world, monkeypatch):
    _route(world, "GET", "/v25.0/me/media", 200, {"data": [{"id": "11"}, {"id": "12"}]})
    world["service"].whoami({})  # the identity mark is its own transaction
    account = world["adapters"].instagram.resolve("main", for_write=False).account_id
    opened = []

    def counting(conn):
        opened.append(1)
        return write_tx(conn)

    monkeypatch.setattr(store, "write_tx", counting)
    assert len(world["service"].media_list(CLIENT, {})["items"]) == 2
    assert len(opened) == 1
    first = store.object_refs(world["conn"], account, "media", ["1", "2", "1"], now=NOW)
    assert len(opened) == 2 and first[0] == first[2] != first[1]
    assert store.object_ref(world["conn"], account, "media", "2", now=NOW) == first[1]
    with pytest.raises(CommsError):
        store.object_refs(world["conn"], account, "media", ["3", ""], now=NOW)


# -- 10: arguments before the network ---------------------------------------------------------


def test_a_dm_that_the_footer_pushes_over_1000_bytes_asks_meta_nothing(world):
    object.__setattr__(world["adapters"].instagram.settings, "dm_disclosure", "f" * 100)
    args = {"account": "main", "person": "igp_" + "a" * 26, "text": "x" * 950, "request_id": _req()}
    with pytest.raises(CommsError) as refused:
        world["service"].message_send(CLIENT, args)
    assert refused.value.code == "INVALID_ARGUMENT" and world["fake"].requests == []


def test_a_bad_create_asks_meta_nothing(world):
    with pytest.raises(CommsError) as refused:
        _create(world, {**IMAGE, "url": "https://127.0.0.1/p.jpg"})
    assert refused.value.code == "INVALID_ARGUMENT"
    with pytest.raises(CommsError):
        world["service"].carousel_create(
            CLIENT, {"account": "main", "children": [], "request_id": _req()}
        )
    assert world["fake"].requests == []

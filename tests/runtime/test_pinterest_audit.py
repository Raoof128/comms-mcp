"""R-PN3 and R-PN4: what the line-by-line audit of the Pinterest service found."""

import json
from types import SimpleNamespace

import httpx
import pytest

from comms.core.errors import CommsError
from comms.runtime.facades import _Facades
from comms.transports.pinterest import store
from comms.transports.pinterest.items import CREATIVE_TYPES, analytics, clean, page_of
from tests.runtime.test_pinterest_writes import IMAGE, MEDIA_ID, _create, _req, _seed, _valid
from tests.transports.pinterest.fakes import OTHER_USER_ID, TOKEN
from tests.transports.pinterest.world import CLIENT, pn_world


@pytest.fixture
def world(tmp_path):
    w = pn_world(tmp_path)
    w["seed"] = _seed(w)
    yield w
    w["conn"].close()


def _posts(world, path):
    return [r for r in world["fake"].requests if r.method == "POST" and r.url.path == path]


# -- the budget --------------------------------------------------------------------------------


def test_a_create_with_an_unknown_outcome_counts_against_the_budget(tmp_path):
    w = pn_world(tmp_path, budget=1)
    board, _ = _seed(w)
    w["fake"].route("POST", "/v5/pins", 500, {"code": 8, "message": "x"})
    assert _create(w, board)["result"] == "OUTCOME_UNKNOWN"
    assert w["service"].publish_quota({"account": "main"})["pins_last_24h"] == 1
    refused = _create(w, board)
    assert (refused["result"], refused["code"]) == ("FAILED", "PIN_BUDGET")
    assert len(_posts(w, "/v5/pins")) == 1
    preview = w["service"].pin_preview({"account": "main", "board": board, **IMAGE})
    assert preview["refusal"] == "PIN_BUDGET"
    w["conn"].close()


def test_a_refused_create_and_another_accounts_create_do_not_count(tmp_path):
    w = pn_world(tmp_path, accounts=("main", "studio"))
    board, _ = _seed(w)
    w["fake"].route("POST", "/v5/pins", 400, {"code": 1, "message": "x"})
    assert _create(w, board)["result"] == "FAILED"
    assert w["service"].publish_quota({"account": "main"})["pins_last_24h"] == 0
    w["fake"].route("POST", "/v5/pins", 500, {"code": 8, "message": "x"})
    _create(w, board)
    assert w["service"].publish_quota({"account": "studio"})["pins_last_24h"] == 0
    w["conn"].close()


def test_the_rolling_budget_counts_a_slow_success_and_a_later_unknown(world, monkeypatch):
    clock = world["clock"]
    monkeypatch.setattr(world["writer"], "_clock", clock)
    board, _ = world["seed"]
    fake = world["fake"]
    send = fake.routes[("POST", "/v5/pins")]

    def delayed(request):
        clock.advance(seconds=3)
        return send(request)

    fake.routes[("POST", "/v5/pins")] = delayed
    assert _create(world, board)["result"] == "SUCCEEDED"
    clock.advance(seconds=2)
    fake.route("POST", "/v5/pins", 500, {"code": 8})
    request = _req()
    assert _create(world, board, request_id=request)["result"] == "OUTCOME_UNKNOWN"
    replay = _create(world, board, request_id=request)
    assert replay["replayed"] and replay["result"] == "OUTCOME_UNKNOWN"
    assert len(_posts(world, "/v5/pins")) == 2
    clock.advance(hours=24, seconds=-3)  # the first request started outside the window
    assert world["service"].publish_quota({})["pins_last_24h"] == 2
    clock.advance(seconds=2)
    assert world["service"].publish_quota({})["pins_last_24h"] == 1
    clock.advance(seconds=2)
    assert world["service"].publish_quota({})["pins_last_24h"] == 0


# -- reads -------------------------------------------------------------------------------------


def test_whoami_asks_pinterest_every_time(world):
    world["service"].whoami({})
    world["fake"].user_id.pop(TOKEN)  # revoked at Pinterest since
    with pytest.raises(CommsError) as refused:
        world["service"].whoami({})
    assert refused.value.code == "NOT_AUTHORIZED"
    world["fake"].user_id[TOKEN] = OTHER_USER_ID
    with pytest.raises(CommsError) as refused:
        world["service"].whoami({})
    assert refused.value.code == "IDENTITY_MISMATCH"


def test_a_rate_limited_identity_check_says_so(world):
    world["fake"].route("GET", "/v5/user_account", 429, {"code": 8, "message": "x"})
    with pytest.raises(CommsError) as refused:
        world["service"].whoami({})
    assert refused.value.code == "RATE_LIMITED"


def test_persian_joiners_and_line_ends_survive_and_overrides_do_not():
    assert clean("می\u200cخواهم", 50) == "می\u200cخواهم"
    assert clean("a\r\nb\rc\u202ed", 50) == "a\nb\ncd"


def test_a_bookmark_comms_cannot_use_is_never_a_last_page():
    assert page_of({"items": [1], "bookmark": "a.b~c|d%3D"}) == ([1], "a.b~c|d%3D")
    assert page_of({"items": [1], "bookmark": None}) == ([1], None)
    assert page_of({"items": [1], "bookmark": ""}) == ([1], None)
    assert page_of({"items": [1]}) == ([1], None)
    for bad in ("has space", "x" * 2049, 7, "é", False, 0, [], {}):
        with pytest.raises(CommsError) as refused:
            page_of({"items": [1], "bookmark": bad})
        assert refused.value.code == "PROVIDER_UNAVAILABLE"


def test_a_malformed_or_repeating_page_is_not_treated_as_complete(world):
    for body in ({}, {"items": None}, {"items": [None]}, {"items": [{"id": "1"}] * 2}):
        world["fake"].route("GET", "/v5/pins", 200, body)
        with pytest.raises(CommsError) as refused:
            world["service"].pin_list(CLIENT, {"limit": 1})
        assert refused.value.code == "PROVIDER_UNAVAILABLE"
    world["fake"].route("GET", "/v5/pins", 200, {"items": [], "bookmark": "repeat"})
    cursor = world["service"].pin_list(CLIENT, {})["next_cursor"]
    with pytest.raises(CommsError) as refused:
        world["service"].pin_list(CLIENT, {"cursor": cursor})
    assert refused.value.code == "PROVIDER_UNAVAILABLE"


def test_analytics_keep_only_metric_names_and_dates():
    metrics = {"IMPRESSION": 12, "read this": 3, "123456789": 1, "SAVE": 10**400}
    out = analytics(
        {"ALL": {"summary_metrics": metrics, "daily_metrics": [{"date": "bad string"}]}}
    )
    assert out["summary"] == {"IMPRESSION": 12}
    assert out["daily"][0]["date"] is None


def test_the_creative_types_are_pinterests():
    assert {"CTV_VIDEO", "SEARCH_TEXT_AD"} <= set(CREATIVE_TYPES)


# -- the description's layout ------------------------------------------------------------------


def test_a_description_is_posted_as_previewed_with_its_blank_lines(world):
    board, pin = world["seed"]
    raw = "Hand knotted.\\n\\nWool and silk."  # the two characters, as some clients send them
    args = {"account": "main", "board": board, **IMAGE, "description": raw}
    preview = _valid("pin_preview", world["service"].pin_preview(args))
    assert preview["untrusted_text"] == "Hand knotted.\n\nWool and silk."
    assert (preview["description_lines"], preview["description_paragraphs"]) == (2, 2)
    assert preview["description_warning"] is None
    out = world["service"].pin_create(
        CLIENT, {**args, "preview_digest": preview["preview_digest"], "request_id": _req()}
    )
    assert out["result"] == "SUCCEEDED"
    sent = json.loads(_posts(world, "/v5/pins")[-1].content)
    assert sent["description"] == "Hand knotted.\n\nWool and silk."
    world["service"].pin_update(CLIENT, {"account": "main", "pin": pin, "description": "a\r\n\r\nb",
                                         "request_id": _req()})  # fmt: skip
    assert json.loads(world["fake"].requests[-1].content)["description"] == "a\n\nb"
    world["service"].board_create(CLIENT, {"account": "main", "name": "B", "description": "a\\nb",
                                           "request_id": _req()})  # fmt: skip
    assert json.loads(world["fake"].requests[-1].content)["description"] == "a\nb"


def test_a_carousels_descriptions_are_laid_out_and_the_callers_arguments_kept(world):
    board, _ = world["seed"]
    images = [{"url": "https://cdn.example.com/1.jpg", "description": "a\\n\\nb"},
              {"url": "https://cdn.example.com/2.jpg"}]  # fmt: skip
    world["service"].pin_create(CLIENT, {"account": "main", "board": board, "kind": "carousel",
                                         "images": images, "request_id": _req()})  # fmt: skip
    items = json.loads(_posts(world, "/v5/pins")[-1].content)["media_source"]["items"]
    assert items[0]["description"] == "a\n\nb" and images[0]["description"] == "a\\n\\nb"


def test_a_block_of_lines_warns_and_an_empty_description_is_refused(world):
    board, _ = world["seed"]
    args = {"account": "main", "board": board, **IMAGE}
    preview = world["service"].pin_preview({**args, "description": "a\nb"})
    assert preview["description_warning"] == "NO_BLANK_LINES"
    with pytest.raises(CommsError) as refused:
        world["service"].pin_preview({**args, "description": "\\n"})
    assert refused.value.code == "INVALID_ARGUMENT"


# -- the video upload --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "result", "code"),
    [
        ("processing", "SUCCEEDED", None),
        ("succeeded", "SUCCEEDED", None),
        ("failed", "FAILED", "MEDIA_FAILED"),
        ("registered", "OUTCOME_UNKNOWN", None),
    ],
)
def test_an_ambiguous_upload_is_settled_by_the_medias_status(world, status, result, code):
    world["fake"].upload_status = 500
    world["fake"].route("GET", f"/v5/media/{MEDIA_ID}", 200, {"media_id": MEDIA_ID, "status": status})  # fmt: skip
    out = world["service"].video_upload(CLIENT, {"account": "main", "upload": "upl_" + "a" * 26,
                                                 "request_id": _req()}, b"x" * 9, "video/mp4")  # fmt: skip
    assert (out["result"], out["code"]) == (result, code)
    assert (out["media"] is not None) == (result == "SUCCEEDED")
    rows = world["conn"].execute("SELECT count(*) FROM pinterest_media").fetchone()[0]
    assert rows == (1 if result == "SUCCEEDED" else 0)


def test_a_refused_account_leaves_the_staged_file_usable(tmp_path):
    w = pn_world(tmp_path, writes=False)
    taken = []
    facades = SimpleNamespace(
        pinterest=lambda: w["service"],
        staged=SimpleNamespace(take=lambda *a: taken.append(a) or (b"x", "video/mp4")),
    )
    args = {"account": "main", "upload": "upl_" + "a" * 26, "request_id": _req()}
    with pytest.raises(CommsError) as refused:
        _Facades.pinterest_video_upload(facades, SimpleNamespace(client_ref=CLIENT), args)
    assert refused.value.code == "NOT_AUTHORIZED" and taken == []
    w["conn"].close()


def test_a_dropped_connection_after_the_upload_never_uploads_twice(world):
    def cut(request):
        raise httpx.ReadTimeout("cut", request=request)

    inner = world["fake"].handler
    sent = []

    def handler(request):
        if request.url.host.endswith("amazonaws.com"):
            sent.append(request)
            cut(request)
        return inner(request)

    world["adapters"].admin["pinterest"]._transport = httpx.MockTransport(handler)
    out = world["service"].video_upload(CLIENT, {"account": "main", "upload": "upl_" + "a" * 26,
                                                 "request_id": _req()}, b"x" * 9, "video/mp4")  # fmt: skip
    assert out["result"] == "SUCCEEDED" and len(sent) == 1  # the seed's media is `succeeded`
    account = store.account_by_alias(world["conn"], "main")
    assert store.media(world["conn"], out["media"], account.id).status == "succeeded"


def test_status_for_another_video_cannot_confirm_an_ambiguous_upload(world):
    world["fake"].upload_status = 500
    world["fake"].route(
        "GET", f"/v5/media/{MEDIA_ID}", 200, {"media_id": "1234", "status": "succeeded"}
    )
    args = {"account": "main", "upload": "upl_" + "b" * 26, "request_id": _req()}
    for replayed in (False, True):
        out = world["service"].video_upload(CLIENT, args, b"video", "video/mp4")
        assert out["result"] == "OUTCOME_UNKNOWN" and out["media"] is None
        assert out["replayed"] is replayed
    assert len(_posts(world, "/v5/media")) == len(_posts(world, "/")) == 1


def test_a_video_with_unconfirmed_status_cannot_be_previewed_as_ready(world):
    board, _ = world["seed"]
    args = {"account": "main", "upload": "upl_" + "b" * 26, "request_id": _req()}
    upload = world["service"].video_upload(CLIENT, args, b"video", "video/mp4")
    video = {
        "account": "main",
        "board": board,
        "kind": "video",
        "cover_url": "https://cdn.example.com/cover.jpg",
        "media": upload["media"],
    }
    for body in (
        {"media_id": "1234", "status": "succeeded"},
        {"media_id": MEDIA_ID, "status": []},
        {"status": "succeeded"},
    ):
        world["fake"].route("GET", f"/v5/media/{MEDIA_ID}", 200, body)
        preview = _valid("pin_preview", world["service"].pin_preview(video))
        assert preview["refusal"] == "PROVIDER_UNAVAILABLE"
        out = world["service"].pin_create(CLIENT, {**video, "request_id": _req()})
        assert (out["result"], out["code"]) == ("FAILED", "PROVIDER_UNAVAILABLE")
    assert _posts(world, "/v5/pins") == []

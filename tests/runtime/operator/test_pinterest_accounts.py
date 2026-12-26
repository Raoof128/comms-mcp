"""Proposed A50, plan PN-1: ``comms transport pinterest auth-url``, ``account add|list|remove``,
``token refresh`` and ``doctor`` (section 4.4). The OAuth code is exchanged under the stored app
secret, the access token is proved by ``GET /v5/user_account`` before it is active, both tokens
are staged, the ``pna_`` is recorded in one audited transaction, and no code, token, secret or
id leaves in a reply, an audit row or a log."""

import json
import logging
from datetime import timedelta
from types import MappingProxyType
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from comms.core import timeutil
from comms.core.credentials import active_credential
from comms.core.errors import CommsError
from comms.core.keys.secrets import SecretStoreError
from comms.core.storage.db import write_tx
from comms.runtime.operator import OperatorContext, operator_handler
from comms.runtime.operator.pinterest import PinterestOperator
from comms.transports.pinterest import store
from comms.transports.pinterest.config import AccountPolicy, PinterestSettings
from tests.core.campaign_helpers import NOW
from tests.runtime.test_pinterest_writes import MEDIA_ID, _req, _seed
from tests.transports.pinterest.fakes import (
    APP_ID,
    APP_SECRET,
    CODE,
    OTHER_REFRESH,
    OTHER_TOKEN,
    OTHER_USER_ID,
    REFRESH,
    TOKEN,
    USER_ID,
    FakePinterest,
)
from tests.transports.pinterest.world import CLIENT, pn_world

SETTINGS = PinterestSettings(
    APP_ID, "https://raoof128.github.io/comms-mcp/pinterest/", "main", 50,
    MappingProxyType({"main": AccountPolicy("Main"), "studio": AccountPolicy("Studio")}),
)  # fmt: skip
SECRETS = (TOKEN, OTHER_TOKEN, REFRESH, OTHER_REFRESH, APP_SECRET, CODE, USER_ID, OTHER_USER_ID)


@pytest.fixture
def world(daemon_world):
    daemon_world["run"]("cutover", "run")
    ctx, fake, reloads = daemon_world["ctx"], FakePinterest(), []
    operator = PinterestOperator(daemon_world["state"].conn, SETTINGS, transport=fake.transport())
    full = OperatorContext(
        writer=ctx.writer, store=ctx.store, clock=ctx.clock, legacy=ctx.legacy,
        secrets=daemon_world["state"].secrets, proofs=operator.proofs(), pinterest=operator,
        reload=lambda: reloads.append(1) or {"reloaded": True},
    )  # fmt: skip
    handle = operator_handler(full)
    run = lambda *words, **args: handle({"command": list(words), **args})
    run("credential", "set", purpose="pinterest-app-secret", value=APP_SECRET)
    return {**daemon_world, "fake": fake, "run": run, "reloads": reloads, "operator": operator}


def _leaks(world, reply, caplog):
    rows = world["state"].conn.execute("SELECT payload FROM audit_events").fetchall()
    surfaces = {"reply": json.dumps(reply), "audit": json.dumps(rows), "log": caplog.text}
    return [(where, s) for where, text in surfaces.items() for s in SECRETS if s in text]


def _sign_in(world, alias="main", code=CODE):
    """What the owner copies back: the address Pinterest redirected to, code and state in it."""
    url = world["run"]("transport", "pinterest", "auth-url", alias=alias)["url"]
    (state,) = parse_qs(urlsplit(url).query)["state"]
    return f"{SETTINGS.redirect_uri}?{urlencode({'code': code, 'state': state})}"


def _add(world, alias="main", value=None, verb="add"):
    value = _sign_in(world, alias) if value is None else value
    return world["run"]("transport", "pinterest", "account", verb, alias=alias, value=value)


def test_auth_url_names_the_app_and_the_scopes_without_network(world):
    reply = world["run"]("transport", "pinterest", "auth-url", alias="main")
    assert reply["url"].startswith("https://www.pinterest.com/oauth/?client_id=1234567&")
    assert "&state=" in reply["url"] and "pins%3Awrite" in reply["url"]
    assert set(reply) == {"alias", "url", "sandbox", "next"}
    assert world["fake"].requests == []


def test_account_add_exchanges_the_code_proves_the_token_and_registers(world, caplog):
    with caplog.at_level(logging.DEBUG):
        reply = _add(world)
    conn, secrets = world["state"].conn, world["state"].secrets
    assert reply["alias"] == "main" and reply["account"].startswith("pna_")
    assert reply["username"] == "raouf.pinner" and reply["reloaded"] is True
    assert reply["expires_at"] < reply["refresh_expires_at"]
    row = store.account_by_alias(conn, "main")
    assert row.ref == reply["account"] and row.user_id == USER_ID
    assert active_credential(conn, secrets, "pinterest-access-token.main") == TOKEN.encode()
    assert active_credential(conn, secrets, "pinterest-refresh-token.main") == REFRESH.encode()
    kinds = [k for (k,) in conn.execute("SELECT kind FROM audit_events ORDER BY chain_seq")]
    assert kinds[-3:] == [
        "admin.credential_rotation",
        "admin.credential_rotation",
        "admin.pinterest_account",
    ]
    assert _leaks(world, reply, caplog) == []
    paths = [r.url.path for r in world["fake"].requests]
    assert paths[0] == "/v5/oauth/token" and set(paths[1:]) == {"/v5/user_account"}


def test_without_the_app_secret_nothing_is_exchanged(daemon_world):
    daemon_world["run"]("cutover", "run")
    ctx, fake = daemon_world["ctx"], FakePinterest()
    operator = PinterestOperator(daemon_world["state"].conn, SETTINGS, transport=fake.transport())
    full = OperatorContext(writer=ctx.writer, store=ctx.store, clock=ctx.clock, legacy=ctx.legacy,
                           secrets=daemon_world["state"].secrets, proofs=operator.proofs(),
                           pinterest=operator)  # fmt: skip
    with pytest.raises(ValueError, match="app secret"):
        operator_handler(full)({"command": ["transport", "pinterest", "account", "add"],
                                "alias": "main", "value": CODE})  # fmt: skip
    assert fake.requests == []


def test_a_code_pinterest_refuses_adds_nothing(world):
    world["fake"].grant = {"code": 2, "message": "bad code"}
    with pytest.raises(ValueError, match="not added"):
        _add(world)
    conn = world["state"].conn
    assert store.account_by_alias(conn, "main") is None
    assert active_credential(conn, world["state"].secrets, "pinterest-access-token.main") is None


def test_one_pinterest_account_cannot_be_added_under_two_aliases(world):
    _add(world)
    with pytest.raises(ValueError, match="already added"):
        _add(world, alias="studio")
    with pytest.raises(ValueError, match="already added"):
        _add(world, alias="main")


def test_an_unconfigured_or_malformed_alias_is_refused(world):
    for alias in ("ghost", "keystone", "Main"):
        with pytest.raises(ValueError):
            _add(world, alias=alias)
    assert world["fake"].requests == []


def test_list_shows_refs_and_dates_never_ids(world):
    _add(world)
    reply = world["run"]("transport", "pinterest", "account", "list")
    assert [a["alias"] for a in reply["accounts"]] == ["main", "studio"]
    assert reply["accounts"][1] == {"alias": "studio", "account": None, "configured": True,
                                    "expires_at": None, "refresh_expires_at": None}  # fmt: skip
    assert USER_ID not in json.dumps(reply)


def test_refresh_persists_what_pinterest_returns(world, caplog):
    _add(world)
    world["fake"].grant = {"access_token": OTHER_TOKEN, "refresh_token": OTHER_REFRESH,
                           "expires_in": 2592000, "refresh_token_expires_in": 5184000,
                           "token_type": "bearer", "response_type": "refresh_token"}  # fmt: skip
    world["fake"].user_id[OTHER_TOKEN] = USER_ID  # the refreshed token names the same account
    with caplog.at_level(logging.DEBUG):
        reply = world["run"]("transport", "pinterest", "token", "refresh", alias="main")
    assert reply["results"][0]["refreshed"] is True and reply["results"][0]["refresh_token_rotated"]
    conn, secrets = world["state"].conn, world["state"].secrets
    assert active_credential(conn, secrets, "pinterest-access-token.main") == OTHER_TOKEN.encode()
    assert (
        active_credential(conn, secrets, "pinterest-refresh-token.main") == OTHER_REFRESH.encode()
    )
    exchanges = [r for r in world["fake"].requests if r.url.path == "/v5/oauth/token"]
    assert (
        b"grant_type=refresh_token" in exchanges[-1].content
        and REFRESH.encode() in exchanges[-1].content
    )
    assert _leaks(world, reply, caplog) == []
    # a refresh that answers no refresh token keeps the one it has
    world["fake"].grant = {"access_token": TOKEN, "expires_in": 2592000, "token_type": "bearer"}
    world["fake"].user_id[TOKEN] = USER_ID
    again = world["run"]("transport", "pinterest", "token", "refresh", all=True)
    assert again["results"][0]["refresh_token_rotated"] is False
    assert (
        active_credential(conn, secrets, "pinterest-refresh-token.main") == OTHER_REFRESH.encode()
    )


def test_a_refreshed_token_naming_another_account_is_not_activated(world):
    _add(world)
    world["fake"].grant = {"access_token": OTHER_TOKEN, "refresh_token": OTHER_REFRESH,
                           "expires_in": 2592000, "token_type": "bearer"}  # fmt: skip
    reply = world["run"]("transport", "pinterest", "token", "refresh", all=True)
    assert reply["results"][0]["refreshed"] is False
    conn, secrets = world["state"].conn, world["state"].secrets
    assert active_credential(conn, secrets, "pinterest-access-token.main") == TOKEN.encode()
    assert active_credential(conn, secrets, "pinterest-refresh-token.main") == REFRESH.encode()


def test_credential_rotate_for_an_access_token_must_name_the_registered_account(world):
    with pytest.raises(ValueError):  # not added yet: add it first
        world["run"]("credential", "rotate", purpose="pinterest-access-token.main", value=TOKEN)
    _add(world)
    with pytest.raises(ValueError):
        world["run"](
            "credential", "rotate", purpose="pinterest-access-token.main", value=OTHER_TOKEN
        )
    with pytest.raises(ValueError):
        world["run"]("credential", "set", purpose="pinterest-app-secret", value="short")


def test_remove_revokes_both_tokens_and_keeps_the_row_removed(world):
    added = _add(world)
    pending = _sign_in(world)
    reply = world["run"]("transport", "pinterest", "account", "remove", alias="main")
    assert reply["tokens_revoked"] == 2 and reply["account"] == added["account"]
    conn, secrets = world["state"].conn, world["state"].secrets
    assert store.account_by_alias(conn, "main") is None
    assert active_credential(conn, secrets, "pinterest-access-token.main") is None
    assert active_credential(conn, secrets, "pinterest-refresh-token.main") is None
    with pytest.raises(ValueError):
        world["run"]("transport", "pinterest", "account", "remove", alias="main")
    with pytest.raises(ValueError, match="auth-url"):
        _add(world, value=pending)


def test_doctor_reports_findings_and_probes_identity(world):
    before = world["run"]("transport", "pinterest", "doctor")["findings"]
    assert before == [{"alias": "main", "status": "FINDINGS", "codes": ["PN_ACCOUNT_UNREGISTERED"]},
                      {"alias": "studio", "status": "FINDINGS", "codes": ["PN_ACCOUNT_UNREGISTERED"]}]  # fmt: skip
    _add(world)
    after = world["run"]("transport", "pinterest", "doctor")["findings"]
    assert after[0] == {"alias": "main", "status": "OK", "codes": []}
    world["fake"].user_id[TOKEN] = OTHER_USER_ID
    mismatch = world["run"]("transport", "pinterest", "doctor")["findings"]
    assert mismatch[0]["codes"] == ["PN_IDENTITY_MISMATCH"]


# -- R-PN3: the sign-in belongs to the one the owner started -----------------------------------


def test_a_code_from_a_sign_in_the_owner_did_not_start_is_refused(world):
    good = _sign_in(world)
    planted = f"{SETTINGS.redirect_uri}?code={CODE}&state=somebody-elses-state"
    for value in (CODE, f"{SETTINGS.redirect_uri}?code={CODE}", planted, "https://[bad", "?code=a&code=b&state=c"):  # fmt: skip
        with pytest.raises(ValueError) as refused:
            _add(world, value=value)
        assert CODE not in str(refused.value) and "somebody" not in str(refused.value)
    with pytest.raises(ValueError, match="auth-url"):  # another alias's sign-in
        _add(world, alias="studio", value=good)
    assert world["fake"].requests == []  # nothing was exchanged
    assert _add(world, value=good)["account"].startswith("pna_")  # a mistake does not spend it


def test_a_sign_in_is_used_once_and_lapses(world):
    first = _sign_in(world)
    world["fake"].grant, grant = {"code": 2}, world["fake"].grant
    with pytest.raises(ValueError, match="not added"):
        _add(world, value=first)
    world["fake"].grant = grant
    with pytest.raises(ValueError, match="auth-url"):
        _add(world, value=first)
    operator = world["operator"]
    state = operator.begin("main", now=NOW)
    with pytest.raises(ValueError, match="auth-url"):
        operator.claim("main", state, now=NOW + timedelta(minutes=16))


def test_sign_in_requires_the_expected_redirect_and_unambiguous_parameters(world):
    good = _sign_in(world)
    query = urlsplit(good).query
    for malformed in (
        f"?{query}",
        f"https://unrelated.example/?{query}",
        good.replace("https://", "http://"),
        good.replace("/pinterest/", "/different/"),
        good + "#redirect",
        good + "&code=",
        good + "&state=",
        good + "&error=",
    ):
        with pytest.raises(ValueError) as refused:
            _add(world, value=malformed)
        assert CODE not in str(refused.value)
    assert not world["fake"].requests
    assert _add(world, value=good)["alias"] == "main"


def test_a_fresh_sign_in_replaces_the_previous_one(world):
    first, last = _sign_in(world), _sign_in(world)
    with pytest.raises(ValueError, match="auth-url"):
        _add(world, value=first)
    assert world["fake"].requests == []
    assert _add(world, value=last)["alias"] == "main"


def test_a_refused_sign_in_says_so(world):
    _sign_in(world)
    with pytest.raises(ValueError, match="did not grant"):
        _add(world, value=f"{SETTINGS.redirect_uri}?error=access_denied&state=x")


# -- R-PN3: the way back, and refreshing -------------------------------------------------------


def _expire(world, **days):
    row = store.account_by_alias(world["state"].conn, "main")
    with write_tx(world["state"].conn):
        for column, when in days.items():
            world["state"].conn.execute(
                f"UPDATE pinterest_accounts SET {column} = ? WHERE ref = ?",
                (timeutil.iso(world["ctx"].clock() + timedelta(days=when)), row.ref),
            )
    return row


def test_reauth_keeps_the_account_ref_and_moves_both_expiries(world, caplog):
    with pytest.raises(ValueError, match="account add"):
        _add(world, verb="reauth")
    added = _add(world)
    _expire(world, access_expires_at=-31, refresh_expires_at=-1)
    world["fake"].grant = {**world["fake"].grant, "access_token": OTHER_TOKEN,
                           "refresh_token": OTHER_REFRESH}  # fmt: skip
    with pytest.raises(ValueError, match="another Pinterest account"):
        _add(world, verb="reauth")
    conn, secrets = world["state"].conn, world["state"].secrets
    assert active_credential(conn, secrets, "pinterest-refresh-token.main") == REFRESH.encode()
    world["fake"].user_id[OTHER_TOKEN] = USER_ID
    with caplog.at_level(logging.DEBUG):
        reply = _add(world, verb="reauth")
    assert reply["account"] == added["account"] and reply["reloaded"] is True
    assert active_credential(conn, secrets, "pinterest-access-token.main") == OTHER_TOKEN.encode()
    assert (
        active_credential(conn, secrets, "pinterest-refresh-token.main") == OTHER_REFRESH.encode()
    )
    assert world["run"]("transport", "pinterest", "doctor")["findings"][0]["codes"] == []
    assert _leaks(world, reply, caplog) == []


def test_a_new_refresh_token_is_kept_when_pinterest_cannot_confirm_the_access_token(world):
    _add(world)
    world["fake"].grant = {**world["fake"].grant, "access_token": OTHER_TOKEN,
                           "refresh_token": OTHER_REFRESH}  # fmt: skip
    world["fake"].route("GET", "/v5/user_account", 503, {"code": 1})
    reply = world["run"]("transport", "pinterest", "token", "refresh", alias="main")
    assert reply["results"][0]["refreshed"] is False
    conn, secrets = world["state"].conn, world["state"].secrets
    assert active_credential(conn, secrets, "pinterest-access-token.main") == TOKEN.encode()
    assert (
        active_credential(conn, secrets, "pinterest-refresh-token.main") == OTHER_REFRESH.encode()
    )


def test_refresh_due_takes_what_is_near_or_past_expiry_while_it_can_be_refreshed(world):
    refresh = lambda: world["run"]("transport", "pinterest", "token", "refresh", due=True)
    world["run"]("credential", "revoke", purpose="pinterest-app-secret")
    assert refresh() == {"results": [], "reloaded": False}  # nothing due: no secret needed
    world["run"]("credential", "set", purpose="pinterest-app-secret", value=APP_SECRET)
    _add(world)
    assert refresh()["results"] == []
    for days in (9, -3):
        _expire(world, access_expires_at=days)
        assert [r["refreshed"] for r in refresh()["results"]] == [True]
    _expire(world, access_expires_at=-3, refresh_expires_at=-1)
    assert refresh()["results"] == []  # only a new sign-in helps: the doctor says so
    with pytest.raises(ValueError):
        world["run"]("transport", "pinterest", "token", "refresh", due=True, all=True)


def test_an_account_gone_from_comms_json_never_stops_the_others(world):
    _add(world)
    gone = PinterestSettings(APP_ID, SETTINGS.redirect_uri, None, 50,
                             MappingProxyType({"studio": AccountPolicy("Studio")}))  # fmt: skip
    world["operator"]._settings = gone
    found = {f["alias"]: f["codes"] for f in world["run"]("transport", "pinterest", "doctor")["findings"]}  # fmt: skip
    assert found["main"] == ["PN_ACCOUNT_UNCONFIGURED"]
    reply = world["run"]("transport", "pinterest", "token", "refresh", all=True)
    assert reply["results"] == [
        {"alias": "main", "refreshed": False, "reason": "not configured in comms.json"}
    ]


def test_doctor_names_a_rejected_token_a_silent_pinterest_and_a_missing_refresh_token(world):
    _add(world)
    codes = lambda: world["run"]("transport", "pinterest", "doctor")["findings"][0]["codes"]
    world["fake"].user_id.pop(TOKEN)
    assert codes() == ["PN_TOKEN_REJECTED"]
    world["fake"].route("GET", "/v5/user_account", 503, {"code": 1})
    assert codes() == ["PN_IDENTITY_UNCHECKED"]
    del world["fake"].routes[("GET", "/v5/user_account")]
    world["fake"].user_id[TOKEN] = USER_ID
    world["run"]("credential", "revoke", purpose="pinterest-refresh-token.main")
    assert codes() == ["PN_REFRESH_MISSING"]


def test_a_token_set_by_hand_moves_its_own_expiry(world):
    _add(world)
    _expire(world, access_expires_at=-1, refresh_expires_at=-1)
    world["run"]("credential", "rotate", purpose="pinterest-access-token.main", value=TOKEN)
    codes = lambda: world["run"]("transport", "pinterest", "doctor")["findings"][0]["codes"]
    assert codes() == ["PN_REFRESH_EXPIRED"]
    world["run"]("credential", "rotate", purpose="pinterest-refresh-token.main", value=REFRESH)
    assert codes() == []


def test_a_malformed_manual_refresh_token_cannot_displace_a_working_one(world):
    _add(world)
    purpose = "pinterest-refresh-token.main"
    for suffix in (" ", "\x00", "+"):
        with pytest.raises(ValueError, match="malformed"):
            world["run"]("credential", "rotate", purpose=purpose, value=REFRESH + suffix)
    conn, secrets = world["state"].conn, world["state"].secrets
    assert active_credential(conn, secrets, purpose) == REFRESH.encode()


def test_an_unreadable_refresh_token_does_not_abort_the_doctor_or_try_an_exchange(
    world, monkeypatch
):
    _add(world)
    secrets = world["state"].secrets
    original = secrets.get

    def read(purpose, version):
        if purpose == "pinterest-refresh-token.main":
            raise SecretStoreError("secret missing")
        return original(purpose, version)

    monkeypatch.setattr(secrets, "get", read)
    findings = world["run"]("transport", "pinterest", "doctor")["findings"]
    assert findings[0]["codes"] == ["PN_REFRESH_MISSING"]
    world["fake"].requests.clear()
    result = world["run"]("transport", "pinterest", "token", "refresh", all=True)
    assert result["results"][0]["refreshed"] is False
    assert world["fake"].requests == []


def test_a_late_identity_answer_cannot_unblock_a_mismatched_account(tmp_path, monkeypatch):
    from comms.transports.pinterest import accounts

    world = pn_world(tmp_path)
    registered = world["adapters"].pinterest
    runtime = registered.resolve("main", for_write=False)

    def interleaved_probe(api):
        # The first probe waits for I/O while the second receives a mismatched id.
        monkeypatch.setattr(accounts, "_read_profile", lambda _: ({}, OTHER_USER_ID, "other"))
        with pytest.raises(CommsError) as mismatch:
            registered.username(runtime, fresh=True)
        assert mismatch.value.code == "IDENTITY_MISMATCH"
        return {}, USER_ID, "main"

    monkeypatch.setattr(accounts, "_read_profile", interleaved_probe)
    try:
        with pytest.raises(CommsError) as late:
            registered.username(runtime, fresh=True)
        assert late.value.code == "IDENTITY_MISMATCH"
        assert registered.blocked("main")
    finally:
        registered.close()
        world["conn"].close()


def test_a_rejected_identity_check_invalidates_the_cached_identity(tmp_path):
    world = pn_world(tmp_path)
    registered = world["adapters"].pinterest
    runtime = registered.resolve("main", for_write=True)
    try:
        registered.username(runtime)
        del world["fake"].user_id[TOKEN]
        for fresh in (True, False):
            with pytest.raises(CommsError) as refused:
                registered.username(runtime, fresh=fresh)
            assert refused.value.code == "NOT_AUTHORIZED"
        world["fake"].user_id[TOKEN] = USER_ID
        assert registered.username(runtime)
    finally:
        registered.close()
        world["conn"].close()


@pytest.mark.parametrize("stage", ["registration", "status"])
def test_an_identity_mismatch_during_a_video_call_prevents_the_next_effect(tmp_path, stage):
    world = pn_world(tmp_path)
    fake, service = world["fake"], world["service"]
    board, _ = _seed(world)
    route = ("POST", "/v5/media") if stage == "registration" else ("GET", f"/v5/media/{MEDIA_ID}")
    respond = fake.routes[route]

    def interleaved_probe(request):
        fake.user_id[TOKEN] = OTHER_USER_ID
        with pytest.raises(CommsError) as mismatch:
            service.whoami({"account": "main"})
        assert mismatch.value.code == "IDENTITY_MISMATCH"
        return respond(request)

    fake.routes[route] = interleaved_probe
    try:
        result = service.video_upload(
            CLIENT,
            {"account": "main", "upload": "upl_" + "a" * 26, "request_id": _req()},
            b"test video",
            "video/mp4",
        )
        if stage == "registration":
            assert not any(r.url.host.endswith("amazonaws.com") for r in fake.requests)
        else:
            result = service.pin_create(
                CLIENT,
                {
                    "account": "main",
                    "board": board,
                    "kind": "video",
                    "media": result["media"],
                    "cover_url": "https://cdn.example.com/cover.jpg",
                    "request_id": _req(),
                },
            )
            assert not any(r.method == "POST" and r.url.path == "/v5/pins" for r in fake.requests)
        assert (result["result"], result["code"]) == ("FAILED", "IDENTITY_MISMATCH")
    finally:
        world["adapters"].pinterest.close()
        world["conn"].close()

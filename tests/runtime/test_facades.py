"""comms v0.3 Task D30 (prerequisite): every catalog tool reaches a real service through one
registry, so the CLI and MCP share one path."""

import os
from dataclasses import replace

import pytest

from comms.core import refs
from comms.core.delivery.commitment import commit_context
from comms.core.keys import rotate as rot
from comms.core.providers.protocols import ContextPage
from comms.mcp.catalog import TOOL_CATALOG
from comms.mcp.dispatch import AuthenticatedClient, Dispatcher
from comms.runtime import facades
from comms.runtime.facades import Services, build_registry
from comms.services.account import AccountService
from comms.services.campaigns import CampaignService
from comms.services.context import ContextEngine
from comms.services.directory import DirectoryService
from comms.services.groups import GroupService
from comms.services.handles import ContextHandles
from comms.services.identity import IdentityService
from comms.services.messages import MessageService
from tests.core import fakes
from tests.core.campaign_helpers import NOW
from tests.services.context_fixtures import Clock, Source
from tests.services.group_fixtures import fixtures, group_world
from tests.services.test_templates_media_account import WebhookState

CLIENT = AuthenticatedClient(client_ref="cli_" + "a" * 26, auth_kind="cml1")


@pytest.fixture
def world(tmp_path):
    w = group_world(tmp_path)
    for purpose in ("campaign-commit-key", "cursor-key"):
        rot.rotate(
            w["writer"], w["store"], purpose, material=os.urandom(32), prove=lambda m: None, now=NOW
        )
    w.update(dispatcher=_dispatcher(w, {"telegram_user": Source(),
                                        "telegram_bot": Source(provenance="telegram_local")}))  # fmt: skip
    return w


def _dispatcher(w, sources, *, actors=("telegram_bot", "telegram_user")):
    capability, executor, admins = fixtures(w)
    w["admins"] = admins
    conn = w["conn"]
    services = Services(
        conn=conn,
        capability=capability,
        context=ContextEngine(
            conn,
            sources,
            clock=lambda: NOW,
            monotonic=Clock(),
            capability=capability,
        ),
        handles=ContextHandles(conn, w["store"], clock=lambda: NOW),
        groups=GroupService(conn, capability, executor),
        messages=MessageService(conn, capability, executor),
        campaigns=CampaignService(
            w["writer"],
            executor,
            {"whatsapp": fakes.FakeWhatsApp(conn=conn)},
            commit=lambda: commit_context(w["writer"], w["store"]),
        ),
        directory=DirectoryService(w["writer"], executor),
        templates=None,
        media=None,
        account=AccountService(capability, webhooks=WebhookState()),
        identity=IdentityService(conn),
        actors=actors,
    )
    return Dispatcher(build_registry(services))


def _call(world, name, arguments):
    spec = next(s for s in TOOL_CATALOG if s.name == name)
    if spec.requires_request_id:
        arguments = {**arguments, "request_id": refs.mint("request")}
    return world["dispatcher"].call(CLIENT, name, arguments)


def test_every_catalog_service_is_registered():
    registry = build_registry(None)  # registration needs no services
    assert {s.service for s in TOOL_CATALOG} <= set(registry.names())


def test_campaign_and_directory_writes_reach_the_core(world):
    created = _call(world, "comms_campaign_create", {"title": "Nowruz"})
    assert created.error_code is None and created.structured["campaign"].startswith("cmp_")
    loc = _call(world, "comms_location_create", {"name": "Parramatta"})
    assert loc.structured["location"].startswith("loc_")
    listed = _call(world, "comms_campaign_list", {})
    assert [c["campaign"] for c in listed.structured["items"]] == [created.structured["campaign"]]


def test_group_reads_and_member_writes_resolve_the_group_ref(world):
    got = _call(world, "comms_group_get", {"group": world["grp"]})
    assert got.structured["group"] == world["grp"] and got.structured["name"] == "G"
    banned = _call(
        world, "comms_group_member_ban", {"group": world["grp"], "recipient": world["rcp"]}
    )
    assert banned.error_code is None and banned.structured["result"] == "SUCCEEDED"
    assert banned.structured["actor"] == "telegram_bot"
    missing = _call(world, "comms_group_get", {"group": "grp_" + "z" * 26})
    assert missing.error_code == "NOT_FOUND"


def test_message_send_as_me(world):
    sent = _call(
        world,
        "comms_message_send",
        {"group": world["grp"], "text": "Salaam", "actor": "telegram_user"},
    )
    assert sent.error_code is None and sent.structured["actor"] == "telegram_user"
    assert sent.structured["message"].startswith("cmg_")


def test_context_pages_through_client_bound_cursors(world):
    first = _call(world, "comms_context_recent", {"group": world["grp"], "limit": 3})
    token = first.structured["next_cursor"]
    assert first.error_code is None and token.startswith("cur_")
    second = _call(world, "comms_context_page", {"cursor": token})
    assert second.error_code is None and second.structured["items"]
    ids = {i["message_ref"] for i in first.structured["items"]}
    assert ids.isdisjoint({i["message_ref"] for i in second.structured["items"]})
    other = AuthenticatedClient(client_ref="cli_" + "b" * 26, auth_kind="cml1")
    stolen = world["dispatcher"].call(other, "comms_context_page", {"cursor": token})
    assert stolen.error_code == "STALE_HANDLE"  # a cursor is bound to its client


def _refs(result):
    assert result.error_code is None, result.error_code
    return [i["message_ref"] for i in result.structured["items"]]


def test_a_member_list_cursor_reaches_the_next_page(world):
    """The cursor was accepted and dropped: every page was page one, for ever."""
    first = _call(world, "comms_group_members_list", {"group": world["grp"]})
    token = first.structured["next_cursor"]
    again = {"group": world["grp"], "cursor": token}
    second = _call(world, "comms_group_members_list", again)
    paged = _call(world, "comms_context_page", {"cursor": token})
    assert set(_refs(first)).isdisjoint(_refs(second)) and _refs(second) == _refs(paged)


class _CutAdmins(Source):
    """A source whose page budget leaves one admin for the next page."""

    def read(self, query):
        page = super().read(query)
        if query.kind != "admins":
            return page
        given = int(query.args.get("cursor", 0))
        role = ("creator", "admin")[given]
        return ContextPage(({**page.items[0], "role": role},), page.provenance,
                           "1" if given == 0 else None)  # fmt: skip


def test_an_admin_list_that_was_cut_reaches_its_next_page(world):
    """The cursor was dropped: a list cut by the page budget looked complete."""
    world["dispatcher"] = _dispatcher(world, {"telegram_user": _CutAdmins()},
                                      actors=("telegram_user",))  # fmt: skip
    first = _call(world, "comms_group_admins_list", {"group": world["grp"]})
    assert [i["role"] for i in first.structured["items"]] == ["creator"]
    token = first.structured["next_cursor"]
    assert token.startswith("cur_")
    second = _call(world, "comms_context_page", {"cursor": token})
    assert second.error_code is None and second.structured["next_cursor"] is None
    assert [i["role"] for i in second.structured["items"]] == ["admin"]


class _CutWindow(Source):
    """A source that left the far ends of a window out."""

    def read(self, query):
        return replace(super().read(query), truncated=query.kind == "around")


@pytest.mark.parametrize("tool", ["comms_context_around_message", "comms_message_context"])
@pytest.mark.parametrize("source", [Source, _CutWindow])
def test_a_window_says_whether_it_was_cut(world, tool, source):
    world["dispatcher"] = _dispatcher(world, {"telegram_user": source()}, actors=("telegram_user",))
    recent = _call(world, "comms_context_recent", {"group": world["grp"]})
    message = {"group": world["grp"], "message": recent.structured["items"][0]["message_ref"]}
    window = _call(world, tool, message)
    assert window.error_code is None
    assert window.structured["truncated"] is (source is _CutWindow)
    one = _call(world, "comms_message_get", message)  # one message has no far end
    assert one.error_code is None and "truncated" not in one.structured


def test_recent_and_thread_take_their_cursor_back(world):
    query = {"group": world["grp"], "limit": 3}
    first = _call(world, "comms_context_recent", query)
    token = first.structured["next_cursor"]
    second = _call(world, "comms_context_recent", {**query, "cursor": token})
    assert set(_refs(first)).isdisjoint(_refs(second))
    other_size = {**query, "limit": 5, "cursor": token}
    assert _call(world, "comms_context_recent", other_size).error_code == "STALE_HANDLE"
    wrong_kind = {"group": world["grp"], "cursor": token}
    assert _call(world, "comms_group_members_list", wrong_kind).error_code == "STALE_HANDLE"
    thread = _call(world, "comms_context_thread", {**query, "message": _refs(first)[0]})
    rest = _call(world, "comms_context_page", {"cursor": thread.structured["next_cursor"]})
    assert set(_refs(thread)).isdisjoint(_refs(rest))


def test_a_cut_part_of_the_group_context_can_be_resumed(world):
    got = _call(world, "comms_context_get",
                {"group": world["grp"], "include": ["messages", "members"], "message_limit": 3})  # fmt: skip
    assert got.error_code is None
    for part in ("messages", "members"):
        token = got.structured[part]["next_cursor"]
        assert _call(world, "comms_context_page", {"cursor": token}).error_code is None


def test_capability_and_identity(world):
    matrix = _call(world, "comms_capability_for_group", {"group": world["grp"]})
    assert set(matrix.structured["actors"]) == {"telegram_bot", "telegram_user"}
    inspected = _call(world, "comms_admin_identity_inspect", {"ref": world["grp"]})
    assert inspected.structured["identities"] == [{"transport": "telegram", "identity": "-77"}]


def test_every_tool_is_offered():
    """Catalog amendment G8 retired NOT_OFFERED: no tool answers a constant refusal."""
    assert not hasattr(facades, "NOT_OFFERED")


def _minimal(world, spec):
    """A schema-valid argument set built from the required properties."""
    values = {
        "group": world["grp"],
        "recipient": world["rcp"],
        "media": "med_" + "a" * 26,
        "topic": "top_" + "a" * 26,
        "message": "cmg_" + "a" * 26,
        "to_group": world["grp"],
        "location": "loc_" + "a" * 26,
        "title": "T",
        "kind": "supergroup",
        "file": "f",
        "mime": "image/png",
    }
    return {k: values[k] for k in spec.input_schema.get("required", []) if k in values}


def test_a_read_falls_back_to_the_bot_when_the_user_has_no_context_source(world):
    """D39-PRE E11c found: the facade kept its own copy of the reader rule, without the
    engine's source check, so a user capability without a user source answered NOT_CONFIGURED."""
    world["dispatcher"] = _dispatcher(world, {"telegram_bot": Source(provenance="telegram_local")})
    page = _call(world, "comms_context_recent", {"group": world["grp"], "limit": 3})
    assert page.error_code is None
    assert {i["source"] for i in page.structured["items"]} == {"telegram_local"}

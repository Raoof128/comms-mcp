"""R-TG5: a refusal Telegram names is a failure with a reason, a write that never left is not
"unknown", a silently dropped link is noticed, and an upload has one deadline."""

import inspect

import pytest
from telethon import errors
from telethon.network import mtprotosender
from telethon.tl import types

from comms.core.providers.capability import Capability as C
from comms.transports.telegram.bot.classify import classify_admin, classify_send
from comms.transports.telegram.bot.http import BotResponse
from comms.transports.telegram.telegram import telethon_adapter as ta
from comms.transports.telegram.telegram.mtproto_refusals import _DISCONNECTED
from comms.transports.telegram.user.send import send
from tests.telegram.fake_client import FakeClient

SEND = "messages.SendMessageRequest"
PEER = types.InputPeerSelf()
CLOSED = ConnectionError(_DISCONNECTED)


async def _started(tmp_path, script=None):
    fake = FakeClient(script)
    session = ta.TelethonSession(
        ta.TelegramConfig(api_id=1, session_dir=tmp_path / "s"),
        api_hash="0" * 32,
        client_factory=lambda *a, **k: fake,
    )
    await session.start()
    fake.calls.clear()
    return session, fake


@pytest.mark.parametrize(
    ("refusal", "outcome", "code"),
    [
        (errors.MessageTooLongError(None), "refused", "INVALID_ARGUMENT"),
        (errors.ChatWriteForbiddenError(None), "refused", "NOT_AUTHORIZED"),
        (errors.ChatSendPlainForbiddenError(None), "refused", "NOT_AUTHORIZED"),
        (errors.TopicDeletedError(None), "refused", "NOT_FOUND"),
        (errors.BadRequestError(None, "TOPIC_CLOSED"), "refused", "NOT_AUTHORIZED"),
        (errors.BadRequestError(None, "SOMETHING_NEW"), "failed", None),  # unnamed: unknown
    ],
)
async def test_a_send_refusal_carries_its_reason(tmp_path, refusal, outcome, code):
    session, fake = await _started(tmp_path, {SEND: refusal})
    attempt = await session.send_text_once(PEER, "hi", 5, timeout=5)
    assert (attempt.outcome, attempt.code) == (outcome, code) and fake.calls == [SEND]
    await session.stop()


@pytest.mark.parametrize(
    ("refusal", "expected"),
    [
        (errors.MessageNotModifiedError(None), ("SUCCEEDED", None)),
        (errors.MessageIdInvalidError(None), ("FAILED", "TARGET_NOT_FOUND")),
        (errors.MessageEditTimeExpiredError(None), ("FAILED", "NOT_AUTHORIZED")),
        (errors.MessageAuthorRequiredError(None), ("FAILED", "NOT_AUTHORIZED")),
        (errors.BadRequestError(None, "SOMETHING_NEW"), ("OUTCOME_UNKNOWN", None)),
        (CLOSED, ("FAILED", "PROVIDER_UNAVAILABLE")),
        (ConnectionError("reset by peer"), ("OUTCOME_UNKNOWN", None)),
    ],
)
async def test_an_edit_refusal_is_named(tmp_path, refusal, expected):
    session, fake = await _started(tmp_path, {"messages.EditMessageRequest": refusal})
    fake.session.remember(types.InputPeerChannel(channel_id=77, access_hash=1))
    spec = {"message_id": 7, "text": "x"}
    result = await session.admin_request(C.MESSAGE_EDIT, "channel", 77, spec, timeout=5)
    assert (result.outcome, result.code) == expected
    await session.stop()


async def test_a_send_on_a_closed_link_is_unsent_and_never_unknown(tmp_path):
    session, fake = await _started(tmp_path, {SEND: CLOSED})
    delivered = await send(session, PEER, "42", "hi", 5)
    assert delivered.kind.name == "FAILED_TRANSIENT" and fake.calls == [SEND]
    await session.stop()


async def test_a_drop_after_an_ambiguous_attempt_stays_unknown(tmp_path):
    session, _fake = await _started(tmp_path, {SEND: [ConnectionError("reset"), CLOSED]})
    delivered = await send(session, PEER, "42", "hi", 5)
    assert delivered.kind.name == "OUTCOME_UNKNOWN"  # the first copy may have arrived
    await session.stop()


def test_the_unsent_proof_matches_this_telethon():
    """The message is raised before anything is queued; an upgrade that moves it fails here."""
    source = inspect.getsource(mtprotosender.MTProtoSender.send)
    raised = source.index(f"raise ConnectionError('{_DISCONNECTED}')")
    assert raised < source.index("_send_queue.append")


async def test_a_silently_dropped_link_is_noticed_and_reopened(tmp_path):
    session, fake = await _started(tmp_path)
    fake.connected = False  # Telethon gave up on an unanswered ping; nothing raised
    assert session.readiness() == "TELEGRAM_UNAVAILABLE" and not session.link_up()
    attempt = await session.send_text_once(PEER, "hi", 5, timeout=5)
    assert attempt.outcome == "sent" and fake.connected  # reopened first, then sent once
    assert fake.calls.count(SEND) == 1
    await session.stop()


async def test_every_part_of_an_upload_shares_one_deadline(tmp_path, monkeypatch):
    session, fake = await _started(tmp_path)
    monkeypatch.setattr(ta, "UPLOAD_S", 0.0)
    assert await session.upload_parts(b"x" * 10, name="a.txt", timeout=5) is None
    assert fake.calls == []
    assert ta.UPLOAD_S < 90  # the caller's own deadline
    await session.stop()


def _refused(description, code=400):
    envelope = {"ok": False, "error_code": code, "description": description}
    return BotResponse(code, envelope)


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("message to edit not found", ("FAILED", "TARGET_NOT_FOUND")),
        ("message can't be deleted for everyone", ("FAILED", "NOT_AUTHORIZED")),
        ("not enough rights to manage pinned messages in the chat", ("FAILED", "NOT_AUTHORIZED")),
        ("message is too long", ("FAILED", "INVALID_ARGUMENT")),
        ("something new", ("OUTCOME_UNKNOWN", None)),
        (
            (
                "message is not modified: specified new message content and reply markup are"
                " exactly the same as a current content and reply markup of the message"
            ),
            ("SUCCEEDED", None),
        ),
    ],
)
def test_the_bot_names_message_refusals(description, expected):
    result = classify_admin(_refused(f"Bad Request: {description}"))
    assert (result.outcome, result.code) == expected


def test_a_reply_to_a_deleted_message_is_a_final_refusal():
    outcome = _refused("Bad Request: message to be replied not found")
    assert classify_send(outcome).kind.name == "FAILED_PERMANENT"

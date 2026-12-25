"""Audit fixes for the user actor: no silent truncation, honest failure codes, one upload
deadline. The sessions here are stubs; the real TL paths are covered beside this file."""

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from comms.core.providers.capability import Capability as C
from comms.core.providers.protocols import ContextQuery, ProviderTarget, SemanticOperation
from comms.transports.telegram.telegram.send_attempt import SendAttempt
from comms.transports.telegram.user import admin as admin_module
from comms.transports.telegram.user.admin import UserAdmin
from comms.transports.telegram.user.context import UserContext

NOW = datetime(2026, 9, 25, tzinfo=UTC)
SUPER = ProviderTarget("telegram", "telegram_user", "dst_s", "-1000000000077")
WIDE = "\U0001f600" * 256  # a name at its ceiling, four bytes a codepoint


def _view(mid, text="hi"):
    return SimpleNamespace(
        message_id=mid, sent_at="2026-09-24T12:00:00Z", outgoing=False, text=text,
        sender_kind="user", sender=("user", 42), sender_display_name="Ali", post_author=None,
        forum_topic=False, reply_to_id=None, has_media=False, media_kind=None, edited=False,
        media_facts=None,
    )  # fmt: skip


class _Reads:
    """A session stub: each read answers from ``answers[name]`` and records its arguments."""

    def __init__(self, **answers):
        self.answers, self.calls = answers, []

    def readiness(self):
        return None

    def __getattr__(self, name):
        answer = self.__dict__["answers"][name]

        async def call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return answer(*args, **kwargs) if callable(answer) else answer

        return call


def _read(session, kind, args=None):
    source = UserContext(session, run=asyncio.run, clock=lambda: NOW)
    return source.read(ContextQuery(SUPER, kind, dict(args or {})))


# -- threads ----------------------------------------------------------------------------------


def test_a_thread_pages_by_the_oldest_reply():
    session = _Reads(fetch_replies=lambda *a, **k: [_view(41), _view(40)])
    page = _read(session, "thread", {"message_id": 29, "limit": 2})
    assert page.next_cursor == "40"
    _read(session, "thread", {"message_id": 29, "limit": 2, "cursor": page.next_cursor})
    assert session.calls[-1][2]["offset_id"] == 40


@pytest.mark.parametrize("replies", [[], [_view(31), _view(30)]], ids=["empty", "at-the-root"])
def test_a_thread_with_nothing_older_has_no_cursor(replies):
    page = _read(_Reads(fetch_replies=replies), "thread", {"message_id": 29})
    assert page.next_cursor is None


# -- cut text ---------------------------------------------------------------------------------


def test_a_cut_text_says_so():
    session = _Reads(fetch_history=([_view(2, "x" * 5000), _view(1)], None))
    long, short = _read(session, "recent").items
    assert long["truncated"] is True and len(long["untrusted"]["text"]) == 4096
    assert "truncated" not in short


# -- the page budget never skips a row ---------------------------------------------------------


def test_members_left_out_by_the_budget_are_on_the_next_page():
    every = [(uid, "member", WIDE) for uid in range(1, 101)]

    def participants(*_peer, offset, limit, timeout):
        rows = every[offset : offset + limit]
        return rows, (offset + limit if offset + limit < len(every) else None)

    seen, cursor = [], None
    while True:
        args = {"limit": 100, **({"cursor": cursor} if cursor else {})}
        page = _read(_Reads(fetch_participants=participants), "members", args)
        seen += [i["user_id"] for i in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break
    assert seen == list(range(1, 101))


def test_admins_left_out_by_the_budget_are_on_the_next_page():
    rows = [(uid, "admin", WIDE) for uid in range(1, 101)]
    seen, cursor = [], None
    while True:
        page = _read(_Reads(fetch_admins=rows), "admins", {"cursor": cursor} if cursor else {})
        seen += [i["user_id"] for i in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break
        assert cursor == str(len(seen))
    assert seen == list(range(1, 101))


def test_a_cut_window_keeps_the_anchor_and_its_nearest_neighbours():
    """The window arrives newest first: cutting its tail lost the message that was asked for."""
    views = [_view(mid, "x" * 4096) for mid in range(30, 0, -1)]
    query = {"message_id": 15, "before": 14, "after": 15}
    page = _read(_Reads(fetch_history=(views, None)), "around", query)
    ids = [i["message_id"] for i in page.items]
    assert page.truncated is True  # R-CAT2: a cut window says so
    assert 15 in ids and len(ids) < 30
    assert ids == list(range(ids[0], ids[-1] - 1, -1)) and abs((ids[0] - 15) - (15 - ids[-1])) <= 1


def test_a_window_that_fits_is_not_truncated():
    session = _Reads(fetch_history=([_view(6), _view(5), _view(4)], None))
    assert _read(session, "around", {"message_id": 5}).truncated is False


def _date(n):
    return datetime.fromtimestamp(1_700_000_000 + n, UTC)


def _invites():
    rows = [
        SimpleNamespace(
            link=f"https://t.me/+{n}{WIDE}", usage=0, usage_limit=None, expire_date=None,
            revoked=False, permanent=False, request_needed=False, requested=None, title=WIDE,
            date=_date(n),
        )
        for n in range(100)
    ]  # fmt: skip
    return (rows, None), lambda last: [1_700_000_000 + last, rows[last].link]


def _join_requests():
    rows = [(n + 1, _date(n), WIDE) for n in range(100)]
    return (rows, None), lambda last: [1_700_000_000 + last, last + 1]


def _topics():
    rows = [
        SimpleNamespace(
            id=n + 1, closed=False, pinned=False, hidden=False, title=WIDE, date=_date(n),
            top_message=1000 + n,
        )
        for n in range(100)
    ]  # fmt: skip
    return (rows, None), lambda last: [1_700_000_000 + last, 1000 + last, last + 1]


def _admin_log():
    rows = [(5000 - n, _date(n), 42, "A" * 1000) for n in range(100)]
    return rows, lambda last: [5000 - last, 0]


@pytest.mark.parametrize(
    ("kind", "method", "make"),
    [
        ("invites", "exported_invites", _invites),
        ("join_requests", "join_requests", _join_requests),
        ("topics", "forum_topics", _topics),
        ("admin_log", "admin_log", _admin_log),
    ],
)
def test_a_cut_list_resumes_at_the_first_row_left_out(kind, method, make):
    answer, resume = make()
    page = _read(_Reads(**{method: answer}), kind, {"limit": 100})
    kept = len(page.items)
    assert 0 < kept < 100
    assert page.next_cursor is not None
    assert json.loads(page.next_cursor) == resume(kept - 1)


# -- send refusals keep their reason ------------------------------------------------------------


class _Sends:
    def __init__(self, attempt):
        self.attempt = attempt

    def input_peer(self, *_peer):
        return object()

    async def send_text_once(self, *_a, **_k):
        return self.attempt


def _invoke(session, capability, args):
    admin = UserAdmin(session, run=asyncio.run, clock=lambda: NOW)
    return admin.invoke(SemanticOperation(capability, args), SUPER, "cd" * 32)


def _attempt(outcome, **extra):
    """A ``SendAttempt`` as the adapter will give it, ``code`` included."""
    return SimpleNamespace(outcome=outcome, message_id=None, retry_after=None, **extra)


@pytest.mark.parametrize(
    ("attempt", "code", "detail"),
    [
        (_attempt("refused", code="INVALID_ARGUMENT"), "INVALID_ARGUMENT", {}),
        (_attempt("refused", code="NOT_AUTHORIZED"), "NOT_AUTHORIZED", {}),
        (SendAttempt("refused"), "NOT_AUTHORIZED", {}),
        (SendAttempt("flood", retry_after=7), "RATE_LIMITED", {"retry_after": 7}),
        (SendAttempt("flood"), "PROVIDER_UNAVAILABLE", {}),
        (SendAttempt("unsent"), "PROVIDER_UNAVAILABLE", {}),
        (SendAttempt("refused", code="NOT_FOUND"), "NOT_FOUND", {}),
    ],
)
def test_a_failed_send_names_why(attempt, code, detail):
    result = _invoke(_Sends(attempt), C.MESSAGE_SEND, {"text": "hi"})
    assert (result.outcome, result.code, dict(result.detail or {})) == ("FAILED", code, detail)


# -- one upload deadline ------------------------------------------------------------------------


class _Stuck:
    """Parts that never finish; a send after them would be a second bug."""

    def input_peer(self, *_peer):
        return object()

    async def prepare_media(self, *_a, **_k):
        await asyncio.sleep(30)

    async def upload_media_self(self, *_a, **_k):
        await asyncio.sleep(30)


@pytest.mark.parametrize(
    ("capability", "args"),
    [
        (C.MESSAGE_SEND_MEDIA, {"kind": "document", "data": b"x", "mime": "text/plain"}),
        (C.MEDIA_UPLOAD, {"kind": "document", "data": b"x", "mime": "text/plain"}),
    ],
)
def test_an_unfinished_upload_is_a_plain_failure(monkeypatch, capability, args):
    monkeypatch.setattr(admin_module, "UPLOAD_DEADLINE_S", 0.05)
    target = SUPER
    if capability is C.MEDIA_UPLOAD:
        target = ProviderTarget("telegram", "telegram_user", "loc", "account")
    admin = UserAdmin(_Stuck(), run=asyncio.run, clock=lambda: NOW)
    result = admin.invoke(SemanticOperation(capability, args), target, "cd" * 32)
    assert (result.outcome, result.code) == ("FAILED", "PROVIDER_UNAVAILABLE")


def test_the_upload_deadline_is_inside_the_thread_timeout():
    assert admin_module.UPLOAD_DEADLINE_S < 120

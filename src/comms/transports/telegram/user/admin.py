"""MTProto ``AdminOperations`` (comms v0.3 Tasks C18–C19; A27, A41), plus ``group.create``
(no destination) and the bounded admin-log read.

``invoke`` validates the arguments with the pure request tables, then asks the adapter for one
administrative RPC (``admin_request``) on the session's loop through the injected ``run``. A
saga (``member.remove``) is never one call here; the executor runs its steps (D4). A private
chat is not a group. MTProto admin RPCs carry no idempotency key, so ``op_key`` is not sent —
except ``message.send`` (D14), whose ``random_id`` is derived from it (A20) and which runs
through ``user.send`` with its one reconciliation.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Mapping
from datetime import datetime
from typing import Any, Protocol

from comms.core.delivery.transport import DeliveryResult, ResultKind
from comms.core.providers.capability import Capability
from comms.core.providers.protocols import (
    ProviderResult,
    ProviderTarget,
    SemanticOperation,
)
from comms.core.providers.semantics import SEMANTICS
from comms.transports.telegram.peers import unmark_chat_id
from comms.transports.telegram.telegram.errors import GatewayError
from comms.transports.telegram.telegram.send_attempt import SendRefused
from comms.transports.telegram.user.admin_chat import CHAT_SPECS, group_create
from comms.transports.telegram.user.admin_members import MEMBER_SPECS
from comms.transports.telegram.user.admin_messages import MESSAGE_SPECS, media_upload
from comms.transports.telegram.user.send import (
    Forwarder,
    TextSender,
    forward,
    random_id_for,
    send,
    send_media,
)

__all__ = ["UserAdmin"]

ACTOR = "telegram_user"
ADMIN_TIMEOUT_S = 15.0
# The whole of an upload, parts and all: inside TelethonThread.run's 120 s, so an unfinished
# one is a known failure (nothing names the file yet) rather than an unknown outcome.
UPLOAD_DEADLINE_S = 90.0
_REFUSED_CODES = frozenset({"INVALID_ARGUMENT", "NOT_AUTHORIZED", "NOT_FOUND"})
_ONCE = frozenset({"send_text_once", "send_media_once", "forward_once"})
_SPECS: Mapping[Capability, Callable[[Mapping[str, Any]], dict[str, Any]]] = {
    **MEMBER_SPECS,
    **CHAT_SPECS,
    **MESSAGE_SPECS,
}
assert all(not SEMANTICS[(c, ACTOR)].steps for c in _SPECS)  # no saga is ever one call


class AdminSession(TextSender, Forwarder, Protocol):
    def input_peer(self, peer_type: str, peer_id: int) -> Any: ...

    async def admin_request(
        self,
        capability: Capability,
        peer_type: str,
        peer_id: int,
        spec: Mapping[str, Any],
        *,
        timeout: float,
    ) -> ProviderResult: ...

    async def set_chat_photo(
        self, peer_type: str, peer_id: int, data: bytes, *, timeout: float
    ) -> ProviderResult: ...

    async def upload_media_self(
        self, spec: Mapping[str, Any], *, timeout: float
    ) -> ProviderResult: ...

    async def prepare_media(
        self, spec: Mapping[str, Any], *, timeout: float
    ) -> Any: ...  # A47: an InputMedia, or a ProviderResult refusal

    async def send_media_once(
        self, peer: Any, media: Any, caption: str, random_id: int, *, timeout: float,
        options: Mapping[str, Any] | None = None,
    ) -> Any: ...  # fmt: skip


Runner = Callable[[Coroutine[Any, Any, Any]], Any]


class _Noting:
    """The session for one keyed send, remembering why Telegram refused it: a
    ``DeliveryResult`` carries no reason."""

    def __init__(self, session: Any) -> None:
        self._session, self.code = session, None

    def __getattr__(self, name: str) -> Any:
        call = getattr(self._session, name)
        if name not in _ONCE:
            return call

        async def once(*args: Any, **kwargs: Any) -> Any:
            attempt = await call(*args, **kwargs)
            self.code = getattr(attempt, "code", None)
            return attempt

        return once


async def _uploading(upload: Coroutine[Any, Any, Any]) -> Any:
    try:
        return await asyncio.wait_for(upload, UPLOAD_DEADLINE_S)
    except TimeoutError:
        return ProviderResult("FAILED", "PROVIDER_UNAVAILABLE")  # no message was created


class UserAdmin:
    operations = frozenset(_SPECS)

    def __init__(
        self, session: AdminSession, *, run: Runner, clock: Callable[[], datetime]
    ) -> None:
        self._session, self._run, self._clock = session, run, clock

    def __repr__(self) -> str:
        return "UserAdmin(<redacted>)"

    def validate(self, op: SemanticOperation, target: ProviderTarget) -> None:
        self._request(op, target)

    def _request(self, op: SemanticOperation, target: ProviderTarget) -> tuple[Any, str, int]:
        if target.actor != ACTOR:
            raise ValueError("not a telegram_user destination")
        if op.capability is Capability.GROUP_CREATE:  # G7: made from the account, no group
            if target.identity != "account":
                raise ValueError("a group is created from the account")
            return group_create(op.args), "none", 0
        if op.capability is Capability.MEDIA_UPLOAD:  # A47 (H5): to the account itself
            if target.identity != "account":
                raise ValueError("media is uploaded to the account")
            return media_upload(op.args), "none", 0
        build = _SPECS.get(op.capability)
        if build is None:
            raise NotImplementedError("the user actor does not perform this operation as one call")
        spec = build(op.args)
        peer_type, peer_id = unmark_chat_id(target.identity)
        if (peer_type == "user") != (op.capability is Capability.MESSAGE_MARK_READ):
            # A47: mark-read is a person's conversation, and every other write is a group's
            raise ValueError("a private chat is not a group")
        return spec, peer_type, peer_id

    def invoke(self, op: SemanticOperation, target: ProviderTarget, op_key: str) -> ProviderResult:
        spec, peer_type, peer_id = self._request(op, target)
        if op.capability is Capability.MESSAGE_SEND:
            return self._send(spec, peer_type, peer_id, target.identity, op_key)
        if op.capability is Capability.MESSAGE_FORWARD:
            return self._forward(spec, peer_type, peer_id, target.identity, op_key)
        if op.capability is Capability.MESSAGE_SEND_MEDIA:
            return self._send_media(spec, peer_type, peer_id, target.identity, op_key)
        if op.capability is Capability.GROUP_CREATE:
            return self.create_group(op.args)
        if op.capability is Capability.MEDIA_UPLOAD:
            return self._run(  # type: ignore[no-any-return]
                _uploading(self._session.upload_media_self(spec, timeout=ADMIN_TIMEOUT_S))
            )
        if op.capability is Capability.CHAT_SET_PHOTO:  # G8: uploaded in parts, then set
            return self._run(  # type: ignore[no-any-return]
                self._session.set_chat_photo(
                    peer_type, peer_id, spec["photo"], timeout=ADMIN_TIMEOUT_S
                )
            )
        return self._run(  # type: ignore[no-any-return]
            self._session.admin_request(
                op.capability, peer_type, peer_id, spec, timeout=ADMIN_TIMEOUT_S
            )
        )

    def _send(
        self, spec: Mapping[str, Any], peer_type: str, peer_id: int, chat: str, op_key: str
    ) -> ProviderResult:
        try:
            peer = self._session.input_peer(peer_type, peer_id)
        except GatewayError:
            return ProviderResult("FAILED", "PROVIDER_UNAVAILABLE")  # provably unsent
        session: Any = _Noting(self._session)
        delivered: DeliveryResult = self._run(
            send(
                session,
                peer,
                chat,
                spec["text"],
                random_id_for(op_key),
                reply_to=spec.get("reply_to_message_id"),
                options=spec.get("options"),
            )
        )
        return _sent(delivered, session.code)

    def _forward(
        self, spec: Mapping[str, Any], peer_type: str, peer_id: int, chat: str, op_key: str
    ) -> ProviderResult:
        """One keyed forward into this group (G7); both peers resolved before anything is sent."""
        try:
            to_peer = self._session.input_peer(peer_type, peer_id)
            from_peer = self._session.input_peer(*unmark_chat_id(spec["from_chat"]))
        except GatewayError:
            return ProviderResult("FAILED", "PROVIDER_UNAVAILABLE")  # provably unsent
        session: Any = _Noting(self._session)
        delivered: DeliveryResult = self._run(
            forward(session, from_peer, spec["message_id"], to_peer, chat, random_id_for(op_key))
        )
        return _sent(delivered, session.code)

    def _send_media(
        self, spec: Mapping[str, Any], peer_type: str, peer_id: int, chat: str, op_key: str
    ) -> ProviderResult:
        """A47 (H4): the file prepared once (parts, or its message fetched again), then one
        keyed ``messages.sendMedia`` with its reconciliation."""
        try:
            peer = self._session.input_peer(peer_type, peer_id)
        except GatewayError:
            return ProviderResult("FAILED", "PROVIDER_UNAVAILABLE")  # provably unsent
        prepared = self._run(_uploading(self._session.prepare_media(spec, timeout=ADMIN_TIMEOUT_S)))
        if isinstance(prepared, ProviderResult):
            return prepared
        session: Any = _Noting(self._session)
        try:
            delivered: DeliveryResult = self._run(
                send_media(
                    session,
                    peer,
                    chat,
                    prepared,
                    spec["caption"],
                    random_id_for(op_key),
                    options=spec.get("options"),
                )
            )
        except SendRefused as refused:  # Telegram refused it outright: nothing was sent
            return ProviderResult("FAILED", refused.code)
        return _sent(delivered, session.code)

    def create_group(self, args: Mapping[str, Any]) -> ProviderResult:
        """``group.create`` (CREATE, resolve-only): no destination; the ref is the new chat's
        marked id."""
        spec = group_create(args)
        return self._run(  # type: ignore[no-any-return]
            self._session.admin_request(
                Capability.GROUP_CREATE, "none", 0, spec, timeout=ADMIN_TIMEOUT_S
            )
        )


def _sent(delivered: DeliveryResult, code: str | None = None) -> ProviderResult:
    """A keyed send's delivery result as an operation outcome; the ref is the message id.
    ``code`` is why Telegram refused, when the adapter said."""
    if delivered.kind is ResultKind.ACCEPTED:
        ref = delivered.provider_message_ref
        message_id = ref.rsplit(":", 1)[1] if ref else None
        return ProviderResult("SUCCEEDED", None, provider_ref=message_id)
    if delivered.kind is ResultKind.FAILED_PERMANENT:
        return ProviderResult("FAILED", code if code in _REFUSED_CODES else "NOT_AUTHORIZED")
    if delivered.kind is ResultKind.FAILED_TRANSIENT:
        if not delivered.retry_after:  # no flood wait: not a rate limit
            return ProviderResult("FAILED", "PROVIDER_UNAVAILABLE")
        detail = {"retry_after": delivered.retry_after}
        return ProviderResult("FAILED", "RATE_LIMITED", detail=detail)
    return ProviderResult("OUTCOME_UNKNOWN", None)

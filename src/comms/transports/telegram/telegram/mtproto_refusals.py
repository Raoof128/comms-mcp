"""Telegram's refusals, by Telethon error class: what each means to a caller.

Part of the adapter package that may import Telethon. No Telethon object leaves it.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Literal

from telethon import errors

from comms.transports.telegram.telegram.deadline import DeadlineExceeded, WorkBudgetExceeded
from comms.transports.telegram.telegram.errors import GatewayError

_REVOKED = (
    errors.AuthKeyUnregisteredError,
    errors.SessionRevokedError,
    errors.SessionExpiredError,
    errors.AuthKeyDuplicatedError,
)
# comms v0.3 B15 (design §B.6): a deactivated or banned account is not a revoked session.
_DEACTIVATED = (errors.UserDeactivatedError, errors.UserDeactivatedBanError)
_NOT_ACCESSIBLE = (
    errors.ChannelPrivateError,
    errors.ChatAdminRequiredError,
    errors.ChannelInvalidError,
    errors.PeerIdInvalidError,
)
_UNAVAILABLE = (
    errors.ServerError,  # includes AuthRestartError, TimedOutError, RpcCallFailError
    errors.TimedOutError,
    errors.InterdcCallErrorError,
    errors.RpcCallFailError,
    errors.InvalidDCError,  # a migrate we did not handle explicitly
    errors.AuthKeyNotFound,  # the server's -404: transient, never a durable state (B15)
    ConnectionError,
    OSError,
    EOFError,  # asyncio.IncompleteReadError: the link dropped mid-read
)
# What MTProtoSender.send raises before it queues anything (pinned by a test on its source).
_DISCONNECTED = "Cannot send requests while disconnected"
# Documented refusals of a send, each with its service code (R-TG5): nothing was posted, and a
# resend cannot help. A 400 or 403 that is not named here stays unknown (R-TG4).
_SEND_REFUSED: Mapping[type[BaseException], str] = MappingProxyType(
    {
        errors.MessageEmptyError: "INVALID_ARGUMENT",
        errors.MessageTooLongError: "INVALID_ARGUMENT",
        errors.EntityBoundsInvalidError: "INVALID_ARGUMENT",
        errors.PeerIdInvalidError: "NOT_FOUND",
        errors.InputUserDeactivatedError: "NOT_FOUND",
        errors.MessageIdInvalidError: "NOT_FOUND",  # the forwarded message is gone
        errors.TopicDeletedError: "NOT_FOUND",
        errors.ChatWriteForbiddenError: "NOT_AUTHORIZED",
        errors.UserBannedInChannelError: "NOT_AUTHORIZED",
        errors.ChannelPrivateError: "NOT_AUTHORIZED",
        errors.UserIsBlockedError: "NOT_AUTHORIZED",
        errors.YouBlockedUserError: "NOT_AUTHORIZED",
        errors.ChatAdminRequiredError: "NOT_AUTHORIZED",
        errors.ChatRestrictedError: "NOT_AUTHORIZED",
        errors.ChatSendPlainForbiddenError: "NOT_AUTHORIZED",
        errors.ChatGuestSendForbiddenError: "NOT_AUTHORIZED",
        errors.ChatForwardsRestrictedError: "NOT_AUTHORIZED",
        errors.UserPrivacyRestrictedError: "NOT_AUTHORIZED",
        errors.PremiumAccountRequiredError: "NOT_AUTHORIZED",
    }
)
# Refusals this Telethon has no class for, by their exact RPC message.
_SEND_REFUSED_MESSAGES: Mapping[str, str] = MappingProxyType(
    {
        "TOPIC_CLOSED": "NOT_AUTHORIZED",
        "REPLY_MESSAGE_ID_INVALID": "NOT_FOUND",
        "PRIVACY_PREMIUM_REQUIRED": "NOT_AUTHORIZED",
    }
)


# A47 (Gf15, Gf17): a media send's own final refusals, each with its service code
_MEDIA_REFUSED: Mapping[type[BaseException], str] = MappingProxyType(
    {
        errors.FileReferenceExpiredError: "NOT_FOUND",  # an uploaded file: upload it again
        errors.FileReferenceInvalidError: "NOT_FOUND",
        errors.ChatSendMediaForbiddenError: "NOT_AUTHORIZED",
        errors.PhotoInvalidDimensionsError: "INVALID_ARGUMENT",
        errors.PhotoInvalidError: "INVALID_ARGUMENT",
        errors.PhotoExtInvalidError: "INVALID_ARGUMENT",
        errors.PhotoSaveFileInvalidError: "INVALID_ARGUMENT",
        errors.ImageProcessFailedError: "INVALID_ARGUMENT",
        errors.MediaEmptyError: "INVALID_ARGUMENT",
        errors.MediaInvalidError: "INVALID_ARGUMENT",
        errors.MediaCaptionTooLongError: "INVALID_ARGUMENT",
        errors.FilePartsInvalidError: "INVALID_ARGUMENT",
        errors.FilePartMissingError: "INVALID_ARGUMENT",
    }
)


class _PeerMissing(Exception):
    def __init__(self, code: str) -> None:
        self.code = code


# Named MTProto refusals of administrative RPCs (C18/C19): (outcome, code). "SUCCEEDED" is a
# set-state call whose exact state already holds.
_AdminOutcome = Literal["SUCCEEDED", "FAILED"]
_ADMIN_OUTCOMES: dict[type[BaseException], tuple[_AdminOutcome, str | None]] = {
    errors.ChatNotModifiedError: ("SUCCEEDED", None),
    # R-TG4: a chat photo Telegram refused (live: PHOTO_CROP_SIZE_SMALL); nothing changed
    errors.PhotoCropSizeSmallError: ("FAILED", "INVALID_ARGUMENT"),
    errors.PhotoInvalidDimensionsError: ("FAILED", "INVALID_ARGUMENT"),
    errors.PhotoExtInvalidError: ("FAILED", "INVALID_ARGUMENT"),
    errors.PhotoInvalidError: ("FAILED", "INVALID_ARGUMENT"),
    errors.ImageProcessFailedError: ("FAILED", "INVALID_ARGUMENT"),
    errors.UserAlreadyParticipantError: ("SUCCEEDED", None),
    errors.ChatAdminRequiredError: ("FAILED", "NOT_AUTHORIZED"),
    errors.RightForbiddenError: ("FAILED", "NOT_AUTHORIZED"),
    errors.UserAdminInvalidError: ("FAILED", "NOT_AUTHORIZED"),
    errors.ChatWriteForbiddenError: ("FAILED", "NOT_AUTHORIZED"),
    errors.AdminsTooMuchError: ("FAILED", "NOT_AUTHORIZED"),
    errors.UserKickedError: ("FAILED", "NOT_AUTHORIZED"),
    errors.UserNotParticipantError: ("FAILED", "TARGET_NOT_FOUND"),
    errors.UserIdInvalidError: ("FAILED", "TARGET_NOT_FOUND"),
    errors.ParticipantIdInvalidError: ("FAILED", "TARGET_NOT_FOUND"),
    errors.HideRequesterMissingError: ("FAILED", "TARGET_NOT_FOUND"),
    errors.UserPrivacyRestrictedError: ("FAILED", "INVITE_REQUIRED"),
    errors.UserNotMutualContactError: ("FAILED", "INVITE_REQUIRED"),
    errors.UserChannelsTooMuchError: ("FAILED", "INVITE_REQUIRED"),
    errors.UsersTooMuchError: ("FAILED", "UNAVAILABLE"),
    errors.ChatAboutNotModifiedError: ("SUCCEEDED", None),
    errors.InviteHashExpiredError: ("FAILED", "TARGET_NOT_FOUND"),
    errors.TopicDeletedError: ("FAILED", "TARGET_NOT_FOUND"),
    # R-TG5: editing, deleting and pinning one message
    errors.MessageNotModifiedError: ("SUCCEEDED", None),
    errors.MessageIdInvalidError: ("FAILED", "TARGET_NOT_FOUND"),
    errors.MessageEditTimeExpiredError: ("FAILED", "NOT_AUTHORIZED"),
    errors.MessageAuthorRequiredError: ("FAILED", "NOT_AUTHORIZED"),
    errors.MessageDeleteForbiddenError: ("FAILED", "NOT_AUTHORIZED"),
    errors.MessageEmptyError: ("FAILED", "INVALID_ARGUMENT"),
    errors.MessageTooLongError: ("FAILED", "INVALID_ARGUMENT"),
    errors.ChannelPrivateError: ("FAILED", "NOT_AUTHORIZED"),
}
# Refusals Telethon has no class for, by their exact RPC message.
_ALREADY_SET_MESSAGES = frozenset({"TOPIC_NOT_MODIFIED"})


def _never_sent(exc: BaseException) -> bool:
    """Telethon's own refusal to queue a request on a closed link: nothing was written."""
    return type(exc) is ConnectionError and exc.args == (_DISCONNECTED,)


def _named(table: Mapping[type[BaseException], str], exc: BaseException) -> str:
    return next(code for kind, code in table.items() if isinstance(exc, kind))


def translate(exc: BaseException) -> GatewayError:
    """Two layers, most specific first (design §6.3). Cancellation is never passed here."""
    if isinstance(exc, GatewayError):
        return exc
    if isinstance(exc, DeadlineExceeded | TimeoutError):
        return GatewayError("DEADLINE_EXCEEDED")
    if isinstance(exc, WorkBudgetExceeded):
        return GatewayError("WORK_BUDGET_EXCEEDED")
    if isinstance(exc, PermissionError):
        return GatewayError("INTERNAL_ERROR")  # an unreviewed request was attempted
    if isinstance(exc, errors.FloodError):
        return GatewayError("FLOOD_WAIT", retry_after=int(getattr(exc, "seconds", 0)) or None)
    if isinstance(exc, _REVOKED):
        return GatewayError("SESSION_REVOKED")
    if isinstance(exc, _DEACTIVATED):
        return GatewayError("ACCOUNT_UNAVAILABLE")
    if isinstance(exc, errors.UnauthorizedError):
        return GatewayError("AUTH_REQUIRED")
    if isinstance(exc, _NOT_ACCESSIBLE):
        return GatewayError("NOT_ACCESSIBLE")
    if isinstance(exc, errors.MsgIdInvalidError):
        return GatewayError("MESSAGE_NOT_FOUND")
    if isinstance(exc, _UNAVAILABLE):
        return GatewayError("TELEGRAM_UNAVAILABLE")
    return GatewayError("INTERNAL_ERROR")

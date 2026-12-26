"""The classified outcome of one MTProto send (comms v0.3 Task C15).

A neutral type: the adapter produces it, ``user/send.py`` reconciles on it, and neither the
reconciler nor its tests need the concrete backend.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

__all__ = ["SendAttempt", "SendRefused"]


@dataclass(frozen=True)
class SendAttempt:
    """One send's classified outcome (C15): ``sent`` (with the message id when Telegram gave
    one), ``duplicate`` (RANDOM_ID_DUPLICATE: an earlier copy was accepted), ``refused`` (a
    documented refusal, with its service ``code``), ``flood``, ``unsent`` (the request provably
    never left), ``ambiguous`` (a drop, a timeout, a server error), or ``failed`` (anything
    else)."""

    outcome: Literal["sent", "duplicate", "refused", "flood", "unsent", "ambiguous", "failed"]
    message_id: int | None = None
    retry_after: int | None = None
    code: str | None = None


class SendRefused(Exception):
    """A send Telegram refused outright (A47): nothing was sent, so it is never reissued and
    never unknown. ``code`` is a service error code; the message is fixed."""

    def __init__(self, code: str) -> None:
        super().__init__("send refused")
        self.code = code

"""``comms transport instagram doctor``'s findings (proposed A49, section 4.3, 4.4, 14 item 14).

One finding per problem, each a fixed code an owner can act on; an account with none is ``OK``.
The identity probe is injected (a live ``GET /me``). A probe that raises ``NOT_AUTHORIZED``
(Graph code 190) is ``IG_TOKEN_REJECTED``; one that cannot run or answers nothing is
``IG_IDENTITY_UNCHECKED`` rather than success (fail closed). ``comms doctor`` is offline and
reads no token material, so it passes no probe and the identity codes never appear there.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from comms.core import timeutil
from comms.core.errors import CommsError

__all__ = ["CODES", "EXPIRY_WARNING", "findings"]

EXPIRY_WARNING = timedelta(days=10)
CODES = (
    "IG_ACCOUNT_UNREGISTERED",  # configured in comms.json, never added
    "IG_ACCOUNT_UNCONFIGURED",  # added, but gone from comms.json
    "IG_TOKEN_MISSING",  # added, no active token
    "IG_TOKEN_EXPIRED",
    "IG_TOKEN_EXPIRING",  # under ten days
    "IG_TOKEN_REJECTED",  # Meta refused the token (code 190)
    "IG_IDENTITY_MISMATCH",  # the token names another account
    "IG_IDENTITY_UNCHECKED",  # Meta did not answer /me
)


def findings(
    configured: Sequence[str],
    live: Mapping[str, tuple[Any, bool]],
    identity: Callable[[str], str | None] | None,
    *,
    now: datetime,
) -> list[dict[str, Any]]:
    out = []
    for alias in sorted(set(configured) | set(live)):
        codes = []
        if alias not in live:
            codes.append("IG_ACCOUNT_UNREGISTERED")
        else:
            row, has_token = live[alias]
            if alias not in configured:
                codes.append("IG_ACCOUNT_UNCONFIGURED")
            if not has_token:
                codes.append("IG_TOKEN_MISSING")
            expires = timeutil.instant(row.expires_at)
            if expires <= now:
                codes.append("IG_TOKEN_EXPIRED")
            elif expires - now < EXPIRY_WARNING:
                codes.append("IG_TOKEN_EXPIRING")
            if identity is not None and has_token and expires > now:
                codes.extend(_identity_codes(identity, alias, row.user_id))
        out.append({"alias": alias, "status": "OK" if not codes else "FINDINGS", "codes": codes})
    return out


def _identity_codes(
    identity: Callable[[str], str | None], alias: str, registered: str
) -> list[str]:
    try:
        user_id = identity(alias)
    except CommsError as refused:
        rejected = refused.code == "NOT_AUTHORIZED"
        return ["IG_TOKEN_REJECTED" if rejected else "IG_IDENTITY_UNCHECKED"]
    if user_id is None:
        return ["IG_IDENTITY_UNCHECKED"]
    return [] if user_id == registered else ["IG_IDENTITY_MISMATCH"]

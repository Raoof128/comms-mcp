"""Instagram comment reads (proposed A49, sections 5.1 and 7) ✅.

A comment becomes an ``igc_``; its text is untrusted (A44: only in ``untrusted_text``) and its
author's username only under ``untrusted``. Reading the author's username needs
``instagram_business_manage_comments``.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from comms.transports.instagram import store
from comms.transports.instagram.accounts import AccountRuntime
from comms.transports.instagram.media import clean, count, provider_id

__all__ = ["COMMENT_FIELDS", "comment_items"]

COMMENT_FIELDS = "id,text,timestamp,username,like_count,hidden"


def comment_items(
    conn: Any, runtime: AccountRuntime, rows: list[Any], *, now: datetime
) -> list[dict[str, Any]]:
    """A page's comments, its refs minted in one transaction."""
    found = [raw for raw in rows if isinstance(raw, Mapping)]
    idents = [provider_id(raw.get("id")) for raw in found]
    refs = store.object_refs(conn, runtime.account_id, "comment", idents, now=now)
    return [
        {
            "comment": ref,
            "timestamp": clean(raw.get("timestamp"), 32),
            "like_count": count(raw.get("like_count")),
            "hidden": raw.get("hidden") if isinstance(raw.get("hidden"), bool) else None,
            "untrusted": {"username": clean(raw.get("username"), 64)},
            "untrusted_text": clean(raw.get("text"), 2200),
        }
        for ref, raw in zip(refs, found, strict=True)
    ]

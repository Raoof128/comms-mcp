"""``transport pinterest auth-url``, ``account add|reauth|list|remove``, ``token refresh`` and
``doctor`` (proposed A50, section 4.4; A13, A37).

Adding an account is the OAuth code exchange (D-P4) followed by the staged credential rotation
for both tokens. ``auth-url`` starts a sign-in and remembers its ``state`` for 15 minutes, in
memory; the owner types the whole redirect address at the terminal, and only a code that comes
with that ``state`` is used, once (R-PN3). It is exchanged at
``POST /v5/oauth/token`` under the app id and the stored app secret, the access token proved by
``GET /v5/user_account`` (its ``id`` must not belong to another live account), both tokens
staged and activated, then one audited transaction records the ``pna_``. A refresh exchanges the
refresh token the same way and persists what Pinterest **returns**, only if ``/user_account``
still names the registered account. Replies carry the alias, refs, versions, dates and the public
username, never a code, a token, the secret or an id.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets as _secrets
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

from comms.core import timeutil
from comms.core.credentials import (
    CredentialCheckFailed,
    active_credential,
    revoke_credential,
    rotate_credential,
)
from comms.core.errors import CommsError
from comms.core.keys.purposes import (
    PINTEREST_ACCESS_TOKEN,
    PINTEREST_APP_SECRET,
    PINTEREST_REFRESH_TOKEN,
    instagram_alias,
    pinterest_token_purposes,
)
from comms.core.keys.secrets import SecretStoreError
from comms.core.keys.slots import KeySlotError
from comms.runtime.operator.context import OperatorContext, OperatorHandler
from comms.runtime.proofs import CredentialProofFailed, one_value_store
from comms.transports.pinterest import store
from comms.transports.pinterest.accounts import read_identity
from comms.transports.pinterest.config import PinterestSettings
from comms.transports.pinterest.doctor import EXPIRY_WARNING, findings
from comms.transports.pinterest.http import (
    GraphRefused,
    GraphTransportError,
    PinterestApi,
    TokenGrant,
    TokenRefused,
    authorize_url,
    exchange_token,
    valid_token,
)

__all__ = [
    "PINTEREST_HANDLERS",
    "PinterestOperator",
    "app_secret_proof",
    "pinterest_token_replaced",
]

_MAX_LIFETIME = timedelta(days=366)
_SIGN_IN = timedelta(minutes=15)
_DEFAULT_ACCESS = timedelta(days=30)  # ✅ a token typed by hand names no lifetime
_DEFAULT_REFRESH = timedelta(days=60)  # ✅ the continuous refresh token's window


def app_secret_proof(value: bytes) -> None:
    """``credential set pinterest-app-secret``: a local shape check (no whoami exists)."""
    if not 16 <= len(value) <= 256 or not all(0x21 <= b <= 0x7E for b in value):
        raise CredentialProofFailed("the app secret is not printable ASCII of 16 to 256 bytes")


class PinterestOperator:
    """The network side of the operator commands, over candidate tokens (never stored here).
    ``transport`` is the httpx seam for tests."""

    def __init__(self, conn: Any, settings: PinterestSettings | None, *, transport: Any = None):
        self._conn, self._settings, self._transport = conn, settings, transport
        self._sign_ins: dict[str, tuple[bytes, datetime]] = {}  # alias -> (state digest, end)

    def __repr__(self) -> str:
        return "PinterestOperator(<redacted>)"

    def configured(self, alias: str) -> bool:
        return self._settings is not None and alias in self._settings.accounts

    def aliases(self) -> list[str]:
        return [] if self._settings is None else sorted(self._settings.accounts)

    def sandbox(self, alias: str) -> bool:
        return bool(self._settings and self._settings.accounts[alias].sandbox)

    def settings(self) -> PinterestSettings:
        if self._settings is None:
            raise ValueError("configure pinterest in comms.json first")
        return self._settings

    def begin(self, alias: str, *, now: datetime) -> str:
        """A fresh ``state`` for one sign-in, replacing the alias's earlier one."""
        state = _secrets.token_urlsafe(24)
        self._sign_ins[alias] = (hashlib.sha256(state.encode()).digest(), now + _SIGN_IN)
        return state

    def cancel_sign_in(self, alias: str) -> None:
        """A pending reauthorization cannot add a removed account back."""
        self._sign_ins.pop(alias, None)

    def claim(self, alias: str, state: str, *, now: datetime) -> None:
        """Spend the alias's sign-in; ``ValueError`` when ``state`` is not its own. A wrong
        state leaves it standing, so somebody else's link cannot cancel the owner's."""
        digest, ends = self._sign_ins.get(alias, (b"", now))
        given = hashlib.sha256(state.encode("utf-8", "replace")).digest()
        if ends <= now or not hmac.compare_digest(digest, given):
            raise ValueError(
                "this is not the sign-in you started, or it has lapsed: run"
                f" comms transport pinterest auth-url {alias}"
            )
        self.cancel_sign_in(alias)

    def _api(self, alias: str, token: bytes) -> PinterestApi:
        purpose = pinterest_token_purposes(alias)[0]
        try:
            return PinterestApi(
                one_value_store(purpose, token), purpose=purpose, version=1,
                sandbox=self.sandbox(alias), transport=self._transport,
            )  # fmt: skip
        except (GraphRefused, ValueError):
            raise CredentialProofFailed("the token is not a Pinterest access token") from None

    def identity(self, alias: str, token: bytes) -> tuple[str, str]:
        """``(user_id, username)``; a ``CommsError`` says why Pinterest did not answer them."""
        api = self._api(alias, token)
        try:
            return read_identity(api)
        finally:
            api.close()

    def probe(self, alias: str, token: bytes) -> tuple[str, str]:
        """``identity`` for a candidate access token; ``CredentialProofFailed`` otherwise."""
        try:
            return self.identity(alias, token)
        except CommsError:
            raise CredentialProofFailed(
                "the token did not prove itself (GET /user_account)"
            ) from None

    def exchange(
        self,
        alias: str,
        app_secret: bytes,
        *,
        code: str | None = None,
        refresh: bytes | None = None,
    ) -> TokenGrant:
        settings = self.settings()
        try:
            return exchange_token(
                settings.app_id, app_secret, code=code, refresh_token=refresh,
                redirect_uri=settings.redirect_uri, sandbox=self.sandbox(alias),
                transport=self._transport,
            )  # fmt: skip
        except GraphTransportError:
            raise CredentialProofFailed("Pinterest did not answer the token request") from None
        except (GraphRefused, TokenRefused) as refused:
            raise CredentialProofFailed(str(refused)) from None

    def proofs(self) -> Mapping[str, Callable[[bytes], None]]:
        """``credential set|rotate`` on a Pinterest purpose: the app secret by shape; an access
        token must name the registered account; a refresh token by shape only."""

        def access_proof(alias: str) -> Callable[[bytes], None]:
            def check(value: bytes) -> None:
                row = store.account_by_alias(self._conn, alias)
                if row is None:
                    raise CredentialProofFailed(
                        "add the account first: comms transport pinterest account add"
                    )
                if self.probe(alias, value)[0] != row.user_id:
                    raise CredentialProofFailed("the token names another Pinterest account")

            return check

        def refresh_proof(value: bytes) -> None:
            if not valid_token(value):
                raise CredentialProofFailed("the refresh token is malformed")

        out: dict[str, Callable[[bytes], None]] = {PINTEREST_APP_SECRET: app_secret_proof}
        for alias in self.aliases():
            access, refresh = pinterest_token_purposes(alias)
            out[access], out[refresh] = access_proof(alias), refresh_proof
        return out


def _operator(ctx: OperatorContext) -> PinterestOperator:
    operator = getattr(ctx, "pinterest", None)
    if not isinstance(operator, PinterestOperator) or ctx.secrets is None:
        raise ValueError("pinterest accounts are managed by the daemon")
    return operator


def _alias(operator: PinterestOperator, args: dict[str, Any]) -> str:
    alias = instagram_alias(args.get("alias"))
    if alias is None:
        raise ValueError("an alias is a-z, 0-9, _ or -, at most 32")
    if not operator.configured(alias):
        raise ValueError("configure the alias under pinterest.accounts in comms.json first")
    return alias


def _app_secret(ctx: OperatorContext) -> bytes:
    secret = _held(ctx, PINTEREST_APP_SECRET)
    if secret is None:
        raise ValueError("set the app secret first: comms credential set pinterest-app-secret")
    return secret


def _reloaded(ctx: OperatorContext) -> bool:
    return bool(ctx.reload()["reloaded"]) if ctx.reload is not None else False


def _lifetimes(grant: TokenGrant) -> tuple[timedelta, timedelta | None]:
    access = timedelta(seconds=min(grant.access_expires_in, int(_MAX_LIFETIME.total_seconds())))
    refresh = (
        None
        if grant.refresh_token is None
        else timedelta(
            seconds=min(grant.refresh_expires_in or int(_DEFAULT_REFRESH.total_seconds()),
                        int(_MAX_LIFETIME.total_seconds()))
        )
    )  # fmt: skip
    return access, refresh


def _auth_url(ctx: OperatorContext, args: dict[str, Any]) -> dict[str, Any]:
    operator = _operator(ctx)
    alias = _alias(operator, args)
    settings = operator.settings()
    state = operator.begin(alias, now=ctx.clock())
    verb = "add" if store.account_by_alias(ctx.conn, alias) is None else "reauth"
    return {
        "alias": alias,
        "url": authorize_url(settings.app_id, settings.redirect_uri, state),
        "sandbox": operator.sandbox(alias),
        "next": "within 15 minutes: sign in, copy the whole address Pinterest sends you to, then:"
        f" comms transport pinterest account {verb} {alias}",
    }


def _callback(value: object, redirect_uri: str) -> tuple[str, str]:
    """The ``code`` and ``state`` in the address Pinterest redirected the owner to. A refusal
    never repeats what was typed."""
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise ValueError("the redirect address is missing or too long")
    try:
        address = value.strip()
        received, expected = urlsplit(address), urlsplit(redirect_uri)
        # Keep empty values so a second, empty code or state is still a duplicate.
        query = parse_qs(received.query, keep_blank_values=True, max_num_fields=16, errors="strict")
        fixed = parse_qs(expected.query, keep_blank_values=True, max_num_fields=16, errors="strict")
    except ValueError:
        raise ValueError("the Pinterest redirect address is malformed") from None
    if (
        not address.isprintable()
        or received.scheme != expected.scheme
        or received.netloc.lower() != expected.netloc.lower()
        or (received.path or "/") != (expected.path or "/")
        or received.fragment
        or any(query.get(key) != values for key, values in fixed.items())
    ):
        raise ValueError("the address does not match the configured Pinterest redirect")
    if "error" in query:
        raise ValueError("Pinterest did not grant access: run auth-url and sign in again")
    code, state = query.get("code", []), query.get("state", [])
    if len(code) != 1 or len(state) != 1 or not code[0] or not state[0]:
        raise ValueError(
            "paste the whole address Pinterest sent you to, with its code and state in it"
        )
    return code[0], state[0]


def _signed_in(
    ctx: OperatorContext,
    alias: str,
    args: dict[str, Any],
    refusal: str,
    owner: Callable[[str], str | None],
) -> tuple[str, str, int, TokenGrant]:
    """Exchange the sign-in's code and activate both tokens: ``(user_id, username, version,
    grant)``. ``owner`` names what is wrong with the account the token belongs to, if anything."""
    operator = _operator(ctx)
    app_secret = _app_secret(ctx)
    code, state = _callback(args.get("value"), operator.settings().redirect_uri)
    operator.claim(alias, state, now=ctx.clock())
    try:
        grant = operator.exchange(alias, app_secret, code=code)
    except CredentialProofFailed as refused:
        raise ValueError(f"{refusal}: {refused}") from None
    if grant.refresh_token is None:
        raise ValueError(f"{refusal}: Pinterest granted no refresh token")
    seen: list[tuple[str, str]] = []
    failure: list[str] = []

    def prove(candidate: bytes) -> None:
        try:
            user_id, username = operator.probe(alias, candidate)
            wrong = owner(user_id)
            if wrong is not None or (seen and seen[0][0] != user_id):
                raise CredentialProofFailed(wrong or "the token names two accounts")
        except CredentialProofFailed as refused:
            failure.append(str(refused))
            raise
        seen[:] = [(user_id, username)]

    access_purpose, refresh_purpose = pinterest_token_purposes(alias)
    try:
        version = rotate_credential(
            ctx.writer, ctx.secrets, access_purpose, grant.access_token, prove=prove,
            now=ctx.clock(),
        )  # fmt: skip
    except CredentialCheckFailed:
        reason = failure[0] if failure else "Pinterest did not accept it"
        raise ValueError(f"{refusal}: {reason}") from None
    rotate_credential(
        ctx.writer, ctx.secrets, refresh_purpose, grant.refresh_token, prove=lambda _v: None,
        now=ctx.clock(),
    )  # fmt: skip
    return (*seen[0], version, grant)


def _added(
    ctx: OperatorContext, ref: str, alias: str, username: str, version: int, grant: TokenGrant
) -> dict[str, Any]:
    access_life, refresh_life = _lifetimes(grant)
    return {"account": ref, "alias": alias, "username": username, "version": version,
            "expires_at": timeutil.iso(ctx.clock() + access_life),
            "refresh_expires_at": timeutil.iso(ctx.clock() + (refresh_life or _DEFAULT_REFRESH)),
            "reloaded": _reloaded(ctx)}  # fmt: skip


def _add(ctx: OperatorContext, args: dict[str, Any]) -> dict[str, Any]:
    alias = _alias(_operator(ctx), args)
    if store.account_by_alias(ctx.conn, alias) is not None:
        raise ValueError("the account is already added: use token refresh, or account reauth")

    def owner(user_id: str) -> str | None:
        taken = ctx.conn.execute(
            "SELECT 1 FROM pinterest_accounts WHERE user_id = ? AND removed_at IS NULL",
            (user_id,),
        ).fetchone()
        return None if taken is None else "that Pinterest account is already added"

    user_id, username, version, grant = _signed_in(
        ctx, alias, args, "the account was not added", owner
    )
    access_life, refresh_life = _lifetimes(grant)
    with ctx.writer.transaction() as tx:
        ref = store.register_account(
            tx.conn, alias, user_id, now=tx.now, access_lifetime=access_life,
            refresh_lifetime=refresh_life or _DEFAULT_REFRESH,
        )  # fmt: skip
        tx.append("admin.pinterest_account", subject_ref=ref, payload={"action": "added"})
    return _added(ctx, ref, alias, username, version, grant)


def _reauth(ctx: OperatorContext, args: dict[str, Any]) -> dict[str, Any]:
    """A new sign-in for an account already added: the way back once the refresh token has
    expired, which keeps the account's ``pna_`` and its refs (R-PN3)."""
    alias = _alias(_operator(ctx), args)
    row = store.account_by_alias(ctx.conn, alias)
    if row is None:
        raise ValueError("no such Pinterest account: use comms transport pinterest account add")

    def owner(user_id: str) -> str | None:
        return None if user_id == row.user_id else "the token names another Pinterest account"

    _user_id, username, version, grant = _signed_in(
        ctx, alias, args, "the tokens were not replaced", owner
    )
    access_life, refresh_life = _lifetimes(grant)
    _new_tokens(ctx, row.ref, access_life, refresh_life or _DEFAULT_REFRESH)
    return _added(ctx, row.ref, alias, username, version, grant)


def _new_tokens(
    ctx: OperatorContext, ref: str, access: timedelta | None, refresh: timedelta | None
) -> None:
    with ctx.writer.transaction() as tx:
        store.set_expiry(tx.conn, ref, now=tx.now, access_lifetime=access, refresh_lifetime=refresh)
        tx.append("admin.pinterest_account", subject_ref=ref, payload={"action": "token_refreshed"})


def pinterest_token_replaced(ctx: OperatorContext, purpose: str) -> None:
    """``credential set|rotate`` stored a new token for a registered account: move that token's
    expiry too, or the doctor keeps calling the working token expired."""
    if not purpose.startswith((PINTEREST_ACCESS_TOKEN, PINTEREST_REFRESH_TOKEN)):
        return
    row = store.account_by_alias(ctx.conn, purpose.partition(".")[2])
    if row is not None:
        if purpose.startswith(PINTEREST_ACCESS_TOKEN):
            _new_tokens(ctx, row.ref, _DEFAULT_ACCESS, None)
        else:
            _new_tokens(ctx, row.ref, None, _DEFAULT_REFRESH)


def _list(ctx: OperatorContext, args: dict[str, Any]) -> dict[str, Any]:
    operator = _operator(ctx)
    rows = {row.alias: row for row in store.live_accounts(ctx.conn)}
    accounts = []
    for alias in sorted(set(rows) | set(operator.aliases())):
        row = rows.get(alias)
        accounts.append(
            {
                "alias": alias,
                "account": row.ref if row else None,
                "configured": operator.configured(alias),
                "expires_at": row.access_expires_at if row else None,
                "refresh_expires_at": row.refresh_expires_at if row else None,
            }
        )
    return {"accounts": accounts}


def _remove(ctx: OperatorContext, args: dict[str, Any]) -> dict[str, Any]:
    operator = _operator(ctx)
    alias = instagram_alias(args.get("alias"))
    row = None if alias is None else store.account_by_alias(ctx.conn, alias)
    if alias is None or row is None:
        raise ValueError("no such Pinterest account")
    operator.cancel_sign_in(alias)
    revoked = 0
    for purpose in pinterest_token_purposes(alias):
        try:
            revoke_credential(ctx.writer, ctx.secrets, purpose, now=ctx.clock())
            revoked += 1
        except KeySlotError:
            pass  # no active token: the account row still leaves
    with ctx.writer.transaction() as tx:
        store.remove_account(tx.conn, row.ref, now=tx.now)
        tx.append("admin.pinterest_account", subject_ref=row.ref, payload={"action": "removed"})
    return {"account": row.ref, "alias": alias, "tokens_revoked": revoked,
            "reloaded": _reloaded(ctx)}  # fmt: skip


def _held(ctx: OperatorContext, purpose: str) -> bytes | None:
    """The active token, or ``None``: one unreadable slot never stops the other accounts."""
    try:
        return active_credential(ctx.conn, ctx.secrets, purpose)
    except (KeySlotError, SecretStoreError, OSError):
        return None


def _due(operator: PinterestOperator, row: store.Account, now: datetime) -> bool:
    """Near or past the access token's expiry, while the refresh token still works."""
    return (
        operator.configured(row.alias)
        and timeutil.parse(row.access_expires_at) - now < EXPIRY_WARNING
        and timeutil.parse(row.refresh_expires_at) > now
    )


def _refresh_one(
    ctx: OperatorContext, operator: PinterestOperator, alias: str, app_secret: bytes
) -> dict[str, Any]:
    def refused(reason: str) -> dict[str, Any]:
        return {"alias": alias, "refreshed": False, "reason": reason}

    if not operator.configured(alias):  # its host, production or sandbox, is not known
        return refused("not configured in comms.json")
    row = store.account_by_alias(ctx.conn, alias)
    if row is None:
        return refused("not added")
    access_purpose, refresh_purpose = pinterest_token_purposes(alias)
    refresh = _held(ctx, refresh_purpose)
    if refresh is None:
        return refused("no refresh token: use account reauth")
    try:
        grant = operator.exchange(alias, app_secret, refresh=refresh)
    except CredentialProofFailed as failure:
        return refused(str(failure))
    strangers: list[bool] = []

    def prove(candidate: bytes) -> None:
        if operator.probe(alias, candidate)[0] != row.user_id:
            strangers.append(True)
            raise CredentialProofFailed("the refreshed token names another account")

    try:
        version: int | None = rotate_credential(
            ctx.writer, ctx.secrets, access_purpose, grant.access_token, prove=prove,
            now=ctx.clock(),
        )  # fmt: skip
    except CredentialCheckFailed:
        version = None
    if strangers:
        return refused("the refreshed token names another account")
    if grant.refresh_token is not None:  # kept even when the access token went unconfirmed:
        rotate_credential(  # Pinterest does not say that the old one still works (R-PN3)
            ctx.writer, ctx.secrets, refresh_purpose, grant.refresh_token,
            prove=lambda _v: None, now=ctx.clock(),
        )  # fmt: skip
    access_life, refresh_life = _lifetimes(grant)
    if version is None:
        if refresh_life is not None:
            _new_tokens(ctx, row.ref, None, refresh_life)
        return refused("Pinterest did not confirm the new access token: refresh again")
    _new_tokens(ctx, row.ref, access_life, refresh_life)
    return {"alias": alias, "refreshed": True, "version": version,
            "expires_at": timeutil.iso(ctx.clock() + access_life),
            "refresh_token_rotated": grant.refresh_token is not None}  # fmt: skip


def _refresh(ctx: OperatorContext, args: dict[str, Any]) -> dict[str, Any]:
    """``--alias``, ``--all``, or ``--due`` (what the daemon's own loop asks for)."""
    operator = _operator(ctx)
    chosen = (args.get("alias") is not None, bool(args.get("all")), bool(args.get("due")))
    if sum(chosen) != 1:
        raise ValueError("name one --alias, or --all, or --due")
    if chosen[0]:
        aliases = [_alias(operator, args)]
    else:
        now = ctx.clock()
        aliases = [
            row.alias
            for row in store.live_accounts(ctx.conn)
            if chosen[1] or _due(operator, row, now)
        ]
    if not aliases:
        return {"results": [], "reloaded": False}
    app_secret = _app_secret(ctx)
    results = [_refresh_one(ctx, operator, alias, app_secret) for alias in aliases]
    return {
        "results": results,
        "reloaded": _reloaded(ctx) if any(r["refreshed"] for r in results) else False,
    }


def _doctor(ctx: OperatorContext, args: dict[str, Any]) -> dict[str, Any]:
    operator = _operator(ctx)
    live, tokens = {}, {}
    for row in store.live_accounts(ctx.conn):
        access, refresh = (_held(ctx, p) for p in pinterest_token_purposes(row.alias))
        live[row.alias] = (row, access is not None, refresh is not None)
        if access is not None:
            tokens[row.alias] = access

    def identity(alias: str) -> str | None:
        try:
            return operator.identity(alias, tokens[alias])[0]  # the doctor names a refusal
        except CredentialProofFailed:
            return None

    return {"findings": findings(operator.aliases(), live, identity, now=ctx.clock(),
                                 app_secret=_held(ctx, PINTEREST_APP_SECRET) is not None)}  # fmt: skip


PINTEREST_HANDLERS: dict[tuple[str, ...], OperatorHandler] = {
    ("transport", "pinterest", "auth-url"): _auth_url,
    ("transport", "pinterest", "account", "add"): _add,
    ("transport", "pinterest", "account", "reauth"): _reauth,
    ("transport", "pinterest", "account", "list"): _list,
    ("transport", "pinterest", "account", "remove"): _remove,
    ("transport", "pinterest", "token", "refresh"): _refresh,
    ("transport", "pinterest", "doctor"): _doctor,
}

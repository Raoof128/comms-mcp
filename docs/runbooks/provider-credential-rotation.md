# Provider credential rotation

A new value is read from stdin, proved live against the provider, activated in one audited transaction, and re-checked; only then is the old value destroyed. A failed re-check restores the old one.

```bash
comms credential rotate telegram-bot-token
comms credential rotate meta-access-token
comms credential rotate meta-app-secret
comms credential rotate meta-webhook-secret
```

Revoking destroys the value locally; the adapter then reports `NOT_CONFIGURED`. Revoke at the provider too (BotFather, Meta Business settings).

```bash
comms credential revoke telegram-bot-token
```

## Instagram tokens

A token lasts 60 days. The running daemon refreshes one that is within 14 days of expiry; Meta cannot refresh a token that has already expired, so that one needs a new token from the dashboard, typed at the hidden prompt in a real terminal:

```bash
comms transport instagram account reauth <alias>
comms transport instagram token refresh --due
comms transport instagram doctor
```

`reauth` accepts the same account only, and keeps its refs and ledger. `token refresh --due` does by hand what the daemon does by itself.

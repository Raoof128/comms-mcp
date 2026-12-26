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

## Pinterest tokens

The daemon checks every six hours while it runs. To check manually, run the following commands.

```bash
comms transport pinterest token refresh --due
comms transport pinterest doctor
```

A registered account with fewer than ten days left on its access token can refresh while its
refresh token is valid. Use `comms transport pinterest token refresh --alias studio` for a
specific account. If the refresh token is missing, expired or rejected, sign in again.
Replace `studio` with the configured alias.

```bash
comms transport pinterest auth-url studio
comms transport pinterest account reauth studio
comms transport pinterest doctor
```

Open the first command's URL, approve access and paste the **entire redirect URL** into the
second command's hidden prompt within 15 minutes. The URL contains a one-time code and state.
Keep it out of chat and shell history. A new sign-in supersedes any previous link for the alias.
Reauthorization checks the original Pinterest identity and keeps existing references. If
credential storage was interrupted between the two token rotations, repeat this procedure.

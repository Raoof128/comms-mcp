# Install comms

Owner-run. Nothing here touches a provider until the credential steps.

For a service-account installation, leave the environment defaults in place and start at
step 1. For an on-demand daemon under your own macOS account, skip step 1. Keep the state
and runtime directories at mode 0700. For this second setup only, set these variables
in each shell, adjusting both paths if you use a different location.

```bash
export TELEGRAM_MCP_STATE_DIR="$HOME/Library/Application Support/comms/state"
export TELEGRAM_MCP_RUNTIME_DIR="$HOME/Library/Application Support/comms/run"
```

1. Create the service accounts and the runtime paths. Both installers are idempotent; read the plan first.

   ```bash
   scripts/install_service_users.sh install --dry-run
   scripts/install_paths.sh install --dry-run
   ```

2. Provision the comms keys (audit chain, checkpoints, campaign commitments, backups). Material goes into the daemon's 0600 slot store only.

   ```bash
   comms keys provision
   ```

3. Start the daemon in one terminal and run the remaining commands in another. On a fresh
   install, cutover seals the empty legacy chain and opens the comms chain. Until it
   completes, the daemon serves reads and holds every write.

   ```bash
   comms daemon
   ```

   In the second terminal, run the cutover and check the installation.

   ```bash
   comms cutover run
   comms keys list
   comms doctor
   ```

   Retention runs daily inside the daemon once the cutover completes.

4. Add provider credentials (each is proved live before it activates), and log the Telegram user session in.

   ```bash
   comms credential set telegram-bot-token
   comms credential set meta-access-token
   comms transport telegram login
   ```

   The user login needs a Telegram app from my.telegram.org first. Put its public
   `telegram_api_id` in `comms.json`, and its `api_hash` in the login Keychain (service
   `telegram-mcp`, account `api_hash`). The daemon reads the hash once at start: without it the
   user account stays `AUTH_REQUIRED`, and everything else still runs. Restart the daemon after
   adding it. `security` prompts for the value, so it never enters argv or your shell history.

   ```bash
   security add-generic-password -s telegram-mcp -a api_hash -U -w
   ```

   WhatsApp needs `meta.phone_number_id` and `meta.waba_id` in `comms.json` before
   `meta-access-token` can be proved. For Meta's webhooks, see `whatsapp-relay.md`.

   For Instagram (proposed A49), configure each alias under `instagram.accounts` in
   `comms.json` with its label, `writes` and `dms`. Keep tokens and Instagram IDs out of this file.
   Enter the dashboard token at the hidden prompt. The daemon checks it with `GET /me`
   before activation.

   ```bash
   comms transport instagram account add main
   comms transport instagram doctor
   comms transport instagram token refresh --due
   ```

   The daemon checks every six hours while running. `--due` runs the same check manually.
   It skips a new token until it is at least 24 hours old and within 14 days of expiry.
   For an expired token, use [account reauth](provider-credential-rotation.md#instagram-tokens)
   to keep the existing account references and ledger.

   Pinterest (proposed A50) is per account too: describe the app (`app_id`, `redirect_uri`) and
   each account in `comms.json` under `pinterest` (alias, label, `writes`, `sandbox`; no secret
   and no user ids). Enter the app secret at the hidden prompt. Open the address printed by
   `auth-url` and approve the requested permissions. Within 15 minutes paste the **whole
   redirect URL** into the hidden prompt for `account add`. Keep it out of chat, logs and
   shell arguments. The running daemon checks for tokens due for renewal every six hours.
   If a refresh token is missing or expired, follow the
   [reauthorization steps](provider-credential-rotation.md#pinterest-tokens).

   ```bash
   comms credential set pinterest-app-secret
   comms transport pinterest auth-url studio
   comms transport pinterest account add studio
   comms transport pinterest doctor
   comms transport pinterest token refresh --due
   ```

5. Add each MCP client. Its `cml1` seed goes to that client's helper only.

   ```bash
   comms client add --name claude-code --helper-path ~/.config/comms/claude-code.seed
   ```

## Check the installation

Run `comms doctor` again. The offline check can return `ok` set to `true` with
`CREDENTIAL_NOT_CONFIGURED` or the expiry warnings `IG_TOKEN_EXPIRING`, `PN_TOKEN_EXPIRING`
and `PN_REFRESH_EXPIRING`. Check that any missing credential belongs to an unused provider
and [renew expiring tokens](provider-credential-rotation.md). A Meta webhook secret reads
`CREDENTIAL_UNCONFIRMED` until Meta uses it once (R-E6).

## Optional startup at login

Skip this section to keep the daemon on demand. The macOS LaunchAgent uses the exact
per-user paths above and the checkout's `.venv/bin/comms`. After provisioning, review
the plan and stop any manually started daemon before installing the agent.

```bash
scripts/install_launch_agent.sh --dry-run
scripts/install_launch_agent.sh
```

Installation starts the daemon and configures it to restart after a crash. Before running
the full test suite, [stop the agent](uninstall.md#stop-the-optional-launchagent) to free
the ports it uses.

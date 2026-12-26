# comms-mcp

One MCP server gives an assistant access to Telegram, WhatsApp, Instagram and Pinterest
on the owner's Mac. The **175 tools** include 130 shared, Telegram and WhatsApp tools,
27 Instagram tools and 18 Pinterest tools. The catalog stays the same regardless of
which services you configure. Each tool checks the account when you call it.

The repository and package were renamed from `telegram-mcp` on 5 October 2026. The legacy
command, Keychain service, runtime paths and logger names keep their original names.

## What you can do

- **Telegram** supports a bot and a user account. Send text or media to a forum topic,
  format text, control link previews and send silently. The CLI can stage a file with
  `comms media stage <path>`. Use the returned `upl_` reference from the same client
  within five minutes.
- **WhatsApp** uses the Cloud API for sending. A Cloudflare Worker holds incoming
  webhooks encrypted while the Mac is offline. See the [relay guide](docs/runbooks/whatsapp-relay.md).
- **Instagram** supports professional accounts. Read posts, Stories, comments, messages and
  insights. Preview caption spacing, check container status, publish posts, Reels, carousels
  and Stories, moderate comments and reply to messages. The [proposal](docs/instagram-spec-v0.6.md)
  builds on [Instagram-MCP](https://github.com/Raoof128/Instagram-MCP).
- **Pinterest** supports business accounts through the v5 API. Read boards, Pins and analytics,
  create boards, preview and publish image, carousel and video Pins, and edit or delete Pins.
  A create with an uncertain outcome counts toward the rolling 24-hour budget. Under Trial
  access, only the creator can see API-created Pins. See the [proposal](docs/pinterest-spec-v0.1.md).

An owner command authorizes an action under `owner_full_admin`. The MCP host controls
permission prompts. Consequential writes go on a signed audit chain. Replaying a request
with the same `request_id` returns its recorded outcome. If an audit check fails, the daemon
records work already underway and leaves pending deliveries for [recovery](docs/runbooks/audit-degraded.md).

## Verification status

The [26 December verification](docs/verification/comms-v0.3.md#verification-on-26-december-2026)
covers all 175 tools through a local daemon with scripted providers. The
[October Instagram record](docs/verification/live-acceptance/2026-10-05-instagram.md)
contains partial live evidence. Owner acceptance (D39-B), the remaining Instagram cases,
Pinterest GP-1 through GP-7 and formal adoption of A49 and A50 (R-IG0 and R-PN0) remain open.
Production readiness requires Gates A–R for the exact artifact.

## Requirements

- macOS (the Keychain and the service installers are macOS-specific).
- Python 3.12 and [uv](https://docs.astral.sh/uv/).
- Node.js, only for the relay Worker (developed on Node 24).

## Set up

```bash
uv sync --locked
```

Follow the [installation guide](docs/runbooks/install.md) to provision keys, start the
daemon, complete the one-time cutover, configure accounts and connect a client.
Run `uv run comms doctor` for a read-only check. Enter credentials and the full Pinterest
redirect URL at the hidden prompts. See [token renewal and recovery](docs/runbooks/provider-credential-rotation.md)
if a token has expired.

Client guides cover [Claude Code](docs/runbooks/clients-claude-code.md),
[Codex](docs/runbooks/clients-codex.md) and [ChatGPT](docs/runbooks/clients-chatgpt.md).
The [Instagram](docs/runbooks/live-acceptance-instagram.md) and
[Pinterest](docs/runbooks/live-acceptance-pinterest.md) runbooks describe owner-run checks.

## Verify

Stop any running comms daemon before the local checks. The smoke test starts its own
daemon and runs the relay under Wrangler. Use Node.js 24 for the relay tests.

```bash
(cd relay && npm ci && npm run check)
uv run pytest -q
uv run python scripts/e2e_smoke.py
uv run pytest tests/formal -q -s
```

See [the complete verification checklist](CLAUDE.md#verify) for WhatsVault, contract,
type, lint and build checks. Restart your on-demand daemon after testing.

## Layout

| Path | What |
|---|---|
| `src/comms/core/` | Transport-neutral core: `comms.db` (SQLCipher), the directory, campaigns, the audit chain, keys, backup, retention |
| `src/comms/services/` | Every read and write the tools perform |
| `src/comms/mcp/` | The tool catalog, dispatch, HTTP `/mcp`, the stdio proxy (`comms mcp --stdio`), OAuth for remote clients |
| `src/comms/runtime/` | The daemon's composition, listeners, workers, settings (`comms.json`) and operator commands |
| `src/comms/transports/telegram/` | The Telegram bot and user adapters; the only Telethon importer |
| `src/comms/transports/whatsapp/` | The WhatsApp Cloud API, webhooks and relay client |
| `src/comms/transports/instagram/` | The Instagram actor (proposed A49): the pinned Graph client, accounts, the publishing ledger and the outcome table |
| `src/comms/transports/pinterest/` | The Pinterest actor (proposed A50): the pinned v5 client and OAuth exchange, the one video upload, accounts, the Pin ledger and the status table |
| `transports/whatsapp/` | WhatsVault, imported with its history (`docs/provenance/whatsvault.md`) |
| `relay/` | The Cloudflare Worker relay (TypeScript) |
| `formal/` | Bounded executable models of the safety rules (`formal/README.md`) |
| `site/` | The public W-Vault pages (privacy policy), published by `.github/workflows/pages.yml` |
| `src/telegram_mcp/` | The legacy `telegram-mcp` CLI forwarder |

## Documents

- **Specifications:** `docs/comms-spec-v0.3.md` (current). It says which parts of
  `docs/comms-spec-v0.2.md` and the frozen `telegram-mcp-v0.1.10-final-engineering-spec.md`
  still apply. The proposed Instagram amendment is `docs/instagram-spec-v0.6.md`; the proposed
  Pinterest amendment is `docs/pinterest-spec-v0.1.md`.
- **Evidence and rulings:** `docs/verification/` (`comms-v0.3.md`, `comms-v0.3-rulings.md`,
  `comms-relay.md`, the actor matrix and the Telegram RPC review).
- **Runbooks:** `docs/runbooks/`.
- **Designs and plans,** kept as they were approved: `docs/superpowers/`.
- **The audit trail of every change:** `AGENT.md` and `CHANGELOG.md`.

Never commit credentials, session files or keys. `.gitignore` carries the baseline, and secrets
live in the daemon's secret store and the macOS Keychain only.

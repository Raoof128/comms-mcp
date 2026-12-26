# Comms MCP gateway — working agreement

Comms serves one owner across Telegram, WhatsApp and the proposed Instagram and
Pinterest actors. The current catalog contains 175 tools. Version 0.3 introduced
typed writes under `owner_full_admin`. The owner's command authorizes the action.
The frozen product specification is
`telegram-mcp-v0.1.10-final-engineering-spec.md`
(SHA-256 `36b67f488415f2ab1c44b8d906de7f192fbe0dc562a2aeac76938b24c4a61b0a`);
it controls wherever anything else is silent.

**Implementation history.** Phases 1–3 are complete and qualified (synthetic
protocol, privileged runtime and consent, disclosure receipts, budgets, audit
chain and anchor). **Phase 4a is complete:** `telegram_list_projects` and
`telegram_resolve_project` succeed for real through the authenticated
loopback ingress (`runtime/ingress.py`), a daemon-delivered consent prompt
(`consent/prompter.py`), live SQLite authority and the Phase-3 coordinator,
with receipts that verify persisted and offline. `runtime/composition.py` is
the only wiring point. **Phase 4b is on `main`** (merged at `cd1434e`):
`telegram-mcp daemon`, Touch-ID-approved admin commands bound to their exact
request, raw reviewed Telegram login, and `list_chats`, `resolve_peer`,
`get_messages` and `get_unread` against a fake transport. The adapter owns
the MTProto boundary (`telegram/telethon_adapter.py`: one send per request,
per-operation allowlist and work budget; Telethon's login helpers are never
used). **Phase 4c is on `main`** (merged at `0a11bb9`): `get_context` and both
searches, so all nine sensitive tools are served on the fake transport. The
searches are per peer only, with a pure continuation engine
(`telegram/search.py`) and signed §23D coverage whose counters are measured.
`bounds.PageBudget` holds every read to both §13.2 caps (bytes and 32,000
codepoints). A page ends only on Telegram's own signal (`_page_end`).
Evidence: `docs/verification/phase-4.md`, `telegram-rpc-review.md`.
**Phase 5a is on `main`** (merged at `f3047da`): the operator surface runs on
one transaction runner (`ipc/handlers/_wrapper.py`; audited admin events share
the disclosure append guard and anchor), one policy evaluator with traces
(`authority/policy.py`; retrieval decides chat class through `admit_live`),
metadata-effective access and `policy explain/simulate/diff` (semantic
simulate-equals-commit over every simulatable command; bound `tps_` stages).
Evidence: `docs/verification/phase-5.md`. 5b (revoke, rotation, retention,
recovery, chain epochs) is designed, not built.
**Comms consolidation 5b-1** (branch `comms-5b1`): the Telegram implementation was relocated
mechanically to `comms.transports.telegram` (AST-equivalent to its pre-move tree;
design `docs/superpowers/specs/2026-09-24-comms-consolidation-design.md`). The
`telegram-mcp` and `comms` CLIs both work, and every frozen wire, logger name and
on-host identifier is unchanged. Evidence: `docs/verification/comms-5b1.md`.
**Comms 5b-2** (branch `comms-5b2`): WhatsVault is imported intact at `b6fd51a` under
`transports/whatsapp/` with full history (tree-hash proven; `docs/provenance/whatsvault.md`),
importable as `whatsvault` in the one Python 3.12 environment. Its suite runs under its own
pytest config (command above). The subtree is edited only under a ruling: every divergence from the
imported tree is listed per ruling in `tests/integration/test_whatsvault_provenance.py`.
**Comms 5b-3** (branch `comms-5b3`): owner-direct authority. The consent
subsystem is deleted; receipts are v2 `owner_direct` (v1 kept byte-identical,
verified by `proof_version`); admin authority is peer credentials; retired
identifiers are tombstoned. Evidence: `docs/verification/comms-5b3.md`. The
history above describes each phase as it shipped; where it mentions consent,
prompts or Touch ID, v0.2 has since retired them.
**Comms 5b-4** (branch `comms-5b4`): the campaign core in `src/comms/core/`, on
fake transports only. It has an encrypted `comms.db` (SQLCipher, fail-closed), a
directory with shared delivery identities, campaigns frozen into immutable
generations of deduplicated jobs, one reducer, an engine whose only exception
boundary is `deliver`, cancel/retry/resolution/provider updates, a scheduling time
gate, and recovery that never resends. It is proved by a bounded model
(`formal/campaign_model.py`) and a differential walk. No CLI or real adapter yet
(5d/5e). Evidence: `docs/verification/comms-5b4.md`.
**Comms v0.3** (branch `comms-v0.3`; local tags `comms-v0.3-part-{a,b,c,d}`, none pushed):
spec `docs/comms-spec-v0.3.md` (D5 `owner_full_admin`: typed writes; host permission UX is the
only prompt layer). Part A sealed the legacy chain into the comms chain; B added durability,
audit, keys, retention, recovery and backup; C built four adapters (`telegram_bot`,
`telegram_user`, `whatsapp_cloud`, `whatsapp_webhooks`); D built the service layer
(`src/comms/services/`), the 109-tool catalog (`src/comms/mcp/`, digest pinned), `comms mcp`
(stdio proxy with `cml1` leases; HTTP `/mcp`, `cml1` locally and OAuth remotely), the generated
CLI, three isolated listeners, and the smoke over the real comms composition. Not yet: the
daemon serving `comms.db` (blocks every P §88 owner acceptance row), 13 tools `NOT_OFFERED`,
most operator commands. Evidence: `docs/verification/comms-v0.3.md`; rulings
`docs/verification/comms-v0.3-rulings.md`.
**D39-PRE / Runtime Completion** (branch `comms-v0.3-d39pre`; plan
`docs/superpowers/plans/2026-09-25-comms-v0.3-d39-pre.md`): `comms daemon` holds `comms.db` and
serves everything — `comms keys provision` first (local), then `comms daemon`, `comms cutover run`
(writes are held until it completes), `comms doctor` (read-only). One composition root
(`src/comms/runtime/assemble.py`); `comms selftest-daemon` is the same daemon with local providers
injected, and the smoke's `phase_v03_daemon` (D39-A) drives it through the installed binary only.
Operator commands live in `src/comms/runtime/operator/`.
Evidence: `docs/verification/comms-v0.3.md` (D39-PRE); rulings R-E1 to R-E17.
**Catalog amendment** (branch `comms-v0.3-catalog`; plan
`docs/superpowers/plans/2026-09-25-comms-v0.3-catalog-amendment.md`; spec A45 and A46): 129 tools,
none `NOT_OFFERED`. The directory is managed over MCP (`comms_directory_*`, identities input only);
WhatsApp groups are `grp_` destinations; `comms_context_person`; full admin on both Telegram APIs,
pinned by `docs/verification/comms-v0.3-actor-matrix.md`; staged media (`upl_`, memory only); Graph
v26.0. Exit: `tests/security/test_catalog_amendment_exit.py`.
**A47** (branch `comms-v0.3-a47`; plan `docs/superpowers/plans/2026-09-26-comms-v0.3-a47.md`): the
user account marks a person's conversation read (`messages.readHistory`, the one lifted
prohibition); Telegram media is first class: `med_` refs from context items (schema v8
`media_facts`), download on both APIs (a borrowed sender off the home DC), `comms_message_send_media`
on all three actors, and the user account's upload. 130 tools. A file-carrying call fits one 64 KiB
request or frame (32 KiB raw per chunk, slice or inline file). Exit: `tests/security/test_a47_exit.py`.
**WhatsApp relay, A48** (branch `comms-relay`; plan `docs/superpowers/plans/2026-09-27-comms-whatsapp-relay.md`):
- **The relay.** A Cloudflare Worker (`relay/`, TypeScript, Vitest in workerd) holds Meta's webhooks `age`-encrypted to the Mac for 30 days, so the daemon can run on demand. It never holds the app secret (D-R1).
- **The daemon side.** The daemon's `relay` loop pulls with signed requests, verifies, stores through the inbox, and acks. `comms relay setup` prints the owner's deploy steps. Runbook: `docs/runbooks/whatsapp-relay.md`.
- **Evidence:** `docs/verification/comms-relay.md`.
- **Exit test:** `tests/security/test_relay_exit.py`.
**Instagram, proposed A49** (branch `comms-instagram-spec`; spec `docs/instagram-spec-v0.6.md`; plan `docs/superpowers/plans/2026-10-04-comms-instagram.md`; not adopted until ruling R-IG0):
- **The actor.** `instagram`, one per account (`iga_`), over `graph.instagram.com` pinned in `transports/instagram/http.py`. Accounts live in `comms.json` (`instagram.accounts`: label, `writes`, `dms`) and in three tables of their own (schema v10; v11 lets the ledger record a Story, R-IG10); tokens are `meta-ig-access-token.<alias>`, added at the hidden prompt with `comms transport instagram account add`.
- **The tools.** 27 `comms_instagram_*` tools (17 reads, 10 writes; 175 in the full catalog; Story reads R-IG11; container status, comment and private reply R-CAT1). Every id is a ref (`igk_`, `igm_`, `igc_`, `igp_`); captions, comments and DMs only in `untrusted_text`. Publishing (posts, Reels, carousels and Stories) is three single-effect CREATEs on the `igk_` ledger (the 400-a-day budget); six tools carry `requires_user_interaction`. Every caption, comment and DM is laid out by `transports/instagram/layout.py` (R-IG12). The daemon refreshes a token near expiry; an expired one needs `account reauth <alias>`.
- **Evidence:** rulings R-IG1 to R-IG12 and R-CAT1 in `docs/verification/comms-v0.3-rulings.md`; live gates GI-1 to GI-8 in `docs/runbooks/live-acceptance-instagram.md` (owner-run).
- **Exit test:** `tests/security/test_instagram_exit.py`.
**Pinterest, proposed A50** (branch `comms-pinterest`; spec `docs/pinterest-spec-v0.1.md`; plan `docs/superpowers/plans/2026-11-02-comms-pinterest.md`; not adopted until ruling R-PN0):
- **The actor.** `pinterest`, one per account (`pna_`), over Pinterest REST API v5 pinned in `transports/pinterest/http.py` (`api.pinterest.com`, or the sandbox host for an account marked `sandbox`). Accounts live in `comms.json` (`pinterest`: `app_id`, `redirect_uri`, `daily_pin_budget`, `accounts` with label, `writes`, `sandbox`) and in four tables of their own (schema v12). OAuth: `comms credential set pinterest-app-secret`, `comms transport pinterest auth-url <alias>`, then the entire redirect URL at the hidden prompt within 15 minutes with `comms transport pinterest account add <alias>` or `account reauth <alias>`; two staged secrets per account (`pinterest-access-token.<alias>`, 30 days; `pinterest-refresh-token.<alias>`, 60 days, `comms transport pinterest token refresh --due` every six hours while running).
- **The tools.** 18 `comms_pinterest_*` tools (13 reads, 5 writes; 175 in the catalog). Every id is a ref (`pnb_`, `pnp_`, `pnv_`); titles, descriptions and board names only under `untrusted` or `untrusted_text`. A Pin is one CREATE on the `pnp_` ledger (the rolling 24-hour budget counts unknown outcomes, default 50); a video is one upload of a staged `upl_` (16 MiB) to Pinterest's signed URL under `amazonaws.com`, then a Pin once `media_status` is `succeeded`. Three tools carry `requires_user_interaction`. Pinterest's Trial access shows API-created Pins only to their creator; Standard access needs Pinterest's review.
- **Evidence:** rulings R-PN1 to R-PN4 in `docs/verification/comms-v0.3-rulings.md`; live gates GP-1 to GP-7 in `docs/runbooks/live-acceptance-pinterest.md` (owner-run).
- **Exit test:** `tests/security/test_pinterest_exit.py`.
**Instagram and Telegram audit** (branch `comms-audit-fixes`, 2026-12-25; rulings R-TG5 to R-TG7, R-IG12, R-CAT1):
- **Threads.** Tool calls run on `runtime/lanes.py`; one `Turn` (`core/turn.py`) guards `comms.db` and is given up only inside `provider_io` (`transports/net.py`). New provider calls must go through it.
- **The Telethon adapter** is `telethon_adapter.py` (session, client, sends) plus `mtproto_rpcs.py`, `mtproto_admin.py`, `mtproto_views.py` and `mtproto_refusals.py`; no other module imports Telethon.
- **Queued work** checks for a stopped worker generation and, for effects, the audit latch after acquiring its turn. A delivery records the result of a started attempt and checks the latch before revalidating the next job (R-TG8).
- **Live evidence** from earlier versions does not cover the December options, tools or concurrency changes.
**Renamed to `comms-mcp`** (2026-10-05): the GitHub repository and the Python distribution
(`pyproject.toml`, `uv.lock`). Everything frozen keeps its name: the `telegram-mcp` console script,
the Keychain service, `/private/var/run/telegram-mcp`, logger names and every wire. The public
pages moved to `https://raoof128.github.io/comms-mcp/`, so W-Vault's Privacy Policy and data
deletion URLs in the Meta app settings must point there.
**Live history.** A Meta webhook reached the archive via the relay on 27 September 2026.
Telegram bot and user tests followed on 28 September (R-TG1 to R-TG4). The
[October Instagram run](docs/verification/live-acceptance/2026-10-05-instagram.md)
covers some GI cases. The [December checks](docs/verification/comms-v0.3.md#verification-on-26-december-2026)
used scripted providers and verified the local MCP catalog. D39-B and the remaining
owner checks are open. The live conformance adapters currently report `NOT_CONFIGURED`
even with account descriptions. A skipped case gives no live evidence.

## Non-negotiables

- **No production claim** until Gates A–R pass for the exact artifact. Current
  gate status lives in `docs/verification/phase-2a.md` and `phase-2b.md`; every
  gate there is PARTIAL, and each says what is missing.
- **Never commit** Telegram credentials, session files, keys or private
  material, and never log them. `.gitignore` carries the Appendix B baseline.
- **Fail closed.** A check that cannot be performed reports that it was
  skipped; it never reports success. `doctor --production` failing in this
  phase is correct behaviour, not a bug.
- **No test-only flags in production paths.** Headless testing goes through
  separate `selftest-` subcommands or injected seams (such as the
  coordinator's `crash_at`), never a branch inside a real path.
- **One copy of each shared rule.** The strict JSON decoder, the JCS encoder,
  the frame codec and the opaque-ref minter each exist once and are imported;
  a second copy is the defect.
- **Read `AGENT.md` and `CHANGELOG.md` before editing**, and append a dated
  `**Raouf:**` entry to both afterwards with Scope, Summary, Files changed,
  Verification and Follow-ups. This is the project's audit trail.

## Verify

```bash
uv sync --locked
(cd relay && npm ci && npm run check)            # types, tsc and 15 Vitest tests in workerd
uv run python scripts/extract_contracts.py --check
uv run pytest -q                                  # 6,354 collected, four opt-in skips on the development host
uv run python scripts/e2e_smoke.py                # 127 checks, end to end (53 against a real daemon; every tool swept; the relay under wrangler dev)
uv run pytest tests/formal -q -s                  # 57 passed: 544 states/22 assertions; campaign 96,528/11; operations 4,728
uv run ruff check src tests scripts
uv run ruff format --check src tests scripts
uv run mypy src/comms src/telegram_mcp
uv build
(cd transports/whatsapp && ../../.venv/bin/python -m pytest -p no:randomly -p no:cacheprovider)  # WhatsVault: 450 passed
```

Host-touching tests are opt-in and never run by default:

```bash
uv run pytest -q --run-platform-gated             # service accounts, host probes
uv run pytest tests/telegram/test_testdc.py --run-telegram-testdc -q -s   # Test DC (TG_TESTDC_* + Keychain)
```

The smoke is not the suite. The suite proves each unit; the smoke drives the
shipped artifacts — the demo server over a real TCP socket, the schema on
disk, real Unix sockets, the installed CLI, the real ingress into the real
coordinator — and prints one ledger. Both must pass before any claim of done.

## Map

Telegram code lives in `src/comms/transports/telegram/` (paths below are relative
to it unless they start at the repo root). `src/comms/core/` is the transport-neutral
campaign core, which never imports a transport; `src/telegram_mcp/` is only the legacy
CLI forwarder.

| Area | Where |
|---|---|
| Ten frozen tool contracts | `contracts/*.json`, loaded by `contract.py` |
| MCP surface | `server.py`, `dispatch.py`, `validation.py`, `results.py` |
| Runtime lifecycle, lock, launcher | `runtime/` |
| Keys (consent keys retired, not erased) | `keys/` |
| Authority, refs, cursors, epochs | `authority/` |
| Schema, migrations, settings | `storage/` |
| Admin socket (peer-credential authority), leases, tunnel pins | `ipc/` |
| Disclosure coordinator, budgets, receipts, audit chain | `disclosure/` |
| Bounded formal model | `formal/`, `SECURITY-MANIFEST.json` |
| Telegram adapter (only Telethon importer), reads, daemon | `telegram/`, `runtime/daemon.py` |
| Health checks | `doctor.py` |
| Plans and design | `docs/superpowers/` |
| Campaign core: `comms.db`, directory, freeze, reducer, engine, recovery (repo root) | `src/comms/core/`, `formal/campaign_model.py` |
| Services: every read and write (repo root) | `src/comms/services/` |
| MCP catalog, dispatch, HTTP, stdio proxy, OAuth (repo root) | `src/comms/mcp/` |
| Comms composition, facades, listeners, the daemon's comms side (repo root) | `src/comms/runtime/` (`assemble.py`, `serve.py`, `workers.py`, `state.py`, `provision.py`) |
| Operator commands (repo root) | `src/comms/runtime/operator/` |
| `comms` CLI (repo root) | `src/comms/cli.py`, `src/comms/cli_commands/` |
| Instagram actor, proposed A49 (repo root): Graph client, accounts, ledger, publishing, classifier | `src/comms/transports/instagram/`; service `src/comms/runtime/instagram.py`; operator `src/comms/runtime/operator/instagram.py` |
| Pinterest actor, proposed A50 (repo root): v5 client and OAuth exchange, the video upload, accounts, ledgers, publishing, classifier | `src/comms/transports/pinterest/`; service `src/comms/runtime/pinterest.py`; operator `src/comms/runtime/operator/pinterest.py`; metric tables `src/comms/core/providers/pinterest_analytics.py` |
| Evidence, gates, deviations | `docs/verification/` |

## Frozen wires — changing these breaks both halves

- **TG-JCS-v1**: sorted ASCII keys, `,`/`:` separators, literal UTF-8, escape
  only `"`/`\`/U+0000–U+001F. Floats, lone surrogates and non-ASCII keys are
  fatal. One copy: `src/comms/core/canonical.py`. Byte-equality vectors:
  `tests/fixtures/canonical/jcs_vectors.json`.
- **Receipt proofs** `tg-mcp-disclosure/v1` (historical, consent fields) and
  `tg-mcp-disclosure/v2` (owner-direct, `soft_threshold_exceeded`), selected by
  the stored `proof_version` — `docs/comms-spec-v0.2.md`.
- **Call binding**: `SHA256("comms-call-binding/v1\0" || JCS({args, nonce, tool}))`.
- **Campaign-core domains** (`src/comms/core/domains.py`, the only home):
  `comms-delivery-idem/v1`, `comms-campaign-snapshot/v1`, `comms-campaign-target/v1`,
  `comms-campaign-recipients/v1`. Every `comms-*` literal is pinned by
  `tests/security/test_comms_wire_frozen.py`.
- **`tgml1` bearer leases** — spec §9.7.1, exactly.
- **Key ids** are `<kind>:sha256:<64 hex>`, recomputed on load, never stored.

**Tombstoned** (comms spec v0.2): the consent challenge, `ApprovalEnvelope`,
the display digest, RV-1, the `PROMPT` / `APPROVAL` / `DENIAL` frames, the
admin-approval domains, `tgu_`, `PRESENCE_REQUIRED`, and the consent keys.
They never come back under a new meaning; `tests/security/test_tombstones.py`
and `test_comms_protocol_frozen.py` pin that.

## Conventions worth knowing

- Errors carry fixed, non-enumerating strings; the code goes in
  `structuredContent`, never in the human-readable text.
- `ruff` runs with a broad default rule set. Uniform `ValueError` on
  validation is the house style, with a `# noqa: TRY004 -- …` and a reason.
- AF_UNIX paths cap near 104 bytes, so socket tests `chdir` into `tmp_path`
  and use a relative directory.

## Host state (this Mac)

A real Secure Enclave approval key and a transport key are still paired to the
old certificate-signed consent bundle. Comms v0.2 retired both; deleting them
and uninstalling the bundle is an owner-approved runbook step
(`docs/comms-spec-v0.2.md`), never automated. Service accounts, `/private/var/run/telegram-mcp`
and the tunnel certificates have **not** been installed — both installers are idempotent and
print their plan with `--dry-run`.

The live runtime runs under the owner's own user instead: state in
`~/Library/Application Support/comms/state`, the runtime directory beside it in `…/comms/run`,
and the daemon on `local_port` 8866 (8766 and 8767 stay free for the gate's host probes). The
daemon is started when it is needed, never at login (the owner's choice, 2026-12-25; `scripts/install_launch_agent.sh` exists
and is not installed), so check it is listening before live work, and stop it before the full
gate. The WhatsApp relay is `https://comms-relay.<account>.workers.dev`.

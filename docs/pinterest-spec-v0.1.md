# Pinterest for comms: specification v0.1 rev 3 (proposed amendment A50)

**Status** — Proposed, revision 3, 26 December 2026 (Australia/Sydney). R-CAT3 reconciles this text with the 175-tool catalog, including 18 Pinterest tools. This revision changes no behavior. Owner-run live acceptance and formal adoption under R-PN0 remain open. `docs/comms-spec-v0.3.md` stays pinned. The Instagram proposal (A49) is the design precedent and still awaits R-IG0.

**Revision history** — Revision 2 documented the sign-in, renewal, budget, media, paging and preview changes in R-PN3 and R-PN4. They retained the original 13 reads, five writes and three interaction flags.
**Owner:** Raouf.
**Plan:** `docs/superpowers/plans/2026-11-02-comms-pinterest.md`.
**Stack:** Python 3.12, `uv`, the comms daemon, `mcp` 2.2.0, `httpx` through `pinned_client` and `suffix_pinned_client`.
**Scope:** read boards, Pins and analytics; publish image, carousel and video Pins to a board; edit and delete the account's own Pins; create boards; one or more Pinterest business accounts the owner owns.

✅ marks facts checked against Pinterest’s official pages and OpenAPI description (`pinterest/api-description` v5 `5.28.0`) on 2 November 2026. 🧪 marks live checks in section 11. ℹ️ marks inferences.

---

## 0. Why Pinterest joins comms, and not a third-party server

comms D4: `comms mcp` is the single AI surface. Pinterest announced its own MCP on 17 June 2026 for selected advertising partners; it is not a generally available organic-publishing integration. Community servers exist (`clugtu/pinterest-mcp`, `aymandakirgh/pinterest-mcp`); each is a second trust boundary with its own credential handling and no audit. comms already has what they lack: typed tools (A29), request-id idempotency (A28), one mutation executor (A28, A41), the anchored audit chain (A7, A8), the secret store (A13, A38), typed egress (A44), host-side permission prompts (R-A20) and the Instagram pattern for a per-account publishing actor (A49). So Pinterest is a native adapter over Pinterest REST API v5.

## 1. Decisions

| # | Decision |
|---|---|
| D-P1 | **Pinterest is a comms actor**, `pinterest`, with transport `pinterest`. `ADAPTER_CONTRACTS` gains `"pinterest": {capability, admin}` (an amendment to A18's list). No context source: Pinterest reads are served by their own tools, as Instagram's are (R-IG2). |
| D-P2 | **API v5 only**, `https://api.pinterest.com/v5/…` ✅, pinned in code. An account marked `sandbox` in `comms.json` is pinned to `https://api-sandbox.pinterest.com` ✅ instead; Sandbox cannot make video Pins ✅. The deprecated v3 and the `client_credentials` grant are never used. |
| D-P3 | **Host permission prompts (D5).** `comms_pinterest_pin_preview` checks a proposed Pin without creating it. All five writes appear in the host ask list. `pin_create`, `pin_delete` and `board_create` also carry `requires_user_interaction` (section 9). Comms authority stays `owner_full_admin`. |
| D-P4 | **OAuth 2.0 authorization code, continuous refresh.** The owner opens the authorization URL (`comms transport pinterest auth-url <alias>` prints it), signs in, and pastes the full redirect URL at the hidden prompt of `comms transport pinterest account add <alias>`. The daemon checks the registered destination and a single-use state bound to the alias and valid for 15 minutes. The daemon exchanges it at `POST /v5/oauth/token` with `Authorization: Basic base64(app_id:app_secret)` ✅ and keeps **two staged secrets per account**: `pinterest-access-token.<alias>` (30 days ✅) and `pinterest-refresh-token.<alias>` (60 days, refreshable indefinitely ✅). The app secret is the static purpose `pinterest-app-secret`; the app id and redirect URI are non-secret settings in `comms.json`. |
| D-P5 | **Accounts are refs.** The `pna_` identifies a registration. Its Pinterest user id stays inside SQLCipher `comms.db` and is disclosed only through `comms_admin_identity_inspect` (A44, A45). `pin_preview` and every write require an explicit `account` alias. Other account reads may use `pinterest.default`. |
| D-P6 | **Egress.** `PinterestApi` pins one origin per account through `pinned_client`; the token travels only in `Authorization: Bearer`. A video's bytes go once to the `upload_url` Pinterest returns (`pinterest-media-upload.s3-accelerate.amazonaws.com` ✅ in the reference), through `suffix_pinned_client(("amazonaws.com",))`, with **no** Authorization header ✅ (🧪 GP-4 pins the real host). A Pin's image URL and link the model supplies are validated syntactically (`transports/instagram/urls.py`'s `public_url`, one copy) and passed to Pinterest, which fetches the image; comms never fetches them (A26). |
| D-P7 | **Publishing is one CREATE per Pin on the `pnp_` ledger**, with a comms-side ceiling. Pinterest creates a Pin in one call (`POST /v5/pins` ✅, no container). comms records every Pin it created (`pinterest_publications`) and refuses a create once the account reaches `daily_pin_budget` in a rolling 24 hours, including any creates that may have succeeded (default 50; ℹ️ comms' own ceiling against a runaway agent, below Pinterest's Trial `org_write` 300 a day ✅). A video Pin names a `pnv_` whose upload comms made and whose status it reads once (`GET /v5/media/{id}` ✅) before creating the Pin: not `succeeded` is `FAILED MEDIA_NOT_READY` (or `MEDIA_FAILED`), nothing sent. |
| D-P8 | **Video upload is one CREATE.** `comms_pinterest_video_upload` registers the video with `POST /v5/media`, then makes one multipart POST with all the returned parameters. The `upl_` is memory-only and limited to 16 MiB (G8/D3). The adapter records `pnv_` only after a successful upload or a matching status that confirms receipt (section 8). The signed upload URL and parameters are never stored or returned. |
| D-P9 | **Analytics are reads with a closed metric set** from the OpenAPI description (`StandardPinMetricTypes`, `VideoPinMetricTypes`, the account's `QuerymetrictypesItems` ✅); dates are `YYYY-MM-DD`, at most 90 days back and 90 days wide ✅. Numbers only leave; `data_status` is passed as a closed enum. |
| D-P10 | **Non-goals:** ads, catalogs, shopping and billing (other scopes, other tools); board sections, board edit and delete; saving another user's Pin; secret boards and Pins (`*_secret` scopes are never requested); follower and following lists; search; comments (Pinterest's API has no comment endpoint ✅); webhooks (Pinterest has none for organic content ✅); videos over the staged upload limit. |
| D-P11 | **Trial access** (Pinterest's first tier) makes Pins and boards visible only to their creator ✅; Standard access needs Pinterest's review with an OAuth video demo ✅. comms cannot tell the tiers apart from the API, so `comms_pinterest_whoami` says nothing about visibility; the runbook does. |
| D-P12 | **Formal adoption remains open.** R-PN0 in `docs/verification/comms-v0.3-rulings.md` would authorize appending A50 and updating the pin for `comms-spec-v0.3.md`. |
| D-P13 | **Bounded calls without polling.** HTTP timeouts apply per phase, 15 s for the API and 25 s for the upload (16 MiB maximum). A first identity check and the optional status check on an ambiguous upload can take the operation past the proxy’s 30 s timeout. Reuse the same request id after a disconnect. Never resend an uncertain write with a new id. |

## 2. Pinterest facts (checked)

**API:** Pinterest REST API v5, base `https://api.pinterest.com/v5` ✅; a sandbox host `https://api-sandbox.pinterest.com` ✅ serving the same paths for Pins, boards, media and user accounts, not video Pins ✅. Bearer tokens ✅. Pagination by `bookmark` (`page_size` 1 to 250, default 25; the last page's `bookmark` is `null`) ✅.

**OAuth (✅):** authorization at `https://www.pinterest.com/oauth/?client_id=&redirect_uri=&response_type=code&scope=&state=`; token at `POST https://api.pinterest.com/v5/oauth/token`, `Authorization: Basic base64(client_id:client_secret)`, form `grant_type=authorization_code&code=&redirect_uri=` or `grant_type=refresh_token&refresh_token=`. Response: `access_token` (`pina…`, `expires_in` 2,592,000 s = 30 days), `refresh_token` (`pinr…`, `refresh_token_expires_in` 5,184,000 s = 60 days), `token_type` `bearer`, `scope`. Apps created on or after 25 September 2025 get the continuous refresh token automatically; older apps pass `continuous_refresh=true` ✅ (comms always sends it: harmless either way ℹ️). A refresh answers a new access token, and may answer a new refresh token 🧪 GP-2; comms keeps whichever it is given.

**Scopes (✅):** `boards:read`, `boards:write`, `pins:read`, `pins:write`, `user_accounts:read`. Never `*_secret`, never `ads:*`.

**Identity (✅):** `GET /v5/user_account` answers `id` (numeric), `username`, `account_type` (`PINNER`, `BUSINESS`), `business_name`, counts, `monthly_views`. comms compares `id`.

**Rate limits (✅):** Trial, 1,000 calls a day per app, `org_write` 300 a day; Standard, per minute per user per app (`org_read` 1,000, `org_write` 100, `org_analytics` 60). Headers `x-ratelimit-limit`, `x-ratelimit-remaining`, `x-ratelimit-reset` on every answer. A refusal is HTTP 429.

**Errors (✅ shape):** `{"code": <int>, "message": "…"}` with the HTTP status; apps registered on or after 14 September 2026 may answer 403 `PINNER_DATA_ACCESS_DENIED` for a non-business user's board or Pin ✅. comms classifies by HTTP status (section 8); the message is untrusted and never leaves.

**Pins (✅):** `POST /v5/pins` body: `board_id` (numeric), `title` ≤ 100, `description` ≤ 800, `link` ≤ 2048, `alt_text` ≤ 500, `board_section_id`, `dominant_color`, `ai_disclosures.values[]` of `AI_MODIFIED` or `SYNTHETIC_PERFORMER`, `media_source` one of `image_url {url}`, `multiple_image_urls {items[2..5] of {url, title, description, link}, index}`, `video_id {media_id, cover_image_url | cover_image_data+cover_image_content_type | cover_image_key_frame_time}`, and (never used here) `image_base64`, `multiple_image_base64`, `pin_url`. Answer: the Pin (`id`, `created_at`, `creative_type`, `media.media_type`, `board_id`, `is_owner`). `PATCH /v5/pins/{id}` edits title, description, link, alt text and board; `DELETE /v5/pins/{id}` answers the Pin. Video processing takes seconds; `creative_type` reads `REGULAR` until it is `VIDEO` ✅. A video Pin needs a cover image or the request is 400 ✅.

**Media (✅):** `POST /v5/media {media_type: "video"}` answers `media_id`, `upload_url`, `upload_parameters` (S3 presigned POST fields: `key`, `policy`, `x-amz-*`, `Content-Type`); the file is POSTed as `multipart/form-data` with every parameter as a field plus `file` (`.mp4`, `.mov`, `.m4v`); 204 on success; `GET /v5/media/{media_id}` answers `status` in `registered`, `processing`, `succeeded`, `failed`.

**Boards (✅):** `GET /v5/boards` (`privacy` filter), `GET /v5/boards/{id}`, `GET /v5/boards/{id}/pins`, `POST /v5/boards {name, description, privacy}`. Up to 2,000 boards per account; 200,000 Pins ✅.

**Analytics (✅):** `GET /v5/pins/{id}/analytics?start_date&end_date&metric_types&app_types&split_field` (category `org_analytics`, no sandbox); `GET /v5/user_account/analytics?start_date&end_date&metric_types&from_claimed_content&pin_format&app_types&content_type&source&split_field`. Answers keyed `ALL` (or a split) to `{summary_metrics, daily_metrics[{date, metrics, data_status}], lifetime_metrics}`.

**Sizes (ℹ️ third-party guides; Pinterest's Pin-specs page is behind the site's JavaScript):** images 2:3 recommended (1000 × 1500), JPEG or PNG; video `.mp4`, `.mov`, `.m4v`, 4 s to 15 min, up to 2 GB on Pinterest (16 MiB through comms, D-P8).

## 3. The actor

```
src/comms/transports/pinterest/
  __init__.py
  http.py        # PinterestApi: pinned origin, Bearer, one call per request; token exchange with Basic
  upload.py      # the one multipart POST of a staged video to Pinterest's upload_url
  config.py      # the comms.json section (app_id, redirect_uri, default, daily_pin_budget, accounts)
  store.py       # the four v12 tables: accounts, objects (boards, pins), media uploads, publications
  accounts.py    # the configured accounts at runtime, the lazy /user_account identity check
  capability.py  # PinterestCapability: snapshot per account (ceiling, identity)
  classify.py    # HTTP-status classification for writes; read refusals
  items.py       # board, pin, profile, analytics items; untrusted text
  publish.py     # pin_create, pin_update, pin_delete, board_create, video_upload; quota; preview checks
  admin.py       # PinterestAdmin: validate() and invoke() for every write capability
  doctor.py      # per-account findings
src/comms/core/providers/pinterest_analytics.py  # the metric tables, data only
src/comms/mcp/tools/pinterest.py   # the 18 ToolSpec entries, in catalog order
src/comms/runtime/pinterest.py     # PinterestService, every tool's one service (A37; R-IG4)
src/comms/runtime/operator/pinterest.py  # the operator commands and PinterestOperator
```

`http.py` and `upload.py` are the only importers of `httpx` in the package and join `NETWORK_MODULES` (`tests/security/test_egress.py`). The access token is read from the secret store once, shape-checked (`[A-Za-z0-9_.\-]{20,2048}`, comms' rule ℹ️), sent only in `Authorization`, and never appears in a URL, a log, a `repr` or an error. Every id joins a path only after `\A[0-9]{1,24}\Z`; every resource is one of a closed set (`user_account`, `boards`, `pins`, `media`, `oauth/token`, and the `pins`, `analytics` sub-resources). The app secret is read for one `oauth/token` call and dropped. Transport errors are `GraphTransportError("not_sent" | "ambiguous")` (one copy, `transports/whatsapp/cloud/http.py`).

`pinterest_adapters` in `runtime/adapters.py` builds one `PinterestApi` for each configured, registered alias with an active access token. It wires the accounts, capability, admin and publisher. Construction performs no network I/O. The separate renewal worker can run at startup. `comms selftest-daemon` uses the same transport seam for the API and upload hosts.

## 4. Accounts

### 4.1 Refs and identities
- New prefixes in `CORE_PREFIXES`: `pna_` (account), `pnb_` (board), `pnp_` (Pin), `pnv_` (a video upload). Disjoint from every other registry (`test_v03_prefixes_disjoint_from_telegram_whatsvault_and_5b4`).
- Aliases follow the Instagram grammar (`[a-z0-9_-]{1,32}`, none of the secret-like words), one copy in `core/keys/purposes.py`.
- A `pna_` row holds alias, `user_id`, `access_expires_at`, `refresh_expires_at`, `last_identity_check_at`, `removed_at`. A `pnb_` or `pnp_` row holds account, kind and the provider identity. A `pnv_` row holds account, `media_id`, `created_at`, `status` as last seen. A `pinterest_publications` row holds the account and the `pnp_` object a `pin_create` made, with its time: the budget ledger. Schema migration **v12**; no existing table changes.

### 4.2 Secret purposes (A9, A13, A38)
- `pinterest-app-secret`: static, `opaque`, `staged`, destroyed `at_rotation`. Its proof is local: printable ASCII, 16 to 256 characters (Pinterest gives no whoami for an app secret alone).
- `pinterest-access-token.<alias>` and `pinterest-refresh-token.<alias>`: `opaque`, `staged`, `at_rotation`, parameterised by alias like `meta-ig-access-token.<alias>`.
- Proof on `account add`: the exchanged access token must answer `GET /v5/user_account` with a numeric `id` not held by another live account. On `token refresh`: the new access token must answer the registered `id`.

### 4.3 Settings (`comms.json`, non-secret, no identities)
```json
"pinterest": {
  "app_id": "1234567",
  "redirect_uri": "https://example.com/pinterest/",
  "default": "studio",
  "daily_pin_budget": 50,
  "accounts": {
    "studio": {"label": "Example Studio", "writes": true, "sandbox": false}
  }
}
```
`app_id` is 1 to 32 digits and `redirect_uri` is an HTTPS URL registered in the Pinterest app. `daily_pin_budget` ranges from 1 to 300. The per-account `writes` policy prevents unauthorized mutations, although identity verification can require a read. `sandbox` selects the sandbox host.

### 4.4 Operator commands (A37, never tools)

- Store the app secret with `comms credential set pinterest-app-secret`.
- `comms transport pinterest auth-url <alias>` creates a fresh sign-in for one alias. The daemon retains a digest of the state in memory. It expires after 15 minutes, on replacement, on account removal or on daemon restart.
- At the hidden prompt of `comms transport pinterest account add <alias>`, paste the entire redirect URL. The configured destination and fixed query parameters must match. Exactly one nonempty code and state are required. A matching sign-in is consumed before the exchange. The daemon verifies the returned identity, rotates both credentials, audits registration and reloads the adapters.
- For an existing registration, `account reauth <alias>` follows the same flow and must prove the registered identity. It keeps the account ref and all associated refs. Credential slots rotate separately. If storage fails between rotations, repeat reauthorization.
- `account list` reports the registered and configured accounts. `account remove <alias>` revokes local credentials. `token refresh` takes one of `--alias <alias>`, `--all` and `--due`. Each account reports its own result. The daemon checks due accounts at startup and every six hours while running. Reloads preserve the next scheduled check.
- `--due` selects configured accounts with fewer than ten days left on the access token (including expired access tokens) while the refresh token remains valid. On rotation, only replaced tokens change expiry. If the identity check is unavailable, keep the prior access token and save a new refresh token if supplied. A confirmed different identity rejects both candidates.
- `comms doctor` checks local metadata for missing and expiring credentials. `comms transport pinterest doctor` also tests active identities and distinguishes rejection, mismatch and an unavailable probe. Never probe an alias absent from settings.

### 4.5 Per-call safety

The first use of an account checks the registered user id. Both `whoami` and `profile_get` check it on every call. A rejected identity probe clears the cached check. An identity mismatch blocks the account even if an earlier check completes late. Multi-step writes recheck the block before sending a file or creating a video Pin. Account-scoped results include `account`, `account_ref` and `untrusted.account_username`.

## 5. Tool catalog (18 tools, `comms_pinterest_*`)

Tool names below omit the `comms_pinterest_` prefix and follow catalog order. `account_list` takes no account. `pin_preview` requires `account` even though it is read-only. The other reads accept an optional alias. Every write requires `account` and `request_id`.

Paged reads accept `limit` from 1 to 100 and default to 25. `next_cursor` wraps the provider bookmark in a client-bound `cur_` for the `pna_` account and query. A malformed page, an oversized response or a repeated bookmark returns `PROVIDER_UNAVAILABLE`. Board and Pin detail reads verify the returned resource id. Only a matching media id and recognized status can confirm a video (R-PN4).

### 5.1 Reads (13, no `request_id`)

| Tool | Pinterest call | Result |
|---|---|---|
| `account_list` | none | configured accounts: alias, `pna_`, registered, `writes`, `sandbox`, days left on both tokens, label |
| `whoami` | `GET /user_account` | identity checked, both expiries |
| `profile_get` | `GET /user_account` | `account_type`, board, Pin, follower, following counts, `monthly_views`; `username`, `business_name`, `website_url` untrusted |
| `board_list` | `GET /boards?privacy=` | boards (`pnb_`, privacy, pin and follower counts; name and description untrusted), paged |
| `board_get` | `GET /boards/{id}` | one board |
| `board_pins` | `GET /boards/{id}/pins` | Pins on a board (`pnp_`), paged |
| `pin_list` | `GET /pins` | the account's Pins, in provider order, paged |
| `pin_get` | `GET /pins/{id}?pin_metrics=` | one Pin: `pnb_`, `created_at`, `creative_type`, `media_type`, `is_owner`; title, description, link, alt text untrusted; optional 90-day and lifetime metrics |
| `pin_analytics` | `GET /pins/{id}/analytics` | summary, daily and lifetime metrics for a date range |
| `account_analytics` | `GET /user_account/analytics` | the account's metrics for a date range |
| `media_status` | `GET /media/{id}` | a `pnv_`'s status |
| `publish_quota` | local after the account check | successful, unresolved and in-flight creates against `daily_pin_budget`, plus the last rate-limit remaining and reset |
| `pin_preview` | `GET /media/{id}` for a video | formatted description, line and paragraph counts, spacing warning, policy and budget verdict, `preview_digest`; makes nothing |

### 5.2 Writes (5, `account` and `request_id`)

| Tool | Capability | Pinterest call | Interaction flag |
|---|---|---|---|
| `board_create` | `board.create` | `POST /boards` | yes (public) |
| `video_upload` | `media.upload` | `POST /media`, then the upload | no |
| `pin_create` | `pin.create` | (`GET /media/{id}` for a video,) `POST /pins` | yes (public) |
| `pin_update` | `pin.update` | `PATCH /pins/{id}` | no |
| `pin_delete` | `pin.delete` | `DELETE /pins/{id}` | yes (irreversible) |

Arguments: `pin_create` takes `board` (`pnb_`), `kind` (`image` with `url`; `carousel` with `images` 2 to 5 of `{url, title?, description?, link?}`; `video` with `media` (`pnv_`) and `cover_url`), `title`, `description`, `link`, `alt_text`, `ai_disclosures`, and an optional `preview_digest`. `pin_update` takes `pin` and any of `title`, `description`, `link`, `alt_text`, `board`. `board_create` takes `name` (1 to 180), `description`, `privacy` (`PUBLIC` or `PROTECTED`; never `SECRET`). `video_upload` takes `upload` (`upl_`, mime `video/mp4`, `video/quicktime` or `video/x-m4v`).

### 5.3 Capabilities and semantics

New capabilities, all offered by `pinterest` only: capability `board.list`, capability `board.get`, capability `board.create`, capability `pin.list`, capability `pin.get`, capability `pin.create`, capability `pin.update`, capability `pin.delete`, capability `media.status_read`. Reused: capability `profile.read` and capability `insights.read` and capability `publishing.quota_read` (shared with `instagram`), capability `media.upload` (shared with `telegram_user` and `whatsapp_cloud`).

`board.create`, `pin.create` and `media.upload` use `CREATE` with `none` and `resolve_only`. `pin.update` uses `SET_STATE` and `pin.delete` uses `DESTRUCTIVE_NONIDEMPOTENT`. Comms never retries a CREATE automatically. If the outcome remains `OUTCOME_UNKNOWN`, inspect the relevant board or Pin list, or `media_status` when an upload ref is available. Never repeat an uncertain creation with a fresh request id.

## 6. Publishing behaviour

- **Budget before Pinterest.** Count successful and unknown creates finished during the past 24 hours, plus in-flight reservations for that account. Use the publication ledger count as a floor. Refusals and request replays add no slots. The same rule applies to preview and quota. For a new `pin_create`, usage at or over `daily_pin_budget` returns `FAILED PIN_BUDGET` with nothing recorded at Pinterest. Pinterest's own answer is final (A25).
- **Descriptions.** Pin, carousel item and board descriptions use the shared text layout function before validation and dispatch. A preview returns the normalized Pin description under `untrusted_text`, plus `description_lines`, `description_paragraphs` and `description_warning` (`NO_BLANK_LINES` for multiple lines in a single paragraph).
- **Preview digest.** `pin_preview` returns `sha256("comms-pinterest-preview/v1\0" || JCS({tool, account, args}))`; a `pin_create` that echoes a `preview_digest` is refused (`INVALID_ARGUMENT`) when its arguments differ from the preview's.
- **Video.** `pin_create` with `kind: video` reads the `pnv_`'s status once: `succeeded` proceeds; `registered` or `processing` is `FAILED MEDIA_NOT_READY` (call again later with a new `request_id`); `failed` is `FAILED MEDIA_FAILED`. An absent or mismatched media id or unknown status prevents creation. A successful upload records the status seen.
- **Ledger.** The adapter stores the `pnp_` object and publication row inside `invoke` when Pinterest confirms creation. The executor’s `on_created` hook looks up the stored ref. Unresolved requests still count toward the budget if a crash interrupts recording (R-PN2 and R-PN3).
- **Trial visibility.** Under Trial access a created Pin is visible only to the creator ✅; comms reports `SUCCEEDED` either way (D-P11).

## 7. Analytics

`pin_analytics` takes `metric_types` from the union of `StandardPinMetricTypes` and `VideoPinMetricTypes` (`IMPRESSION`, `OUTBOUND_CLICK`, `PIN_CLICK`, `SAVE`, `SAVE_RATE`, `TOTAL_COMMENTS`, `TOTAL_REACTIONS`, `USER_FOLLOW`, `PROFILE_VISIT`, `VIDEO_MRC_VIEW`, `VIDEO_10S_VIEW`, `QUARTILE_95_PERCENT_VIEW`, `VIDEO_V50_WATCH_TIME`, `VIDEO_START`, `VIDEO_AVG_WATCH_TIME`), `app_types` in `ALL|MOBILE|TABLET|WEB`, `split_field` `NO_SPLIT` only. `account_analytics` takes `metric_types` from `ENGAGEMENT`, `ENGAGEMENT_RATE`, `IMPRESSION`, `OUTBOUND_CLICK`, `OUTBOUND_CLICK_RATE`, `PIN_CLICK`, `PIN_CLICK_RATE`, `SAVE`, `SAVE_RATE`, plus `from_claimed_content`, `pin_format`, `content_type`, `source`, `app_types`. Both take `start_date` and `end_date` (`YYYY-MM-DD`, checked for order, the 90-day look-back and the 90-day span before any call). The adapter reads the provider’s `ALL` block and exposes `summary`, `daily` and `lifetime` directly. Daily rows include the date, data status and numeric metrics.

## 8. Error classification (`classify.py`)

A successful create requires a 2xx response with a valid numeric `id` or `media_id`. If the required id is absent or malformed, the outcome is `OUTCOME_UNKNOWN`. A delete does not require a returned id. A connection failure before transmission returns `FAILED PROVIDER_UNAVAILABLE`. Ambiguous transport failures, 5xx responses and unreadable responses leave the outcome unknown.

| HTTP status | Read refusal | Write code with `FAILED` |
|---|---|---|
| 400 | `INVALID_ARGUMENT` | `INVALID_ARGUMENT` |
| 401 | `NOT_AUTHORIZED` | `CREDENTIAL` |
| 403 | `NOT_AUTHORIZED` | `NOT_AUTHORIZED` |
| 404 | `NOT_FOUND` | `NOT_FOUND` |
| 409 | `PROVIDER_UNAVAILABLE` | `INVALID_ARGUMENT` |
| 429 | `RATE_LIMITED` | `RATE_LIMITED` |

A successful upload returns a media ref. A definite refusal returns `FAILED UPLOAD_FAILED`. For an ambiguous upload, read the registered media status once. Only the matching media id with `processing` or `succeeded` confirms receipt. A matching `failed` returns `FAILED MEDIA_FAILED`. Otherwise retain `OUTCOME_UNKNOWN` and never send the bytes again.

## 9. Hosts

All five Pinterest writes in section 5.2 appear in `.claude/settings.json` under `permissions.ask` as `mcp__comms__comms_pinterest_<name>` (R-A20). Three also carry `_meta` with `anthropic/requiresUserInteraction` set to true — `board_create`, `pin_create` and `pin_delete`. `video_upload` and `pin_update` use the ask list alone. Instagram has six separate interaction flags. GP-7 checks host behavior.

## 10. Security (A44 mapping)

- **Identities** (`user_id`, board, Pin and media ids) never leave except through `comms_admin_identity_inspect`.
- **Bodies** (titles, descriptions, board names, usernames, links Pinterest returns) only under `untrusted` or `untrusted_text`, control characters stripped, bounded.
- **Secrets:** the app secret, both tokens and the upload parameters never appear in a tool result, an audit row, a log line, a `repr` or an error.
- **Hostile text produces no write:** a Pin's title or description is never an argument source; the model names refs.
- **Egress:** two pinned API origins (production, sandbox) and the upload suffix; the model's URLs go to Pinterest and nowhere else.

## 11. Testing and gates

`tests/security/test_pinterest_exit.py` checks the final 18 names in catalog order, the five writes with request ids and ask rules, three interaction flags, four ref prefixes, egress classifications, capabilities and migration v12. The catalog digest begins `38c9fa848a0a5433` (R-PN4). `_NAMES` covers all 18 tools and `_BODY` covers six.

Unit and runtime tests use the recording API and upload fakes in `tests/transports/pinterest/`. `scripts/smoke_sweep.py` covers unconfigured refusals. `scripts/smoke_daemon.py` runs `drive_pinterest` against the scripted self-test daemon through the installed binary. Live checks remain owner-run under `docs/runbooks/live-acceptance-pinterest.md`.

| Gate | Live check |
|---|---|
| GP-1 | Complete the redirect flow and verify `GET /user_account` with the bearer header |
| GP-2 | Record which token types rotate, without recording token values |
| GP-3 | Create, read, edit and delete an image Pin on a test board |
| GP-4 | Confirm the upload host and status and create a video Pin with a cover |
| GP-5 | Read real Pin and account analytics |
| GP-6 | Check Trial visibility and rate-limit headers |
| GP-7 | Verify prompts in Claude Code and Desktop |

## 12. Code changes this proposal requires

1. `core/providers/capability.py`: the nine new members. `semantics.py`: `PINTEREST`, `_PINTEREST_CAPS`, `READS`, `_CREATES`, `_DESTROYS`, shared capabilities. `protocols.py`: `ADAPTER_CONTRACTS["pinterest"]`.
2. `core/refs.py`: the four prefixes. `core/identities.py`: the Pinterest tables. `core/domains.py`: `PINTEREST_PREVIEW`. `core/errors.py`: `MEDIA_NOT_READY`, `MEDIA_FAILED`, `UPLOAD_FAILED`, `PIN_BUDGET` are result codes, not `CommsError` codes; no new `CommsError` code.
3. `core/storage/migrations.py`: v12. `core/keys/purposes.py`: `pinterest-app-secret`; the two alias-parameterised prefixes; `purpose_of`. `core/audit/specs.py`: actor `pinterest`; `admin.pinterest_account`.
4. `mcp/schemas.py` `ACTORS`; `mcp/catalog.py` `_TRANSPORT`; `mcp/tools/pinterest.py`; `mcp/tools/__init__.py`; `mcp/egress.py`; `mcp/tools/account.py` (identity inspect kinds).
5. `runtime/{adapters,settings,assemble,comms_runtime,facades,selftest,doctor,proofs}.py`; `runtime/pinterest.py`; `runtime/operator/{pinterest,__init__}.py`; `cli_commands/operator.py`.
6. `transports/pinterest/*`; `core/providers/pinterest_analytics.py`.
7. Tests, pins (`tests/mcp/catalog_pin.json` regenerated once per task), `.claude/settings.json`, the actor matrix, the smoke map, the runbooks, `README.md`, `CLAUDE.md`, `AGENT.md`, `CHANGELOG.md`.

## 13. Open questions (none block the build)

1. Whether a refresh answers a new refresh token (GP-2). comms rotates whatever comes back.
2. The real upload host suffix (GP-4). `amazonaws.com` is pinned as the suffix; the live host is recorded.
3. Whether Standard access review needs the OAuth demo from comms' CLI (Pinterest accepts terminal recordings ✅). Owner's step.
4. The operator supplies a registered HTTPS redirect destination under their control. Keep its query string out of logs. Hosting this destination is outside this proposal.

## References

- Pinterest API v5 reference and the OpenAPI description, `pinterest/api-description` v5 (`5.28.0`), read 2 November 2026.
- Authentication and scopes; access tiers; rate limits; pagination; sandbox; create boards and Pins: `developers.pinterest.com/docs/…`, read 2 November 2026.
- `docs/instagram-spec-v0.6.md` (A49), the blueprint.

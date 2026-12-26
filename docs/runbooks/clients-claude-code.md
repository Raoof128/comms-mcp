# Client acceptance: Claude Code

Owner-run, against disposable groups only (P §84); its results are evidence, never a gate.

**Prerequisites.** The daemon serves the comms surface (install with
`docs/runbooks/install.md`, including `comms cutover run`). Add the disposable groups and people
this run needs with the `comms_directory_*` tools (or a backup restore) before starting.

## Connect

```bash
comms client add --name claude-code --helper-path ~/.config/comms/claude-code.seed
```

Then add the server to the project's `.mcp.json` (or the user-scope equivalent):

```json
{"mcpServers": {"comms": {"command": "comms",
  "args": ["mcp", "--stdio", "--client-seed", "/Users/<you>/.config/comms/claude-code.seed"]}}}
```

The proxy's defaults match a service-account install: the daemon at `http://127.0.0.1:8766`
and its admin socket under `/private/var/run/telegram-mcp`. If `comms.json` sets `local_port`,
or the daemon runs with its own `--runtime-dir`, add `"--daemon", "http://127.0.0.1:<local_port>"`
and `"--runtime-dir", "<runtime dir>"` to the args.

Then set the host permissions by R-A20 (owner, 2026-09-25): host confirmation is defence in
depth, never part of Comms authorization. Do **not** allow the whole server (`mcp__comms`).
Read-only tools may be allowed by name; every consequential write (one that reaches a provider
or cannot be undone) goes under `permissions.ask`. This repository's `.claude/settings.json` is
the worked example, and `tests/security/test_host_permissions.py` keeps its ask list equal to
the catalog's consequential tools.

**Instagram (proposed A49).** The ask list covers all ten writes. Six also carry
`requires_user_interaction` — `comms_instagram_publish`, `comms_instagram_comment_create`,
`comms_instagram_comment_reply`, `comms_instagram_comment_delete`, `comms_instagram_private_reply`
and `comms_instagram_message_send`. Allowing Instagram reads can auto-approve access to other
people's comments and DMs. Choose the allowed reads per project.

**Pinterest (proposed A50).** The ask list covers all five writes. Three also carry
`requires_user_interaction` — `comms_pinterest_board_create`, `comms_pinterest_pin_create`
and `comms_pinterest_pin_delete`. Boards default to `PUBLIC` and can be created as `PROTECTED`.
Check the destination board and app access tier before publishing. Verify Trial visibility
with GP-6 in the [Pinterest runbook](live-acceptance-pinterest.md). Pin deletion is irreversible.

For both services, set the default read account in `comms.json` with `instagram.default` or
`pinterest.default`. Both publish previews and every write require an explicit `account`. Check for a prompt on each flagged call
in the installed client using [GI-6](live-acceptance-instagram.md) and
[GP-7](live-acceptance-pinterest.md). Keep the ask rules in place.

Restart Claude Code; `/mcp` shows `comms` connected with its tools. The seed file stays 0600 and
never enters a repository.

To check the proxy by hand:

```bash
comms mcp --stdio --client-seed ~/.config/comms/claude-code.seed
```

## Record

Fill every field; a field left `PENDING OWNER` means the run did not happen. Paste this table,
filled, into `docs/verification/comms-v0.3-acceptance/<date>-claude-code.md` (D39).

| Field | Value |
|---|---|
| Client and version | PENDING OWNER |
| Negotiated MCP protocol version | PENDING OWNER |
| Catalog digest the client saw | PENDING OWNER |
| Catalog digest of the artifact | PENDING OWNER |
| Auth | local stdio proxy with a `cml1` lease (`comms mcp --stdio`) |
| Visible tools out of 175 and any missing names | PENDING OWNER |
| A read: `comms_group_list`, then `comms_context_recent` on a disposable group | PENDING OWNER |
| A write: `comms_message_send` from the bot into the disposable group | PENDING OWNER |
| A destructive call: `comms_message_delete` of that message (the client must mark it destructive and confirm) | PENDING OWNER |
| An ambiguity refusal: "Remove Ali from MQ" with two Alis and two MQ groups in the directory; the client asks, and no write is made | PENDING OWNER |
| A request-id replay: the same `comms_message_send` with the same `request_id` returns `replayed: true` and the same `op_ref`, and the group holds one message | PENDING OWNER |
| The P §80 prompts (`tests/evaluation/intent_prompts.json`): tools chosen per prompt | PENDING OWNER |
| `comms audit verify --all` afterwards | PENDING OWNER |

## Afterwards

Disable the client (`comms client disable <client-ref>`) if it was added only for this run,
and keep the evidence file.

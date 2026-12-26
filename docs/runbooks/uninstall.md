# Uninstall comms

1. Take a backup first (see `restore-from-backup.md`): it is the only copy of the directory.

   ```bash
   comms backup export --out ~/comms-backups/final
   ```

2. Revoke the Telegram session at Telegram, and every provider credential.

   ```bash
   comms transport telegram revoke-session
   comms credential revoke telegram-bot-token
   comms credential revoke meta-access-token
   ```

3. Disable every MCP client, then stop the daemon. For a login installation, follow
   [the LaunchAgent steps](#stop-the-optional-launchagent) below.

   ```bash
   # <client-ref> is the cli_ ref `comms client add` printed
   comms client disable <client-ref>
   ```

4. For a service-account installation, review the installers' dry-run plans before using
   their `uninstall` action to remove the service accounts and paths.

Out of repo, owner-approved only: the retired Secure Enclave approval key and the old consent bundle are removed by the runbook in `docs/comms-spec-v0.2.md`, never automatically.

## Stop the optional LaunchAgent

To return to on-demand operation or free the ports for tests, run only this command.
It unloads the agent and removes its login entry. The state, credentials and log remain
on disk.

```bash
scripts/install_launch_agent.sh --uninstall
```

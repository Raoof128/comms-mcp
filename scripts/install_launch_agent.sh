#!/usr/bin/env bash
# Keep `comms daemon` running under the owner's own user: a LaunchAgent that starts it at login
# and restarts it after a crash. Idempotent.
#
#   scripts/install_launch_agent.sh --dry-run     print the plan and the plist; change nothing
#   scripts/install_launch_agent.sh               install it and start the daemon
#   scripts/install_launch_agent.sh --uninstall   stop the daemon and remove it
#
# The checkout is under ~/Desktop, so macOS may ask once whether Python may read that folder.
# Stop it (--uninstall) before the full test gate: the daemon holds ports the gate uses.
set -euo pipefail

LABEL="mcp.comms.daemon"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
BASE="$HOME/Library/Application Support/comms"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$BASE/daemon.log"
DOMAIN="gui/$(id -u)"
MODE="${1:-install}"

plist() {
  cat <<XML
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$REPO/.venv/bin/comms</string>
    <string>daemon</string>
    <string>--state-dir</string><string>$BASE/state</string>
    <string>--runtime-dir</string><string>$BASE/run</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>ThrottleInterval</key><integer>60</integer>
  <key>ExitTimeOut</key><integer>30</integer>
  <key>Umask</key><integer>63</integer>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
XML
}

loaded() { launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; }

case "$MODE" in
  --dry-run)
    echo "would write $PLIST (0600), keep $LOG at 0600, then: launchctl bootstrap $DOMAIN $PLIST"
    plist
    ;;
  --uninstall)
    if loaded; then launchctl bootout "$DOMAIN/$LABEL"; fi
    rm -f "$PLIST"
    echo "removed $LABEL"
    ;;
  install)
    [ -x "$REPO/.venv/bin/comms" ] || { echo "run 'uv sync --locked' first" >&2; exit 1; }
    [ -d "$BASE/state" ] || { echo "no comms state at $BASE/state" >&2; exit 1; }
    if loaded; then launchctl bootout "$DOMAIN/$LABEL"; fi
    for _ in $(seq 1 30); do loaded || pgrep -f "comms daemon" >/dev/null || break; sleep 1; done
    if pgrep -f "comms daemon" >/dev/null; then
      echo "a comms daemon is already running by hand: stop it first" >&2; exit 1
    fi
    mkdir -p "$HOME/Library/LaunchAgents"
    umask 077
    touch "$LOG"; chmod 600 "$LOG"
    plist > "$PLIST"; chmod 600 "$PLIST"
    plutil -lint -s "$PLIST"
    launchctl bootstrap "$DOMAIN" "$PLIST"
    echo "installed $LABEL; check it with: uv run comms doctor"
    ;;
  *) echo "usage: $0 [--dry-run|--uninstall]" >&2; exit 2 ;;
esac

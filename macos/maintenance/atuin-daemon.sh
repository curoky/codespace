#!/usr/bin/env bash
set -euo pipefail

macos_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
source_plist="$macos_dir/home/Library/LaunchAgents/sh.atuin.daemon.plist"
target_plist="$HOME/Library/LaunchAgents/sh.atuin.daemon.plist"
domain="gui/$(id -u)"

# launchd needs a standard discovery entry at login; the plist and config stay in the checkout.
install -d "$HOME/Library/LaunchAgents"
chmod 0600 "$source_plist"
rm -rf "$target_plist"
ln -s "$source_plist" "$target_plist"
launchctl bootout "$domain/sh.atuin.daemon" >/dev/null 2>&1 || true

for _ in {1..20}; do
  if ! launchctl print "$domain/sh.atuin.daemon" >/dev/null 2>&1; then
    break
  fi
  sleep 0.25
done

launchctl bootstrap "$domain" "$target_plist"
launchctl kickstart -k "$domain/sh.atuin.daemon"

# Atuin finds the running socket through its PID file, even if TMPDIR differs.
for _ in {1..40}; do
  if launchctl print "$domain/sh.atuin.daemon" >/dev/null 2>&1 &&
    atuin daemon status 2>/dev/null | grep -Ex '[[:space:]]+Healthy:[[:space:]]+true' >/dev/null; then
    exit 0
  fi
  sleep 0.25
done

launchctl print "$domain/sh.atuin.daemon" >&2 || true
atuin daemon status >&2 || true
tail -n 100 /tmp/atuin.daemon.log >&2 || true
exit 1

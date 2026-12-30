#!/usr/bin/env bash
# Recreate Control from the installed image on the Mac's rootful Podman Machine.
set -euo pipefail

: "${CODESPACE_WORKSPACE_KEY:?export CODESPACE_WORKSPACE_KEY to unlock Control}"
image=$(podman --connection podman-machine-default-root image inspect --format '{{.Id}}' ghcr.io/curoky/codespace:control)
install -d -m 0700 "$HOME/.ssh/codespace/"{workspaces,known_hosts.d} "$HOME/.local/state/krb5"
owner=$(podman machine ssh podman-machine-default "stat -Lc '%u:%g' -- $(printf '%q' "$HOME/.ssh")")
if [[ ! "$owner" =~ ^[1-9][0-9]*:[0-9]+$ ]]; then
  printf 'error: expected a non-root SSH directory owner in Podman Machine\n' >&2
  exit 1
fi
run_args=(
  --read-only --tmpfs "/tmp:rw,nosuid,nodev,mode=1777"
  --user "$owner" --passwd-entry "x:x:${owner%:*}:${owner#*:}:Control:/home/x:/bin/sh"
  --env CODESPACE_WORKSPACE_KEY
  # Add a read-only bind for any IdentityFile used to log into a remote Host.
  --mount "type=bind,src=$HOME/.ssh/config,dst=/home/x/.ssh/config,ro"
  --mount "type=bind,src=$HOME/.ssh/known_hosts,dst=/home/x/.ssh/known_hosts,ro"
  --mount "type=bind,src=$HOME/workspace/devbox2/macos/home/.ssh/big.ssh_config,dst=/home/x/workspace/devbox2/macos/home/.ssh/big.ssh_config,ro"
  --mount "type=bind,src=$HOME/Library/Preferences/edu.mit.Kerberos,dst=/etc/krb5.conf,ro"
  --mount "type=bind,src=$HOME/.local/state/krb5,dst=/var/lib/codespace/krb5-source,ro"
)

shopt -s failglob
for file in "$HOME"/.ssh/config.d/*.conf; do
  run_args+=(--mount "type=bind,src=$file,dst=/home/x/.ssh/config.d/${file##*/},ro")
done

podman --connection podman-machine-default-root run --rm --network=none "${run_args[@]}" "$image" validate

exec podman --connection podman-machine-default-root run \
  -d --replace --name codespace-control --network=host --restart=unless-stopped "${run_args[@]}" \
  --mount "type=bind,src=$HOME/.ssh/codespace/workspaces,dst=/home/x/.ssh/codespace/workspaces,rw" \
  --mount "type=bind,src=$HOME/.ssh/codespace/known_hosts.d,dst=/home/x/.ssh/codespace/known_hosts.d,rw" \
  "$image"

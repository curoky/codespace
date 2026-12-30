#!/usr/bin/env bash
# Recreate or validate Control from the installed image on the Mac's rootful Podman Machine.
set -euo pipefail

install -d -m 0700 "$HOME/.ssh/codespace/"{workspaces,known_hosts.d} "$HOME/.local/state/krb5"
owner=$(podman machine ssh podman-machine-default "stat -Lc '%u:%g' -- $(printf '%q' "$HOME/.ssh")")
if [[ ! "$owner" =~ ^[1-9][0-9]*:[0-9]+$ ]]; then
  printf 'error: expected a non-root SSH directory owner in Podman Machine\n' >&2
  exit 1
fi

include_mounts=()
shopt -s failglob
for file in "$HOME"/.ssh/config.d/*.conf; do
  include_mounts+=(--mount "type=bind,src=$file,dst=/home/x/.ssh/config.d/${file##*/},ro")
done

if [[ ${1-} == validate ]]; then
  run_mode=(--rm --network=none)
  set -- validate
else
  run_mode=(-d --replace --name codespace-control --network=host --restart=unless-stopped)
  set --
fi

# Add a read-only bind for any IdentityFile used to log into a remote Host.
exec podman --connection podman-machine-default-root run \
  "${run_mode[@]}" --pull=never \
  --read-only --tmpfs "/tmp:rw,nosuid,nodev,mode=1777" --tmpfs "/run:rw,nosuid,nodev,exec,mode=1777" \
  --tmpfs "/run/secrets:rw,nosuid,nodev,noexec,mode=0755" \
  --user "$owner" --passwd-entry "x:x:${owner%:*}:${owner#*:}:Control:/home/x:/bin/sh" \
  --secret "codespace_workspace_key,type=mount,target=/run/secrets/codespace_workspace_key,uid=${owner%:*},gid=${owner#*:},mode=0400" \
  --mount "type=bind,src=$HOME/.ssh/config,dst=/home/x/.ssh/config,ro" \
  --mount "type=bind,src=$HOME/.ssh/known_hosts,dst=/home/x/.ssh/known_hosts,ro" \
  --mount "type=bind,src=$HOME/workspace/devbox2/macos/home/.ssh/big.ssh_config,dst=/home/x/workspace/devbox2/macos/home/.ssh/big.ssh_config,ro" \
  --mount "type=bind,src=$HOME/Library/Preferences/edu.mit.Kerberos,dst=/etc/krb5.conf,ro" \
  --mount "type=bind,src=$HOME/.local/state/krb5,dst=/var/lib/codespace/krb5-source,ro" \
  "${include_mounts[@]}" \
  --mount "type=bind,src=$HOME/.ssh/codespace/workspaces,dst=/home/x/.ssh/codespace/workspaces,rw" \
  --mount "type=bind,src=$HOME/.ssh/codespace/known_hosts.d,dst=/home/x/.ssh/codespace/known_hosts.d,rw" \
  ghcr.io/curoky/codespace:control "$@"

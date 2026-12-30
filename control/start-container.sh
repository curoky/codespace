#!/usr/bin/env bash
# Recreate Control from the installed image on the Mac's rootful Podman Machine.
set -euo pipefail

: "${CODESPACE_WORKSPACE_KEY:?export CODESPACE_WORKSPACE_KEY to unlock Control}"
export CODESPACE_WORKSPACE_KEY
engine=(podman --connection podman-machine-default-root)
image=$("${engine[@]}" image inspect --format '{{.Id}}' ghcr.io/curoky/codespace:control)
name=codespace-control
ssh_dir="$HOME/.ssh/codespace"
cache_dir="$HOME/.local/state/krb5"
install -d -m 0700 "$ssh_dir/workspaces" "$ssh_dir/known_hosts.d" "$cache_dir"
ssh_path=$(printf '%q' "$HOME/.ssh")
owner=$(podman machine ssh podman-machine-default "stat -Lc '%u:%g' -- $ssh_path")
if [[ ! "$owner" =~ ^[1-9][0-9]*:[0-9]+$ ]]; then
  printf 'error: expected a non-root SSH directory owner in Podman Machine\n' >&2
  exit 1
fi
runtime=(
  --read-only --tmpfs "/tmp:rw,nosuid,nodev,mode=1777"
  --user "$owner" --passwd-entry "x:x:${owner%:*}:${owner#*:}:Control:/home/x:/bin/sh"
  --env CODESPACE_WORKSPACE_KEY
)

ssh_config=$(realpath "$HOME/.ssh/config")
known_hosts=$(realpath "$HOME/.ssh/known_hosts")
devbox_config_path=workspace/devbox2/macos/home/.ssh/big.ssh_config
devbox_config=$(realpath "$HOME/$devbox_config_path")
kerberos_profile=$(realpath "$HOME/Library/Preferences/edu.mit.Kerberos")
cache_dir=$(realpath "$cache_dir")

shopt -s failglob
ssh_fragments=("$HOME"/.ssh/config.d/*.conf)
for source in "$ssh_config" "$known_hosts" "$devbox_config" "$kerberos_profile" "${ssh_fragments[@]}"; do
  if [[ ! -e "$source" ]]; then
    printf 'error: missing bind mount source: %s\n' "$source" >&2
    exit 1
  fi
done

include_args=()
for file in "${ssh_fragments[@]}"; do
  source=$(realpath "$file")
  include_args+=(--mount "type=bind,src=$source,dst=/home/x/.ssh/config.d/${file##*/},ro")
done

ports=$("${engine[@]}" run --rm --network=none "${runtime[@]}" "$image" ports)
port_args=()
while IFS= read -r port; do
  port_args+=(-p "127.0.0.1:$port:$port/tcp")
done <<<"$ports"

"${engine[@]}" network create --ignore "$name"
# Add a read-only bind for any IdentityFile used to log into a remote Host.
exec "${engine[@]}" run -d --replace --name "$name" --network "$name" \
  --restart=unless-stopped "${runtime[@]}" \
  --mount "type=bind,src=$ssh_dir/workspaces,dst=/home/x/.ssh/codespace/workspaces,rw" \
  --mount "type=bind,src=$ssh_dir/known_hosts.d,dst=/home/x/.ssh/codespace/known_hosts.d,rw" \
  --mount "type=bind,src=$ssh_config,dst=/home/x/.ssh/config,ro" \
  --mount "type=bind,src=$known_hosts,dst=/home/x/.ssh/known_hosts,ro" \
  --mount "type=bind,src=$devbox_config,dst=/home/x/$devbox_config_path,ro" \
  --mount "type=bind,src=$kerberos_profile,dst=/etc/krb5.conf,ro" \
  --mount "type=bind,src=$cache_dir,dst=/var/lib/codespace/krb5-source,ro" \
  "${include_args[@]}" "${port_args[@]}" "$image"

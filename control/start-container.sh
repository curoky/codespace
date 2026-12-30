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
args=(
  --mount "type=bind,src=$ssh_dir/workspaces,dst=/home/x/.ssh/codespace/workspaces,rw"
  --mount "type=bind,src=$ssh_dir/known_hosts.d,dst=/home/x/.ssh/codespace/known_hosts.d,rw"
)

mount_ro() {
  local source
  source=$(realpath "$1")
  args+=(--mount "type=bind,src=$source,dst=$2,ro")
}

mount_ro "$HOME/.ssh/config" /home/x/.ssh/config
shopt -s nullglob
for file in "$HOME"/.ssh/config.d/*.conf; do
  mount_ro "$file" "/home/x/.ssh/config.d/${file##*/}"
done
for file in .ssh/known_hosts workspace/devbox2/macos/home/.ssh/big.ssh_config; do
  if [[ -f "$HOME/$file" ]]; then mount_ro "$HOME/$file" "/home/x/$file"; fi
done
# Add a mount_ro here for any IdentityFile used to log into a remote Host.
if [[ -f "$HOME/Library/Preferences/edu.mit.Kerberos" ]]; then
  mount_ro "$HOME/Library/Preferences/edu.mit.Kerberos" /etc/krb5.conf
fi
mount_ro "$cache_dir" /var/lib/codespace/krb5-source

ports=$("${engine[@]}" run --rm --network=none "${runtime[@]}" "$image" ports)
while IFS= read -r port; do
  args+=(-p "127.0.0.1:$port:$port/tcp")
done <<<"$ports"

"${engine[@]}" network create --ignore "$name"
exec "${engine[@]}" run -d --replace --name "$name" --network "$name" \
  --restart=unless-stopped "${runtime[@]}" "${args[@]}" "$image"

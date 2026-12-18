#!/usr/bin/env bash
set -euo pipefail

umask 077
directory=/etc/ssh/workspace
install -d -m 0700 "$directory"
key="$directory/ssh_host_ed25519_key"
# s6 reruns this on sshd restarts. Keep this container's SSH identity.
if [[ ! -e "$key" ]]; then
  temporary=$(mktemp -d "$directory/.key.XXXXXX")
  trap 'rm -rf -- "$temporary"' EXIT
  ssh-keygen -q -t ed25519 -N '' -f "$temporary/key"
  mv -- "$temporary/key" "$key"
fi

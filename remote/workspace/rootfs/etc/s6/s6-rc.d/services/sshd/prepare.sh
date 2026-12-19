#!/usr/bin/env bash
set -euo pipefail

umask 077
directory=/etc/ssh/workspace
install -d -o root -g x -m 0750 "$directory"
key="$directory/ssh_host_ed25519_key"
# s6 reruns this on sshd restarts. Keep this container's SSH identity.
if [[ ! -e "$key" ]]; then
  ssh-keygen -q -t ed25519 -N '' -f "$key"
fi

# The unprivileged rclone service lists this directory and serves only the public key.
chmod 0644 "$key.pub"

#!/usr/bin/env bash
set -euo pipefail

# sshd stays down if csecret cannot authenticate the host key.
key=/etc/ssh/ssh_host_ed25519_key
exec /opt/csecret/csecret.sh decrypt-file "$key.gpg" "$key"

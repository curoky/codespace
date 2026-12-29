#!/usr/bin/env bash
# Install the Workspace login identity locally using the macOS csecret key source.
set -euo pipefail
umask 077

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
identity=workspace_login_key_ed25519
directory="$HOME/.ssh/codespace-client"
install -d -m 0700 "$HOME/.ssh" "$directory"
temporary="$(mktemp -d "$directory/.workspace-ssh.XXXXXXXX")"
trap 'rm -rf -- "$temporary"' EXIT

"$repo_root/tools/csecret/csecret.sh" decrypt-file \
  "$repo_root/remote/workspace/rootfs/home/x/.ssh/$identity.gpg" "$temporary/$identity"
public_key="$(ssh-keygen -y -P '' -f "$temporary/$identity")"
if [[ "$public_key" != 'ssh-ed25519 '* ]]; then
  printf 'error: Workspace SSH identity is not Ed25519\n' >&2
  exit 1
fi
if [[ -d "$directory/$identity" ]]; then
  printf 'error: Workspace SSH identity path is a directory\n' >&2
  exit 1
fi
mv -f -- "$temporary/$identity" "$directory/$identity"

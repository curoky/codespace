#!/usr/bin/env bash
# Replace Control in its Lima instance. Lima forwards the guest's listeners.
set -euo pipefail

image=${1:-ghcr.io/curoky/codespace:control}
repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
nerdctl=(limactl shell --workdir / codespace-control sudo -n nerdctl)

"${nerdctl[@]}" image inspect "$image" >/dev/null
if "${nerdctl[@]}" container inspect codespace-control >/dev/null 2>&1; then
  "${nerdctl[@]}" rm -f codespace-control
fi
"${nerdctl[@]}" run -d --name codespace-control --pull=never --network host --read-only \
  --tmpfs /run:rw,nosuid,nodev,exec,mode=1777 \
  --tmpfs /tmp:rw,nosuid,nodev,mode=1777 \
  --volume /private/etc/krb5.conf:/etc/krb5.conf:ro \
  --volume "$repo_dir/macos/home/.ssh/config:/home/x/.ssh/config:ro" \
  --volume "$HOME/workspace/devbox2/macos/home/.ssh/big.ssh_config:/home/x/.ssh/config.d/devbox2.conf:ro" \
  --volume /mnt/macos-tmp:/mnt/macos-tmp:ro \
  --volume /mnt/workspaces:/home/x/.ssh/codespace/workspaces \
  --volume "$repo_dir/control/deployment.yaml:/etc/control/deployment.yaml:ro" \
  --volume "$repo_dir/tools/csecret/secrets.json:/etc/control/secrets.json:ro" \
  "$image"

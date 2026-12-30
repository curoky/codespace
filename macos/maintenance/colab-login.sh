#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
csecret="$repo_root/tools/csecret/csecret.sh"
seed_script="$repo_root/remote/workspace/rootfs/etc/s6/s6-rc.d/auth/colab-login/seed.py"
colab_python="$HOME/.local/opt/uv/tools/google-colab-cli/bin/python"
keyring_config="$HOME/.config/python_keyring/keyringrc.cfg"

test -x "$colab_python"
test -f "$keyring_config"

"$csecret" get colab_refresh_token | "$colab_python" "$seed_script"

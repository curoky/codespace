#!/usr/bin/env bash
set -euo pipefail
umask 077

repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
workspace_rootfs="$repository_root/remote/workspace/rootfs"
csecret="$repository_root/tools/csecret/csecret.sh"
llmbox_init="$workspace_rootfs/etc/s6/s6-rc.d/auth/codex-llmbox-init/llmbox-init.sh.gpg"
template="$workspace_rootfs/home/x/.codex/llmbox.config.toml.template"
helper_root="$HOME/.local/opt/codex-llmbox"

work_dir="$(mktemp -d)"
trap 'rm -rf -- "$work_dir"' EXIT

"$csecret" decrypt-file "$llmbox_init" "$work_dir/llmbox-init.sh"

(
  cd "$repository_root/tools"
  go build -mod=readonly -trimpath -o "$work_dir/codex-llmbox" ./codex-llmbox
)
"$work_dir/codex-llmbox" --help >/dev/null

install -d "$helper_root/bin" "$HOME/.local/bin"
install -m 0755 "$work_dir/codex-llmbox" "$helper_root/bin/codex-llmbox"
ln -sfn "$helper_root/bin/codex-llmbox" "$HOME/.local/bin/codex-llmbox"
bash "$work_dir/llmbox-init.sh" "$template"
printf 'installed Codex LLMBox helper and profile: codex -p llmbox\n'

#!/usr/bin/env bash
set -euo pipefail
umask 077

repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
workspace="$repository_root/platform/container/workspace"
csecret="$workspace/tools/csecret/csecret.sh"
helper_root="$HOME/.local/opt/codex-llmbox"
codex_home="$HOME/.codex"

command -v go >/dev/null
command -v jq >/dev/null
command -v yq >/dev/null
command -v codex >/dev/null
work_dir="$(mktemp -d)"
trap 'rm -rf -- "$work_dir"' EXIT

content="$(cat "$workspace/rootfs/home/x/.codex/llmbox.config.toml.template")"
for key in OAUTH_DOMAIN MODEL_DOMAIN OAUTH_CLIENT_ID LLMBOX_SOURCE; do
  value="$("$csecret" get "$key")"
  content=${content//@${key}@/$value}
done
printf '%s\n' "$content" |
  LLMBOX_COMMAND="$HOME/.local/bin/codex-llmbox" yq -p toml -o toml \
    '.model_providers.llmbox.auth.command = strenv(LLMBOX_COMMAND)' \
    >"$work_dir/llmbox.config.toml"

"$csecret" get llmbox_access_token >"$work_dir/access_token"
"$csecret" get llmbox_expires_at >"$work_dir/expires_at"
# Keep credentials out of process arguments; expiry policy belongs to the helper.
jq -en --rawfile access_token "$work_dir/access_token" --rawfile expires_at "$work_dir/expires_at" '
  {access_token: $access_token, expires_at: $expires_at} |
  (.expires_at | sub("\\.[0-9]+Z$"; "Z")) as $timestamp |
  if .access_token != "" and (try (($timestamp | fromdateiso8601 | todateiso8601) == $timestamp) catch false)
  then . else error("invalid LLMBox credential fields") end
' >"$work_dir/llmbox.auth.json"

(
  cd "$workspace"
  go build -mod=readonly -trimpath -o "$work_dir/codex-llmbox" ./tools/codex-llmbox
)
"$work_dir/codex-llmbox" --help >/dev/null

install -d -m 0700 "$codex_home"
install -d "$helper_root/bin" "$HOME/.local/bin"
install -m 0755 "$work_dir/codex-llmbox" "$helper_root/bin/codex-llmbox"
ln -sfn "$helper_root/bin/codex-llmbox" "$HOME/.local/bin/codex-llmbox"
mv -f -- "$work_dir/llmbox.config.toml" "$codex_home/llmbox.config.toml"
mv -f -- "$work_dir/llmbox.auth.json" "$codex_home/llmbox.auth.json"
printf 'installed Codex LLMBox helper and profile: codex -p llmbox\n'

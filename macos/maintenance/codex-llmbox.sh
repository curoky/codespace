#!/usr/bin/env bash
set -euo pipefail
umask 077

repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
workspace="$repository_root/remote/workspace"
csecret="$HOME/.local/bin/csecret"
helper_root="$HOME/.local/opt/codex-llmbox"
codex_home="$HOME/.codex"

work_dir="$(mktemp -d)"
trap 'rm -rf -- "$work_dir"' EXIT

content="$(cat "$workspace/rootfs/home/x/.codex/llmbox.config.toml.template")"
for key in llmbox_oauth_domain llmbox_model_domain llmbox_oauth_client_id llmbox_source; do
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
  cd "$repository_root/tools"
  go build -mod=readonly -trimpath -o "$work_dir/codex-llmbox" ./codex-llmbox
)
"$work_dir/codex-llmbox" --help >/dev/null

install -d -m 0700 "$codex_home"
install -d "$helper_root/bin" "$HOME/.local/bin"
install -m 0755 "$work_dir/codex-llmbox" "$helper_root/bin/codex-llmbox"
ln -sfn "$helper_root/bin/codex-llmbox" "$HOME/.local/bin/codex-llmbox"
mv -f -- "$work_dir/llmbox.config.toml" "$codex_home/llmbox.config.toml"
mv -f -- "$work_dir/llmbox.auth.json" "$codex_home/llmbox.auth.json"
printf 'installed Codex LLMBox helper and profile: codex -p llmbox\n'

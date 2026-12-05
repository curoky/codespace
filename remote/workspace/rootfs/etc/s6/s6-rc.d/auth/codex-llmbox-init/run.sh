#!/usr/bin/env bash
set -euo pipefail
umask 077

chmod 0700 /home/x/.codex
touch /home/x/.codex/llmbox.config.toml /home/x/.codex/llmbox.auth.json
chmod 0600 /home/x/.codex/llmbox.config.toml /home/x/.codex/llmbox.auth.json

content=$(cat /home/x/.codex/llmbox.config.toml.template)
for key in llmbox_model_domain llmbox_source; do
  value=$(/home/x/.local/opt/csecret/csecret.sh get "$key")
  content=${content//@${key}@/"$value"}
done
printf '%s\n' "$content" >/home/x/.codex/llmbox.config.toml

access_token=$(/home/x/.local/opt/csecret/csecret.sh get llmbox_access_token)
expires_at=$(/home/x/.local/opt/csecret/csecret.sh get llmbox_expires_at)
# Keep credentials out of process arguments; expiry policy belongs to the token helper.
LLMBOX_ACCESS_TOKEN="$access_token" LLMBOX_EXPIRES_AT="$expires_at" jq -en '
  {access_token: env.LLMBOX_ACCESS_TOKEN, expires_at: env.LLMBOX_EXPIRES_AT} |
  if .access_token != "" then . else error("invalid LLMBox access token") end
' >/home/x/.codex/llmbox.auth.json

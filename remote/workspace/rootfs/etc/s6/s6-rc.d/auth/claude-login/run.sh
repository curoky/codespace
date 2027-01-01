#!/usr/bin/env bash

set -euo pipefail
umask 077

# Claude Code reads this user setting in both interactive and headless sessions.
settings="$HOME/.claude/settings.json"
updated="$(mktemp "$settings.XXXXXX")"
trap 'rm -f -- "$updated"' EXIT

/opt/csecret/csecret.sh get claude_code_oauth_token |
  jq -e --rawfile token /dev/stdin '.env.CLAUDE_CODE_OAUTH_TOKEN = $token' "$settings" >"$updated"
mv -T -- "$updated" "$settings"

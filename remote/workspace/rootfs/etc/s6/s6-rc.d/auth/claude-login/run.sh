#!/usr/bin/env bash

set -euo pipefail
umask 077

# Claude Code reads this user setting in both interactive and headless sessions.
settings="$HOME/.claude/settings.json"
if [[ ! -f "$settings" || -L "$settings" ]]; then
  printf 'claude-login: expected a regular file at %s\n' "$settings" >&2
  exit 1
fi

updated="$(mktemp "$settings.XXXXXX")"
trap 'rm -f -- "$updated"' EXIT

/opt/csecret/csecret.sh get claude_code_oauth_token |
  jq -es --rawfile token /dev/stdin '
    if ($token | test("\\A[!-~]+\\z") | not) then
      error("expected a non-blank, single-line Claude Code OAuth token")
    elif length != 1 or (.[0] | type) != "object" then
      error("expected one Claude Code settings object")
    else
      .[0] | .env.CLAUDE_CODE_OAUTH_TOKEN = $token
    end
  ' "$settings" >"$updated"
mv -T -- "$updated" "$settings"

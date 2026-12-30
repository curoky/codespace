#!/usr/bin/env bash
set -euo pipefail
umask 077

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
csecret="$repo_root/tools/csecret/csecret.sh"
gh="$HOME/.local/bin/gh"

test -x "$gh"

# Validate the raw secret before Bash can strip trailing newlines or NUL bytes.
if ! token="$("$csecret" get github_token_public_read |
  jq -eRsj 'select(test("\\A[!-~]+\\z"))')"; then
  printf 'gh-login: unable to load a non-blank, single-line GitHub token\n' >&2
  exit 1
fi

export GH_PROMPT_DISABLED=1
exec "$gh" auth login \
  --hostname github.com \
  --git-protocol ssh \
  --skip-ssh-key \
  --insecure-storage \
  --with-token <<<"$token"

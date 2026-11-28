#!/usr/bin/env bash
set -euo pipefail

repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
command -v atuin >/dev/null
credentials="$("$repository_root/platform/container/workspace/tools/csecret/csecret.sh" get atuin_credentials)"

username="${credentials%%/*}"
remainder="${credentials#*/}"
password="${remainder%%/*}"
key="${remainder#*/}"
if [[ "$credentials" != */*/* || -z "$username" || -z "$password" || -z "$key" ]]; then
  printf 'error: atuin_credentials must contain username/password/encryption-key\n' >&2
  exit 1
fi

ATUIN_PASSWORD="$password" ATUIN_ENCRYPTION_KEY="$key" atuin login --username "$username"

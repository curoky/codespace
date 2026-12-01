#!/usr/bin/env bash
set -euo pipefail

repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
csecret="$repository_root/platform/container/workspace/tools/csecret/csecret.sh"
username="$("$csecret" get atuin_username)"
password="$("$csecret" get atuin_password)"
key="$("$csecret" get atuin_encryption_key)"

ATUIN_PASSWORD="$password" ATUIN_ENCRYPTION_KEY="$key" atuin login --username "$username"

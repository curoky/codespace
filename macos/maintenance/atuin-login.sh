#!/usr/bin/env bash
set -euo pipefail

csecret="$HOME/workspace/codespace/tools/csecret/csecret.sh"
username="$("$csecret" get atuin_username)"
password="$("$csecret" get atuin_password)"
key="$("$csecret" get atuin_encryption_key)"

ATUIN_PASSWORD="$password" ATUIN_ENCRYPTION_KEY="$key" atuin login --username "$username"

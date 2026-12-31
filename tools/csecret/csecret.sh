#!/usr/bin/env bash

# Personal encrypted files and read-only JSON store; Bash 3.2+, GnuPG with OCB, jq.

usage() {
  local name="${0##*/}"
  printf 'Usage: %s [--passphrase-stdin] get KEY\n       %s [--passphrase-stdin] encrypt-file FILE\n       %s [--passphrase-stdin] decrypt-file FILE.gpg [OUTPUT|-]\n' \
    "$name" "$name" "$name"
}

check_arguments() {
  case "${1:-}" in
    get)
      [[ $# == 2 && -n "$2" ]] && return
      ;;
    encrypt-file)
      [[ $# == 2 && -n "$2" && "$2" != - && "$2" != *.gpg ]] && return
      ;;
    decrypt-file)
      [[ ($# == 2 || $# == 3) && "$2" == ?*.gpg && -n "${3--}" ]] && return
      ;;
  esac
  usage >&2
  exit 2
}

read_passphrase() {
  local directory="$1" source="$2" key=''
  case "$source" in
    stdin)
      if IFS= read -r -d '' key; then
        key=''
      fi
      ;;
    Darwin)
      source="$directory/secrets.json"
      key="$(jq -ers '
        select(length == 1) | .[0].codespace_workspace_key
        | select(type == "string" and index("\u0000") == null and index("\n") == null)
      ' "$source" 2>/dev/null)" || key=''
      ;;
    Linux)
      source=/run/secrets/codespace_workspace_key
      # Read through EOF without silently dropping NUL bytes or extra newlines.
      if IFS= read -r -d '' key 2>/dev/null <"$source"; then
        key=''
      fi
      key="${key%$'\n'}"
      ;;
    *)
      printf 'error: csecret requires macOS or Linux\n' >&2
      return 1
      ;;
  esac
  if [[ "$key" != *[![:space:]]* || "$key" == *$'\n'* || "$key" == *$'\r'* ]]; then
    printf 'error: expected a non-blank single-line codespace_workspace_key in %s\n' "$source" >&2
    return 1
  fi
  printf '%s' "$key"
}

require_authenticated_payload() {
  # GPG can exit successfully for a plaintext-only OpenPGP packet.
  # Require exactly one AES-256 (9), OCB (2) payload inside a completed decryption.
  if ! awk '
    $1 != "[GNUPG:]" { next }
    $2 == "BEGIN_DECRYPTION" { if (state != 0) exit 1; state = 1 }
    $2 == "DECRYPTION_INFO" { if (state != 1 || $4 != 9 || $5 != 2) exit 1; state = 2 }
    $2 == "PLAINTEXT" { if (state != 2) exit 1; state = 3 }
    $2 == "DECRYPTION_OKAY" { if (state != 3) exit 1; state = 4 }
    $2 == "END_DECRYPTION" { if (state != 4) exit 1; state = 5 }
    END { if (state != 5) exit 1 }
  ' "$1"; then
    printf 'error: csecret requires one authenticated AES-256-OCB payload\n' >&2
    return 1
  fi
}

# Reads the passphrase on stdin and writes to a caller-owned staging file or stream.
crypt_file() {
  local operation="$1" gpg_home="$2" input="$3" output="$4"
  local status="$gpg_home/gpg.status"
  local -a options=(--decrypt)
  if [[ "$operation" == encrypt ]]; then
    # Workspace's static GPG supports only uncompressed OpenPGP payloads.
    # A fixed S2K count avoids starting gpg-agent for passphrase calibration.
    options=(--symmetric --force-ocb --cipher-algo AES256 --compress-algo none
      --s2k-digest-algo SHA512 --s2k-count 65011712)
  fi
  gpg --no-options --homedir "$gpg_home" --quiet --batch --no-autostart \
    --pinentry-mode loopback --no-symkey-cache --passphrase-fd 0 --status-fd 3 \
    --yes --output "$output" "${options[@]}" -- "$input" 3>"$status" || return
  if [[ "$operation" == decrypt ]]; then
    require_authenticated_payload "$status"
  fi
}

write_atomically() (
  local operation="$1" gpg_home="$2" input="$3" target="$4" temporary
  if [[ -d "$target" ]]; then
    printf 'error: csecret output is a directory\n' >&2
    return 1
  fi
  temporary="$(mktemp "$target.XXXXXX")"
  trap 'rm -f -- "$temporary"' EXIT
  crypt_file "$operation" "$gpg_home" "$input" "$temporary" || return
  if [[ "$operation" == encrypt ]]; then
    chmod 0644 -- "$temporary" || return
  fi
  mv -- "$temporary" "$target"
)

decrypt_stdout() {
  local encoded
  # Buffer in memory without Bash stripping trailing newlines or NUL bytes.
  encoded="$(crypt_file decrypt "$1" "$2" - | base64)" || return
  printf '%s' "$encoded" | base64 --decode
}

read_entry() {
  local gpg_home="$1" ciphertext="$2" key="$3" store
  store="$(crypt_file decrypt "$gpg_home" "$ciphertext" -)" || return
  printf '%s' "$store" | jq -esj --arg key "$key" '
    if length == 1 and (.[0] | type == "object") and (.[0][$key] | type == "string")
    then .[0][$key] else error("missing or invalid secret: " + $key) end
  '
}

main() (
  set -euo pipefail
  umask 077
  if ((BASH_VERSINFO[0] < 3 || (BASH_VERSINFO[0] == 3 && BASH_VERSINFO[1] < 2))); then
    printf 'error: Bash 3.2 or newer is required\n' >&2
    exit 1
  fi
  if [[ "${1:-}" == -h || "${1:-}" == --help ]]; then
    usage
    return
  fi
  local source=stdin
  if [[ "${1:-}" == --passphrase-stdin ]]; then
    shift
  else
    source="$(uname -s)"
  fi
  check_arguments "$@"

  local directory passphrase gpg_home
  directory="$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")"
  passphrase="$(read_passphrase "$directory" "$source")"
  gpg_home="$(mktemp -d)"
  trap 'rm -rf -- "$gpg_home"' EXIT

  printf '%s' "$passphrase" | case "$1" in
    get)
      read_entry "$gpg_home" "$directory/secrets.json.gpg" "$2"
      ;;
    encrypt-file)
      write_atomically encrypt "$gpg_home" "$2" "$2.gpg"
      ;;
    decrypt-file)
      if [[ "${3-}" == - ]]; then
        decrypt_stdout "$gpg_home" "$2"
      else
        write_atomically decrypt "$gpg_home" "$2" "${3-${2%.gpg}}"
      fi
      ;;
  esac
)

main "$@"

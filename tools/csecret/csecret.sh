#!/usr/bin/env bash

# Personal encrypted files and read-only JSON store; Bash 3.2+, GnuPG with OCB, jq.

usage() {
  local name="${0##*/}"
  printf 'Usage: %s get KEY\n       %s [--keychain SERVICE] encrypt-file FILE\n       %s [--keychain SERVICE] decrypt-file FILE.gpg [OUTPUT|-]\n' \
    "$name" "$name" "$name"
}

check_arguments() {
  local keychain_service="$1"
  shift
  case "${1:-}" in
    get)
      [[ -z "$keychain_service" && $# == 2 && -n "$2" ]] && return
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
  local directory="$1" keychain_service="$2" key="${CODESPACE_WORKSPACE_KEY:-}"
  if [[ -n "$keychain_service" ]]; then
    if ! key="$(security find-generic-password -a "$(id -un)" -s "$keychain_service" -w 2>/dev/null)" ||
      [[ -z "$key" ]]; then
      printf 'error: cannot read %s from macOS Keychain\n' "$keychain_service" >&2
      return 1
    fi
  else
    if [[ -z "$key" && "$directory" == /opt/csecret && -r /run/secrets/codespace_workspace_key ]]; then
      key="$(</run/secrets/codespace_workspace_key)" || return
    fi
    if [[ -z "$key" ]] && ! key="$(jq -ers '
      select(length == 1) | .[0].codespace_workspace_key
      | select(type == "string" and length > 0 and index("\u0000") == null)
    ' "$directory/secrets.json" 2>/dev/null)"; then
      printf 'error: set CODESPACE_WORKSPACE_KEY or add codespace_workspace_key to %s/secrets.json\n' "$directory" >&2
      return 1
    fi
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
    # A fixed S2K count avoids starting gpg-agent for passphrase calibration.
    options=(--symmetric --force-ocb --cipher-algo AES256 --s2k-digest-algo SHA512 --s2k-count 65011712)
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
  local keychain_service=''
  if [[ "${1:-}" == --keychain ]]; then
    if [[ $# -lt 3 || -z "$2" ]]; then
      usage >&2
      exit 2
    fi
    keychain_service="$2"
    shift 2
  fi
  check_arguments "$keychain_service" "$@"

  local directory passphrase gpg_home
  directory="$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")"
  passphrase="$(read_passphrase "$directory" "$keychain_service")"
  unset CODESPACE_WORKSPACE_KEY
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

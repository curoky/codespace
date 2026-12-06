#!/usr/bin/env bash

# Personal encrypted files and JSON store; Bash 3.2+, GnuPG with OCB, jq; macOS also uses Keychain and yq.

check_arguments() {
  local usage='Usage: csecret {get KEY|encrypt [startup.sh]|decrypt [startup.sh]|run startup.sh [ARG ...]|encrypt-file INPUT OUTPUT|decrypt-file INPUT OUTPUT|encrypt-config INPUT OUTPUT|decrypt-config INPUT [OUTPUT]}'
  case "${1:-}" in
    -h | --help)
      printf '%s\n' "$usage"
      exit 0
      ;;
    get)
      [[ $# == 2 ]] && return
      ;;
    encrypt | decrypt)
      [[ $# == 1 || ($# == 2 && $2 == startup.sh) ]] && return
      ;;
    run)
      [[ $# -ge 2 && $2 == startup.sh ]] && return
      ;;
    encrypt-file | decrypt-file | encrypt-config)
      [[ $# == 3 ]] && return
      ;;
    decrypt-config)
      [[ $# == 2 || $# == 3 ]] && return
      ;;
  esac
  printf '%s\n' "$usage" >&2
  exit 2
}

read_config_passphrase() {
  if [[ "$(uname -s)" != Darwin ]]; then
    printf 'error: Codespace config encryption requires macOS Keychain\n' >&2
    return 1
  fi
  local key
  if ! key="$(security find-generic-password -a "$(id -un)" -s codespace.config -w 2>/dev/null)" ||
    [[ -z "$key" ]]; then
    printf 'error: cannot read codespace.config from macOS Keychain\n' >&2
    return 1
  fi
  printf '%s' "$key"
}

read_passphrase() {
  case "$(uname -s)" in
    Linux)
      cat /run/secrets/codespace_workspace_key
      ;;
    Darwin)
      if ! decrypt_config "$directory/../../control/config.yaml.gpg" | yq eval-all --yaml-fix-merge-anchor-to-spec -e -r '
        [.] | select(length == 1) | .[0].secrets.codespace_workspace_key |
          explode(.) | select(tag == "!!str") | select(trim != "")
      ' - 2>/dev/null; then
        printf 'error: cannot read codespace_workspace_key from encrypted Codespace config\n' >&2
        return 1
      fi
      ;;
    *)
      printf 'error: unsupported csecret platform\n' >&2
      return 1
      ;;
  esac
}

run_gpg() {
  printf '%s' "$passphrase" |
    gpg --no-options --homedir "$gpg_home" --quiet --batch --no-autostart \
      --pinentry-mode loopback --no-symkey-cache --passphrase-fd 0 "$@"
}

write_atomically() {
  local target="$1" action="$2"
  shift 2
  if [[ -d "$target" ]]; then
    printf 'error: csecret output is a directory\n' >&2
    return 1
  fi
  temporary="$(mktemp "$target.XXXXXX")"
  "$action" --yes --output "$temporary" "$@"
  mv -- "$temporary" "$target"
  temporary=
}

encrypt_file() {
  # A fixed S2K count avoids starting gpg-agent for passphrase calibration.
  run_gpg --force-ocb --cipher-algo AES256 --s2k-digest-algo SHA512 --s2k-count 65011712 \
    --symmetric "$@"
}

decrypt_file() {
  local status="$gpg_home/decrypt.status"
  run_gpg --status-fd 3 --decrypt "$@" 3>"$status" || return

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
  ' "$status"; then
    printf 'error: csecret requires one authenticated AES-256-OCB payload\n' >&2
    return 1
  fi
}

decrypt_config() {
  local passphrase encoded
  passphrase="$(read_config_passphrase)" || return
  # Buffer in memory without Bash stripping trailing newlines or NUL bytes.
  encoded="$(decrypt_file --output - -- "$1" | base64)" || return
  printf '%s' "$encoded" | base64 --decode
}

# shellcheck disable=SC2329 # Invoked by the EXIT trap in main.
cleanup() {
  [[ -z "$temporary" ]] || rm -f -- "$temporary"
  [[ -z "$gpg_home" ]] || rm -rf -- "$gpg_home"
}

# A subshell keeps local cleanup state alive when errexit unwinds the function.
main() (
  set -euo pipefail
  umask 077
  if ((BASH_VERSINFO[0] < 3 || (BASH_VERSINFO[0] == 3 && BASH_VERSINFO[1] < 2))); then
    printf 'error: Bash 3.2 or newer is required\n' >&2
    exit 1
  fi
  check_arguments "$@"

  local directory passphrase gpg_home='' temporary=''
  directory="$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")"
  local plaintext="$directory/secrets.json"
  if [[ $1 != get && $# -ge 2 ]]; then
    plaintext="$directory/$2"
  fi
  local ciphertext="$plaintext.gpg"
  trap 'cleanup' EXIT
  gpg_home="$(mktemp -d)"

  case "$1" in
    encrypt-config)
      passphrase="$(read_config_passphrase)"
      write_atomically "$3" encrypt_file -- "$2"
      return
      ;;
    decrypt-config)
      if [[ $# == 3 ]]; then
        passphrase="$(read_config_passphrase)"
        write_atomically "$3" decrypt_file -- "$2"
      else
        decrypt_config "$2"
      fi
      return
      ;;
  esac

  passphrase="$(read_passphrase)"
  case "$1" in
    get)
      # Do not release a value until GPG has authenticated the complete store.
      local store
      store="$(decrypt_file --output - "$ciphertext")"
      printf '%s' "$store" |
        jq -j --arg key "$2" 'if has($key) then .[$key] else error("secret not found: " + $key) end'
      ;;
    encrypt)
      if [[ $# == 1 ]]; then
        jq -e 'type == "object"' "$plaintext" >/dev/null
      elif ! bash -n -- "$plaintext" 2>/dev/null; then
        printf 'error: cannot read startup.sh or it is not valid Bash\n' >&2
        exit 1
      fi
      write_atomically "$ciphertext" encrypt_file -- "$plaintext"
      ;;
    decrypt)
      write_atomically "$plaintext" decrypt_file "$ciphertext"
      ;;
    encrypt-file)
      write_atomically "$3" encrypt_file -- "$2"
      ;;
    decrypt-file)
      write_atomically "$3" decrypt_file -- "$2"
      ;;
    run)
      # GPG may write plaintext before reporting an authentication failure.
      local script="$gpg_home/startup.sh"
      decrypt_file --output "$script" "$ciphertext"
      bash -- "$script" "${@:3}"
      ;;
  esac
)

main "$@"

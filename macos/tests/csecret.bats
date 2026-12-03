#!/usr/bin/env bats

setup() {
  bats_require_minimum_version 1.5.0
  export HOME="$BATS_TEST_TMPDIR/home"
  mkdir -p "$HOME/.config/codespace" "$BATS_TEST_TMPDIR/gpg"
  chmod 700 "$BATS_TEST_TMPDIR/gpg"
  printf '%s\n' 'secrets:' '  codespace_workspace_key: fixture-passphrase' >"$HOME/.config/codespace/config.yaml"

  # Use the same disposable macOS-style key source on Linux.
  # shellcheck disable=SC2329 # Invoked by the csecret child shell.
  uname() { printf '%s\n' Darwin; }
  export -f uname
  csecret="$BATS_TEST_TMPDIR/csecret.sh"
  plaintext="$BATS_TEST_TMPDIR/secrets.json"
  ciphertext="$plaintext.gpg"
  cp "$BATS_TEST_DIRNAME/../../tools/csecret/csecret.sh" "$csecret"
  printf '%s\n' '{"fixture":"fixture-value\n"}' >"$plaintext"
}

fixture_gpg() {
  gpg --no-options --homedir "$BATS_TEST_TMPDIR/gpg" --batch --no-autostart "$@"
}

assert_store_rejected() {
  run --separate-stderr "$csecret" get fixture
  [ "$status" -ne 0 ]
  [ -z "$output" ]
  rm "$plaintext"
  run --separate-stderr "$csecret" decrypt
  [ "$status" -ne 0 ]
  [ ! -e "$plaintext" ]
}

@test "csecret round-trips OCB ciphertext and get preserves the value byte for byte" {
  "$csecret" encrypt
  mv "$plaintext" "$BATS_TEST_TMPDIR/expected"
  "$csecret" get fixture >"$BATS_TEST_TMPDIR/value"
  cmp "$BATS_TEST_TMPDIR/value" <(printf 'fixture-value\n')
  [ ! -e "$plaintext" ]
  "$csecret" decrypt
  cmp "$plaintext" "$BATS_TEST_TMPDIR/expected"
}

@test "csecret rejects an unencrypted OpenPGP packet" {
  fixture_gpg --store --output "$ciphertext" "$plaintext"
  assert_store_rejected
}

@test "csecret rejects non-OCB ciphertext" {
  printf '%s' fixture-passphrase |
    fixture_gpg --pinentry-mode loopback --no-symkey-cache --passphrase-fd 0 \
      --rfc4880 --cipher-algo AES256 --s2k-count 65011712 --symmetric --output "$ciphertext" "$plaintext"
  assert_store_rejected
}

@test "csecret rejects truncated ciphertext without returning a value" {
  "$csecret" encrypt
  local size
  size="$(wc -c <"$ciphertext")"
  head -c "$((size - 1))" "$ciphertext" >"$BATS_TEST_TMPDIR/truncated.gpg"
  mv "$BATS_TEST_TMPDIR/truncated.gpg" "$ciphertext"
  assert_store_rejected
}

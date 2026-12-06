#!/usr/bin/env bats

setup() {
  bats_require_minimum_version 1.5.0
  export HOME="$BATS_TEST_TMPDIR/home"
  repo="$BATS_TEST_TMPDIR/checkout"
  csecret_dir="$repo/tools/csecret"
  mkdir -p "$HOME/.local/bin" "$repo/control" "$csecret_dir" "$BATS_TEST_TMPDIR/gpg"
  chmod 700 "$BATS_TEST_TMPDIR/gpg"

  # Use the same disposable macOS-style key source on Linux.
  # shellcheck disable=SC2329 # Invoked by the csecret child shell.
  uname() { printf '%s\n' Darwin; }
  # shellcheck disable=SC2329 # Invoked by the csecret child shell.
  security() {
    [[ $# == 6 && "$1" == find-generic-password && "$2" == -a && "$3" == "$(id -un)" &&
    "$4" == -s && "$5" == codespace.config && "$6" == -w ]] || return 1
    printf '%s\n' fixture-config-passphrase
  }
  export -f uname security
  csecret="$HOME/.local/bin/csecret"
  config="$repo/control/config.yaml.gpg"
  config_source="$BATS_TEST_TMPDIR/config.yaml"
  config_plaintext="$repo/control/config.yaml"
  plaintext="$csecret_dir/secrets.json"
  ciphertext="$plaintext.gpg"
  startup="$csecret_dir/startup.sh"
  marker="$HOME/startup-ran"
  cp "$BATS_TEST_DIRNAME/../../tools/csecret/csecret.sh" "$csecret_dir/"
  ln -s "$csecret_dir/csecret.sh" "$csecret"
  printf '%s\n' '# fixture' 'secrets:' '  codespace_workspace_key: fixture-passphrase' '' >"$config_source"
  "$csecret" encrypt-config "$config_source" "$config"
  cp "$config_source" "$config_plaintext"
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

truncate_ciphertext() {
  local size
  size="$(wc -c <"$1")"
  head -c "$((size - 1))" "$1" >"$BATS_TEST_TMPDIR/truncated.gpg"
  mv "$BATS_TEST_TMPDIR/truncated.gpg" "$1"
}

write_startup() {
  # shellcheck disable=SC2016 # HOME belongs to the fixture script's runtime.
  printf '%s\n' '#!/usr/bin/env bash' 'printf "%s\n" startup-ok >"$HOME/startup-ran"' >"$startup"
}

@test "csecret authenticates the entire config before streaming it byte for byte" {
  "$csecret" decrypt-config "$config" >"$BATS_TEST_TMPDIR/decrypted.yaml"
  cmp "$config_source" "$BATS_TEST_TMPDIR/decrypted.yaml"
  cmp "$config_source" "$config_plaintext"

  "$csecret" encrypt
  truncate_ciphertext "$config"
  run --separate-stderr "$csecret" decrypt-config "$config"
  [ "$status" -ne 0 ]
  [ -z "$output" ]
  run --separate-stderr "$csecret" get fixture
  [ "$status" -eq 0 ]
  [ "$output" = fixture-value ]
}

@test "csecret writes an authenticated config editing copy atomically with mode 0600" {
  local draft="${config%.gpg}" mode
  "$csecret" decrypt-config "$config" "$draft"
  cmp "$config_source" "$draft"
  if [[ "$OSTYPE" == darwin* ]]; then
    mode="$(stat -f %Lp "$draft")"
  else
    mode="$(stat -c %a "$draft")"
  fi
  [ "$mode" = 600 ]

  truncate_ciphertext "$config"
  run --separate-stderr "$csecret" decrypt-config "$config" "$draft"
  [ "$status" -ne 0 ]
  [ -z "$output" ]
  cmp "$config_source" "$draft"
}

@test "csecret needs Keychain only for config encryption and decryption" {
  "$csecret" encrypt
  # shellcheck disable=SC2329 # Invoked by the csecret child shell.
  security() { return 1; }
  export -f security
  run --separate-stderr "$csecret" decrypt-config "$config"
  [ "$status" -ne 0 ]
  [ -z "$output" ]
  [[ "$stderr" == *'macOS Keychain'* ]]
  run --separate-stderr "$csecret" get fixture
  [ "$status" -eq 0 ]
  [ "$output" = fixture-value ]
}

@test "csecret resolves the Workspace key from checkout independently of Home and cwd" {
  "$csecret" encrypt
  mkdir -p "$HOME/.config/codespace" "$BATS_TEST_TMPDIR/elsewhere"
  printf '%s\n' 'secrets:' '  codespace_workspace_key: wrong-key' >"$HOME/.config/codespace/config.yaml"
  cd "$BATS_TEST_TMPDIR/elsewhere"
  run --separate-stderr "$csecret" get fixture
  [ "$status" -eq 0 ]
  [ "$output" = fixture-value ]

  rm "$config_plaintext"
  run --separate-stderr "$csecret" get fixture
  [ "$status" -ne 0 ]
  [ -z "$output" ]
  [[ "$stderr" == *'control/config.yaml'* ]]
}

@test "csecret rejects invalid Workspace key config without exposing content" {
  "$csecret" encrypt
  local content
  for content in \
    'secrets: {codespace_workspace_key: null}' \
    'secrets: {codespace_workspace_key: 123}' \
    'secrets: {codespace_workspace_key: "  "}' \
    'secrets: {codespace_workspace_key: private-data}
---
secrets: {codespace_workspace_key: private-data}' \
    'secrets: {codespace_workspace_key: private-data, broken: [}'; do
    printf '%s\n' "$content" >"$config_plaintext"
    run --separate-stderr "$csecret" get fixture
    [ "$status" -ne 0 ]
    [ -z "$output" ]
    [[ "$stderr" == *'control/config.yaml'* ]]
    [[ "$stderr" != *private-data* ]]
  done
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
  truncate_ciphertext "$ciphertext"
  assert_store_rejected
}

@test "csecret authenticates standalone files before replacing the 0600 output" {
  local input="$BATS_TEST_TMPDIR/standalone input" encrypted="$BATS_TEST_TMPDIR/standalone.gpg"
  local destination="$BATS_TEST_TMPDIR/standalone output" mode
  printf 'fixture\000bytes\n' >"$input"
  "$csecret" encrypt-file "$input" "$encrypted"
  "$csecret" decrypt-file "$encrypted" "$destination"
  cmp "$input" "$destination"
  if [[ "$OSTYPE" == darwin* ]]; then
    mode="$(stat -f %Lp "$destination")"
  else
    mode="$(stat -c %a "$destination")"
  fi
  [ "$mode" = 600 ]

  truncate_ciphertext "$encrypted"
  run --separate-stderr "$csecret" decrypt-file "$encrypted" "$destination"
  [ "$status" -ne 0 ]
  [ -z "$output" ]
  cmp "$input" "$destination"
}

@test "Workspace SSH update installs only its login key and preserves it if decryption fails" {
  local identity=workspace_login_key_ed25519
  local staged="$BATS_TEST_TMPDIR/fixture-key" target="$HOME/.ssh/codespace/$identity"
  local source="$repo/remote/workspace/rootfs/home/x/.ssh/$identity" mode
  mkdir -p "$repo/macos/maintenance" "$(dirname "$source")" "$(dirname "$target")"
  cp "$BATS_TEST_DIRNAME/../maintenance/workspace-ssh.sh" "$repo/macos/maintenance/"
  ssh-keygen -q -t ed25519 -N '' -f "$staged"
  "$csecret" encrypt-file "$staged" "$source.gpg"
  ln -s "$source" "$target"

  "$repo/macos/maintenance/workspace-ssh.sh"
  [ ! -L "$target" ]
  [ ! -e "$source" ]
  cmp "$staged" "$target"
  if [[ "$OSTYPE" == darwin* ]]; then
    mode="$(stat -f %Lp "$target")"
  else
    mode="$(stat -c %a "$target")"
  fi
  [ "$mode" = 600 ]

  truncate_ciphertext "$source.gpg"
  run "$repo/macos/maintenance/workspace-ssh.sh"
  [ "$status" -ne 0 ]
  cmp "$staged" "$target"
}

@test "csecret round-trips and runs an authenticated Bash script from ciphertext alone" {
  write_startup
  "$csecret" encrypt startup.sh
  mv "$startup" "$BATS_TEST_TMPDIR/expected"
  "$csecret" run startup.sh
  cmp "$marker" <(printf 'startup-ok\n')
  [ ! -e "$startup" ]
  "$csecret" decrypt startup.sh
  cmp "$startup" "$BATS_TEST_TMPDIR/expected"
}

@test "csecret reports a failed startup script's exit status" {
  printf '%s\n' 'exit 42' >"$startup"
  "$csecret" encrypt startup.sh
  run "$csecret" run startup.sh
  [ "$status" -eq 42 ]
}

@test "csecret preserves arguments passed to the startup script" {
  # shellcheck disable=SC2016 # Expansion belongs to the startup script.
  printf '%s\n' 'printf "%s\n" "$@"' >"$startup"
  "$csecret" encrypt startup.sh
  "$csecret" run startup.sh --hosts 'two words' >"$BATS_TEST_TMPDIR/args"
  cmp "$BATS_TEST_TMPDIR/args" <(printf '%s\n' --hosts 'two words')
}

@test "csecret does not publish invalid Bash or print the source in diagnostics" {
  printf '%s\n' 'fixture-private )' >"$startup"
  run "$csecret" encrypt startup.sh
  [ "$status" -ne 0 ]
  [[ "$output" != *fixture-private* ]]
  [ ! -e "$startup.gpg" ]
}

@test "csecret does not execute an unencrypted OpenPGP script packet" {
  write_startup
  fixture_gpg --store --output "$startup.gpg" "$startup"
  run "$csecret" run startup.sh
  [ "$status" -ne 0 ]
  [ ! -e "$marker" ]
}

@test "csecret does not execute a script from truncated ciphertext" {
  write_startup
  "$csecret" encrypt startup.sh
  truncate_ciphertext "$startup.gpg"
  run "$csecret" run startup.sh
  [ "$status" -ne 0 ]
  [ ! -e "$marker" ]
}

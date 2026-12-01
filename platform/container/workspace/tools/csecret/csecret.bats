#!/usr/bin/env bats

setup_file() {
  bats_require_minimum_version 1.5.0
}

file_mode() {
  # uname is mocked by the secret fixtures; OSTYPE still identifies the native stat ABI.
  case "$OSTYPE" in
    darwin*) /usr/bin/stat -f %Lp "$1" ;;
    linux*) /usr/bin/stat -c %a "$1" ;;
    *) return 1 ;;
  esac
}

setup() {
  TOOL="$BATS_TEST_TMPDIR/tool"
  SCRIPT="$TOOL/csecret.sh"
  HOME="$BATS_TEST_TMPDIR/home"
  CSECRET_TEST_KEY="$BATS_TEST_TMPDIR/passphrase"
  REAL_GPG="$(command -v gpg)"
  export HOME TOOL CSECRET_TEST_KEY REAL_GPG
  mkdir -p "$TOOL" "$HOME" "$BATS_TEST_TMPDIR/bin"
  cp "$BATS_TEST_DIRNAME/csecret.sh" "$SCRIPT"
  printf fixture-passphrase >"$CSECRET_TEST_KEY"

  mkdir -p "$HOME/.config/codespace"
  printf 'secrets:\n  codespace_workspace_key: fixture-passphrase\n' \
    >"$HOME/.config/codespace/config.yaml"

  cat >"$BATS_TEST_TMPDIR/bin/uname" <<'EOF'
#!/bin/sh
printf 'Darwin\n'
EOF
  # Redirect the Linux mount only; macOS reads real YAML and GPG stays real.
  cat >"$BATS_TEST_TMPDIR/bin/cat" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
if [[ $# == 1 && $1 == /run/secrets/codespace_workspace_key ]]; then
  exec /bin/cat "$CSECRET_TEST_KEY"
fi
exec /bin/cat "$@"
EOF
  cat >"$BATS_TEST_TMPDIR/bin/gpg" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
args=()
for arg do
  if [[ $arg == --symmetric && ${TEST_FAIL_ENCRYPT:-0} == 1 ]]; then
    exit 42
  fi
  args+=("$arg")
done
exec "$REAL_GPG" "${args[@]}"
EOF
  chmod 0755 "$BATS_TEST_TMPDIR/bin/"*
  export PATH="$BATS_TEST_TMPDIR/bin:$PATH"

  cat >"$TOOL/secrets.json" <<'EOF'
{
  "token": "fixture-token",
  "empty": "",
  "multiline": " leading and trailing \n\n"
}
EOF
}

@test "encrypt and decrypt roundtrip with private files and no stdout" {
  cp "$TOOL/secrets.json" "$BATS_TEST_TMPDIR/expected"
  run --separate-stderr "$SCRIPT" encrypt
  [ "$status" -eq 0 ]
  [ -z "$output" ]
  [ "$(file_mode "$TOOL/secrets.json.gpg")" = 600 ]
  unlink "$TOOL/secrets.json"
  run --separate-stderr "$SCRIPT" decrypt
  [ "$status" -eq 0 ]
  [ -z "$output" ]
  cmp "$BATS_TEST_TMPDIR/expected" "$TOOL/secrets.json"
  [ "$(file_mode "$TOOL/secrets.json")" = 600 ]
}

@test "get preserves raw values without creating plaintext" {
  "$SCRIPT" encrypt
  printf '#!/bin/sh\nprintf "Linux\\n"\n' >"$BATS_TEST_TMPDIR/bin/uname"
  mkdir -p "$HOME/.local/bin"
  ln -s "$SCRIPT" "$HOME/.local/bin/csecret"
  cd "$HOME"
  for key in token empty multiline; do
    jq -j --arg key "$key" '.[$key]' "$TOOL/secrets.json" >"$BATS_TEST_TMPDIR/expected"
    "$HOME/.local/bin/csecret" get "$key" >"$BATS_TEST_TMPDIR/actual"
    cmp "$BATS_TEST_TMPDIR/expected" "$BATS_TEST_TMPDIR/actual"
  done
  unlink "$TOOL/secrets.json"
  "$SCRIPT" get token >"$BATS_TEST_TMPDIR/actual"
  [ "$(<"$BATS_TEST_TMPDIR/actual")" = fixture-token ]
  [ ! -e "$TOOL/secrets.json" ]
  run "$SCRIPT" get missing
  [ "$status" -ne 0 ]
  [[ "$output" == *'secret not found: missing'* ]]
  [ -z "$(find "$TOOL" -name 'secrets.json.*' ! -name 'secrets.json.gpg' -print -quit)" ]
}

@test "missing or invalid macOS key config preserves both files and exposes no values" {
  "$SCRIPT" encrypt
  cp "$TOOL/secrets.json.gpg" "$BATS_TEST_TMPDIR/previous.gpg"
  cp "$TOOL/secrets.json" "$BATS_TEST_TMPDIR/previous.json"
  for data in '{}' 'secrets: {codespace_workspace_key: [private-fixture]}' \
    'secrets: {codespace_workspace_key: "  "}' 'secrets: ['; do
    printf '%s\n' "$data" >"$HOME/.config/codespace/config.yaml"
    run --separate-stderr "$SCRIPT" decrypt
    [ "$status" -ne 0 ]
    [ -z "$output" ]
    [[ "$stderr" != *private-fixture* ]]
    cmp "$BATS_TEST_TMPDIR/previous.gpg" "$TOOL/secrets.json.gpg"
    cmp "$BATS_TEST_TMPDIR/previous.json" "$TOOL/secrets.json"
  done
}

@test "failed encryption or decryption preserves existing targets" {
  "$SCRIPT" encrypt
  cp "$TOOL/secrets.json.gpg" "$BATS_TEST_TMPDIR/previous.gpg"
  export TEST_FAIL_ENCRYPT=1
  run "$SCRIPT" encrypt
  [ "$status" -eq 42 ]
  cmp "$BATS_TEST_TMPDIR/previous.gpg" "$TOOL/secrets.json.gpg"
  printf wrong-passphrase >"$CSECRET_TEST_KEY"
  printf 'secrets:\n  codespace_workspace_key: wrong-passphrase\n' \
    >"$HOME/.config/codespace/config.yaml"
  cp "$TOOL/secrets.json" "$BATS_TEST_TMPDIR/previous.json"
  run "$SCRIPT" decrypt
  [ "$status" -ne 0 ]
  cmp "$BATS_TEST_TMPDIR/previous.json" "$TOOL/secrets.json"
  [ -z "$(find "$TOOL" -name 'secrets.json.*' ! -name 'secrets.json.gpg' -print -quit)" ]
}

@test "invalid JSON or a non-object cannot replace valid ciphertext" {
  "$SCRIPT" encrypt
  cp "$TOOL/secrets.json.gpg" "$BATS_TEST_TMPDIR/previous.gpg"
  for data in '{"token":' '[]'; do
    printf '%s' "$data" >"$TOOL/secrets.json"
    run "$SCRIPT" encrypt
    [ "$status" -ne 0 ]
    cmp "$BATS_TEST_TMPDIR/previous.gpg" "$TOOL/secrets.json.gpg"
    [ -z "$(find "$TOOL" -name 'secrets.json.gpg.*' -print -quit)" ]
  done
  run --separate-stderr "$SCRIPT" get token
  [ "$status" -eq 0 ]
  [ "$output" = fixture-token ]
}

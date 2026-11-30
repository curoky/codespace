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
  "multiline": " leading and trailing \n\n",
  "llmbox_access_token": "fixture\"token\\\n$token",
  "llmbox_expires_at": "2000-01-01T00:00:00.123456789Z",
  "OAUTH_DOMAIN": "fixture-oauth",
  "MODEL_DOMAIN": "fixture-model",
  "OAUTH_CLIENT_ID": "fixture-client",
  "LLMBOX_SOURCE": "fixture-source"
}
EOF
}

prepare_custom_job() {
  mkdir -p "$HOME/.codex" "$HOME/.local/bin"
  cat >"$HOME/.local/bin/csecret" <<'EOF'
#!/usr/bin/env bash
jq -jr --arg key "$2" 'if has($key) then .[$key] else error("missing secret") end' "$TOOL/secrets.json"
EOF
  chmod 0755 "$HOME/.local/bin/csecret"
  printf 'printf installed > "%s/installed"\n' "$HOME" >"$BATS_TEST_TMPDIR/install.sh"
  jq --arg url "file://$BATS_TEST_TMPDIR/install.sh" '.traecli_download_curl = $url' \
    "$TOOL/secrets.json" >"$BATS_TEST_TMPDIR/updated.json"
  mv "$BATS_TEST_TMPDIR/updated.json" "$TOOL/secrets.json"
  cp "$TOOL/secrets.json" "$BATS_TEST_TMPDIR/valid.json"
  cp "$BATS_TEST_DIRNAME/../../rootfs/home/x/.codex/llmbox.config.toml.template" "$HOME/.codex/"
  sed "s@/home/x@$HOME@g" "$BATS_TEST_DIRNAME/../../rootfs/etc/s6/s6-rc.d/custom-job/run.sh" >"$BATS_TEST_TMPDIR/custom-job.sh"
  printf 'previous profile\n' >"$HOME/.codex/llmbox.config.toml"
  printf 'previous credentials\n' >"$HOME/.codex/llmbox.auth.json"
  chmod 0755 "$HOME/.codex"
  chmod 0644 "$HOME/.codex/llmbox.config.toml" "$HOME/.codex/llmbox.auth.json"
  cp "$HOME/.codex/llmbox.config.toml" "$BATS_TEST_TMPDIR/previous.toml"
  cp "$HOME/.codex/llmbox.auth.json" "$BATS_TEST_TMPDIR/previous.auth"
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

@test "custom-job privately publishes escaped credentials including expired values before installation" {
  prepare_custom_job
  run --separate-stderr bash "$BATS_TEST_TMPDIR/custom-job.sh"
  [ "$status" -eq 0 ]
  [ -z "$output" ]
  [ "$(<"$HOME/installed")" = installed ]
  run grep -Eq '@[A-Z_]+@' "$HOME/.codex/llmbox.config.toml"
  [ "$status" -eq 1 ]
  grep -Fq 'client_id = "fixture-client"' "$HOME/.codex/llmbox.config.toml"
  jq '{access_token: .llmbox_access_token, expires_at: .llmbox_expires_at}' \
    "$TOOL/secrets.json" >"$BATS_TEST_TMPDIR/expected.auth"
  cmp "$BATS_TEST_TMPDIR/expected.auth" "$HOME/.codex/llmbox.auth.json"
  [ "$(file_mode "$HOME/.codex")" = 700 ]
  [ "$(file_mode "$HOME/.codex/llmbox.config.toml")" = 600 ]
  [ "$(file_mode "$HOME/.codex/llmbox.auth.json")" = 600 ]
  [ -z "$(find "$HOME/.codex" -name '.custom-job.*' -print -quit)" ]
}

@test "custom-job rejects missing or malformed credentials before publishing files or installing" {
  prepare_custom_job
  local update
  for update in 'del(.llmbox_expires_at)' '.llmbox_expires_at = "invalid-fixture"' \
    '.llmbox_expires_at = "2030-02-30T00:00:00Z"' '.llmbox_access_token = ""'; do
    jq "$update" "$BATS_TEST_TMPDIR/valid.json" >"$TOOL/secrets.json"
    run bash "$BATS_TEST_TMPDIR/custom-job.sh"
    [ "$status" -ne 0 ]
    [[ "$output" != *fixture* ]]
    cmp "$BATS_TEST_TMPDIR/previous.toml" "$HOME/.codex/llmbox.config.toml"
    cmp "$BATS_TEST_TMPDIR/previous.auth" "$HOME/.codex/llmbox.auth.json"
    [ ! -e "$HOME/installed" ]
    [ -z "$(find "$HOME/.codex" -name '.custom-job.*' -print -quit)" ]
  done
}

#!/usr/bin/env bats

setup() {
  bats_require_minimum_version 1.5.0
  export HOME="$BATS_TEST_TMPDIR/home"
  repo="$HOME/workspace/codespace"
  csecret_dir="$repo/tools/csecret"
  jobs="$BATS_TEST_TMPDIR/s6"
  mkdir -p "$repo/control" "$csecret_dir" "$BATS_TEST_TMPDIR/gpg" \
    "$jobs/init/hosts-init" "$jobs/init/extra-init" "$jobs/auth/codex-llmbox-init" \
    "$jobs/auth/colab-login"
  chmod 700 "$BATS_TEST_TMPDIR/gpg"

  # shellcheck disable=SC2329 # Invoked by the csecret child shell.
  uname() { printf '%s\n' "$CSECRET_TEST_OS"; }
  export -f uname
  export CSECRET_TEST_OS=Darwin
  csecret="$csecret_dir/csecret.sh"
  workspace_csecret="$csecret_dir/csecret-workspace.sh"
  workspace_key="$BATS_TEST_TMPDIR/workspace-key"
  config_source="$repo/control/deployment.yaml"
  config="$config_source.gpg"
  plaintext="$csecret_dir/secrets.json"
  ciphertext="$plaintext.gpg"
  startup="$jobs/init/extra-init/extra-init.sh"
  llmbox="$jobs/auth/codex-llmbox-init/llmbox-init.sh"
  entries="$jobs/init/hosts-init/hosts.txt"
  hosts="$BATS_TEST_TMPDIR/hosts"
  marker="$HOME/startup-ran"
  s6_dir="$BATS_TEST_DIRNAME/../../remote/workspace/rootfs/etc/s6/s6-rc.d"
  cp "$BATS_TEST_DIRNAME/../../tools/csecret/"{csecret.sh,Taskfile.yaml} "$csecret_dir/"
  # Redirect the fixed mount path only in the fixture, without creating a system secret.
  sed "s|/run/secrets/codespace_workspace_key|$workspace_key|g" "$csecret" >"$workspace_csecret"
  chmod +x "$workspace_csecret"
  printf '%s\n' fixture-passphrase >"$workspace_key"
  printf '%s\n' '# fixture' 'hosts:' '  fixture: {}' '' >"$config_source"
  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase","fixture":"fixture-value\n","empty":""}' >"$plaintext"
}

fixture_gpg() {
  gpg --no-options --homedir "$BATS_TEST_TMPDIR/gpg" --batch --no-autostart "$@"
}

assert_store_rejected() {
  run --separate-stderr "$csecret" get fixture
  [ "$status" -ne 0 ]
  [ -z "$output" ]
  mv "$plaintext" "$BATS_TEST_TMPDIR/expected"
  run --separate-stderr env CSECRET_TEST_OS=Linux "$workspace_csecret" decrypt-file "$ciphertext"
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
  printf '%s\n' '#!/usr/bin/env bash' \
    '[[ $# == 0 && $PWD == "$HOME" ]] || exit 1' \
    'printf "%s\n" startup-ok >"$HOME/startup-ran"' >"$startup"
}

require_workspace_job_tools() {
  if [[ "$OSTYPE" != linux* ]] || ! command -v execlineb >/dev/null; then
    skip 'requires Linux and execline'
  fi
}

run_workspace_job() {
  # Use fixture paths and the test user instead of modifying system files or switching users.
  CSECRET_TEST_OS=Linux execlineb -Pc "$(sed \
    -e "s|/var/log/|$BATS_TEST_TMPDIR/|g" \
    -e "s|/etc/s6/s6-rc.d/|$jobs/|g" \
    -e "s|/opt/csecret/csecret.sh|$workspace_csecret|g" \
    -e "s|/home/x/.codex/llmbox.config.toml.template|$HOME/.codex/llmbox.config.toml.template|g" \
    -e "s|/home/x/.local/opt/uv/tools/google-colab-cli/bin/python|${colab_python:-/home/x/.local/opt/uv/tools/google-colab-cli/bin/python}|g" \
    -e "s|/home/x/.gemini/|$HOME/.gemini/|g" \
    -e "s|/etc/hosts|$hosts|g" \
    -e "s|^cd /home/x$|cd $HOME|" \
    -e "s|chgrp x |chgrp $(id -g) |" \
    -e '/^s6-setuidgid x$/d' \
    -e "s|^s6-env HOME=/home/x$|env HOME=$HOME|" \
    "$s6_dir/$1/up")"
}

mode_of() {
  if [[ "$OSTYPE" == darwin* ]]; then
    stat -f %Lp "$1"
  else
    stat -c %a "$1"
  fi
}

@test "csecret authenticates the entire config before streaming it byte for byte" {
  "$csecret" encrypt-file "$config_source"
  mv "$config_source" "$BATS_TEST_TMPDIR/expected.yaml"
  "$csecret" decrypt-file "$config" - >"$BATS_TEST_TMPDIR/decrypted.yaml"
  cmp "$BATS_TEST_TMPDIR/expected.yaml" "$BATS_TEST_TMPDIR/decrypted.yaml"
  [ ! -e "$config_source" ]

  truncate_ciphertext "$config"
  run --separate-stderr "$csecret" decrypt-file "$config" -
  [ "$status" -ne 0 ]
  [ -z "$output" ]
}

@test "csecret writes an authenticated config editing copy atomically with mode 0600" {
  local draft="$BATS_TEST_TMPDIR/config-draft.yaml"
  "$csecret" encrypt-file "$config_source"
  "$csecret" decrypt-file "$config" "$draft"
  cmp "$config_source" "$draft"
  [ "$(mode_of "$draft")" = 600 ]

  truncate_ciphertext "$config"
  run --separate-stderr "$csecret" decrypt-file "$config" "$draft"
  [ "$status" -ne 0 ]
  [ -z "$output" ]
  cmp "$config_source" "$draft"
}

@test "csecret round-trips uncompressed OCB ciphertext and preserves the value byte for byte" {
  "$csecret" encrypt-file "$plaintext"
  run --separate-stderr fixture_gpg --pinentry-mode loopback --passphrase-file "$workspace_key" \
    --list-packets "$ciphertext"
  [ "$status" -eq 0 ]
  [[ "$output" == *':literal data packet:'* ]]
  [[ "$output" != *':compressed packet:'* ]]

  "$csecret" get fixture >"$BATS_TEST_TMPDIR/value"
  cmp "$BATS_TEST_TMPDIR/value" <(printf 'fixture-value\n')
  run --separate-stderr "$csecret" get empty
  [ "$status" -eq 0 ]
  [ -z "$output" ]
  run --separate-stderr "$csecret" get missing
  [ "$status" -ne 0 ]
  [ -z "$output" ]
}

@test "macOS csecret uses only the JSON beside the real script path" {
  "$csecret" encrypt-file "$plaintext"
  ln -s "$csecret" "$HOME/csecret.sh"
  cd "$HOME"
  run --separate-stderr env CODESPACE_WORKSPACE_KEY=wrong-passphrase ./csecret.sh get fixture
  [ "$status" -eq 0 ]
  [ "$output" = fixture-value ]

  rm "$plaintext"
  run --separate-stderr env CODESPACE_WORKSPACE_KEY=fixture-passphrase ./csecret.sh get fixture
  [ "$status" -ne 0 ]
  [ -z "$output" ]
  [[ "$stderr" == *"$plaintext"* ]]
}

@test "csecret can decrypt with an explicit stdin passphrase" {
  "$csecret" encrypt-file "$plaintext"
  expected="$BATS_TEST_TMPDIR/expected.json"
  mv "$plaintext" "$expected"

  decrypted="$BATS_TEST_TMPDIR/decrypted.json"
  if printf '%s' wrong-passphrase | "$csecret" --passphrase-stdin decrypt-file "$ciphertext" "$decrypted"; then
    return 1
  fi
  [ ! -e "$decrypted" ]
  printf '%s' fixture-passphrase | "$csecret" --passphrase-stdin decrypt-file "$ciphertext" "$decrypted"
  cmp "$expected" "$decrypted"
}

@test "Workspace csecret uses only the mounted key" {
  "$csecret" encrypt-file "$plaintext"
  printf '%s\n' '{"codespace_workspace_key":"wrong-passphrase"}' >"$plaintext"
  run --separate-stderr env CSECRET_TEST_OS=Linux CODESPACE_WORKSPACE_KEY=wrong-passphrase \
    "$workspace_csecret" get fixture
  [ "$status" -eq 0 ]
  [ "$output" = fixture-value ]

  rm "$workspace_key"
  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase"}' >"$plaintext"
  run --separate-stderr env CSECRET_TEST_OS=Linux CODESPACE_WORKSPACE_KEY=fixture-passphrase \
    "$workspace_csecret" get fixture
  [ "$status" -ne 0 ]
  [ -z "$output" ]
  [[ "$stderr" == *"$workspace_key"* ]]
}

@test "csecret rejects malformed keys without using a valid first line" {
  "$csecret" encrypt-file "$plaintext"
  local key
  for key in 'fixture-passphrase\nwrong' 'fixture-passphrase\n' 'fixture-passphrase\r' 'fixture-passphrase\u0000wrong'; do
    printf '{"codespace_workspace_key":"%s"}\n' "$key" >"$plaintext"
    run --separate-stderr "$csecret" get fixture
    [ "$status" -ne 0 ]
    [ -z "$output" ]
    [[ "$stderr" == *"$plaintext"* ]]
  done

  for key in 'fixture-passphrase\nwrong' 'fixture-passphrase\n\n' 'fixture-passphrase\r\n' 'fixture-passphrase\000wrong'; do
    printf '%b' "$key" >"$workspace_key"
    run --separate-stderr env CSECRET_TEST_OS=Linux "$workspace_csecret" get fixture
    [ "$status" -ne 0 ]
    [ -z "$output" ]
    [[ "$stderr" == *"$workspace_key"* ]]
  done
}

@test "csecret get rejects a non-string value and has no KV write API" {
  printf '{"codespace_workspace_key":"fixture-passphrase","fixture":123}\n' >"$plaintext"
  "$csecret" encrypt-file "$plaintext"
  run --separate-stderr "$csecret" get fixture
  [ "$status" -ne 0 ]
  [ -z "$output" ]
  run "$csecret" set fixture other
  [ "$status" -eq 2 ]
}

@test "csecret maintenance round-trips the complete store including the Workspace key" {
  cp "$plaintext" "$BATS_TEST_TMPDIR/expected"
  task --dir "$csecret_dir" encrypt
  "$csecret" decrypt-file "$ciphertext" - | cmp "$BATS_TEST_TMPDIR/expected" -
  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase"}' >"$plaintext"
  task --dir "$csecret_dir" decrypt
  cmp "$plaintext" "$BATS_TEST_TMPDIR/expected"
  [ "$(mode_of "$plaintext")" = 600 ]

  truncate_ciphertext "$ciphertext"
  run task --dir "$csecret_dir" decrypt
  [ "$status" -ne 0 ]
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
  "$csecret" encrypt-file "$plaintext"
  truncate_ciphertext "$ciphertext"
  assert_store_rejected
}

@test "csecret authenticates standalone files before replacing the 0600 output" {
  local input="$BATS_TEST_TMPDIR/standalone input" encrypted="$BATS_TEST_TMPDIR/standalone input.gpg"
  local destination="$BATS_TEST_TMPDIR/standalone output" scratch="$BATS_TEST_TMPDIR/tmp" mode
  mkdir "$scratch"
  printf 'fixture\000bytes\n' >"$input"
  "$csecret" encrypt-file "$input"
  TMPDIR="$scratch" "$csecret" decrypt-file "$encrypted" "$destination"
  cmp "$input" "$destination"
  [ -z "$(ls -A "$scratch")" ]
  "$csecret" decrypt-file "$encrypted" - >"$BATS_TEST_TMPDIR/stream"
  cmp "$input" "$BATS_TEST_TMPDIR/stream"
  if [[ "$OSTYPE" == darwin* ]]; then
    mode="$(stat -f %Lp "$destination")"
  else
    mode="$(stat -c %a "$destination")"
  fi
  [ "$mode" = 600 ]

  truncate_ciphertext "$encrypted"
  run --separate-stderr env TMPDIR="$scratch" "$csecret" decrypt-file "$encrypted" "$destination"
  [ "$status" -ne 0 ]
  [ -z "$output" ]
  cmp "$input" "$destination"
  [ -z "$(ls -A "$scratch")" ]
  run -1 compgen -G "$destination.??????"
}

@test "Workspace SSH update installs only its login key and preserves it if decryption fails" {
  local identity=workspace_login_key_ed25519
  local staged="$BATS_TEST_TMPDIR/fixture-key" target="$HOME/.ssh/$identity"
  local source="$repo/remote/workspace/rootfs/home/x/.ssh/$identity" mode
  mkdir -p "$repo/macos/maintenance" "$(dirname "$source")" "$(dirname "$target")"
  cp "$BATS_TEST_DIRNAME/../maintenance/workspace-ssh.sh" "$repo/macos/maintenance/"
  ssh-keygen -q -t ed25519 -N '' -f "$staged"
  cp "$staged" "$source"
  "$csecret" encrypt-file "$source"
  rm "$source"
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

@test "macOS LLMBox maintenance runs the authenticated shared script with the checkout template" {
  local rootfs="$repo/remote/workspace/rootfs"
  local script="$rootfs/etc/s6/s6-rc.d/auth/codex-llmbox-init/llmbox-init.sh"
  local template="$rootfs/home/x/.codex/llmbox.config.toml.template"
  local maintenance="$repo/macos/maintenance/codex-llmbox.sh"
  mkdir -p "$(dirname "$script")" "$(dirname "$template")" "$(dirname "$maintenance")"
  cp "$BATS_TEST_DIRNAME/../maintenance/codex-llmbox.sh" "$maintenance"
  printf '%s\n' fixture-template >"$template"
  cat >"$script" <<'SCRIPT'
#!/usr/bin/env bash
set -euo pipefail
[[ $# == 1 && $(<"$1") == fixture-template ]]
mkdir -p "$HOME/.codex"
printf '%s\n' fixture-profile >"$HOME/.codex/llmbox.config.toml"
printf '%s\n' fixture-auth >"$HOME/.codex/llmbox.auth.json"
SCRIPT
  "$csecret" encrypt-file "$script"
  rm "$script"

  # shellcheck disable=SC2329 # Invoked by the maintenance script.
  go() {
    [[ "$1" == build && "$4" == -o ]] || return 1
    printf '%s\n' '#!/bin/sh' 'exit 0' >"$5"
    chmod 700 "$5"
  }
  export -f go

  run "$maintenance"
  [ "$status" -eq 0 ]
  [ -x "$HOME/.local/bin/codex-llmbox" ]
  [ "$(<"$HOME/.codex/llmbox.config.toml")" = fixture-profile ]
  [ "$(<"$HOME/.codex/llmbox.auth.json")" = fixture-auth ]

  truncate_ciphertext "$script.gpg"
  printf '%s\n' current-auth >"$HOME/.codex/llmbox.auth.json"
  run "$maintenance"
  [ "$status" -ne 0 ]
  [ "$(<"$HOME/.codex/llmbox.auth.json")" = current-auth ]
}

@test "Workspace extra-init and LLMBox jobs decrypt and run their own scripts" {
  require_workspace_job_tools
  write_startup
  # shellcheck disable=SC2016 # HOME belongs to the fixture script's runtime.
  printf '%s\n' '#!/usr/bin/env bash' \
    '[[ $# == 1 && $1 == "$HOME/.codex/llmbox.config.toml.template" ]] || exit 1' \
    'printf "%s\n" llmbox-ok >"$HOME/llmbox-ran"' >"$llmbox"
  "$csecret" encrypt-file "$startup"
  "$csecret" encrypt-file "$llmbox"
  rm "$startup" "$llmbox"

  run_workspace_job auth/codex-llmbox-init
  [ "$(cat "$HOME/llmbox-ran")" = llmbox-ok ]
  [ "$(mode_of "$llmbox")" = 644 ]
  [ ! -e "$startup" ]
  [ ! -e "$marker" ]

  rm "$HOME/llmbox-ran" "$llmbox.gpg"
  run_workspace_job init/extra-init
  [ "$(cat "$marker")" = startup-ok ]
  [ "$(mode_of "$startup")" = 644 ]
  [ ! -e "$HOME/llmbox-ran" ]
}

@test "Workspace does not run or retain a stale script when decryption fails" {
  require_workspace_job_tools
  write_startup
  fixture_gpg --store --output "$startup.gpg" "$startup"
  run run_workspace_job init/extra-init
  [ "$status" -ne 0 ]
  [ ! -e "$startup" ]
  [ ! -e "$marker" ]
}

@test "Workspace backs up hosts and appends new entries on a separate line" {
  require_workspace_job_tools
  printf '0.0.0.0 new.example\n' >"$entries"
  "$csecret" encrypt-file "$entries"
  rm "$entries"
  printf '127.0.0.1 localhost\n192.0.2.10 runtime.example' >"$hosts"
  cp "$hosts" "$hosts.original"
  ln "$hosts" "$hosts.link"
  run_workspace_job init/hosts-init
  [ "$hosts" -ef "$hosts.link" ]
  cmp "$hosts" <(printf '127.0.0.1 localhost\n192.0.2.10 runtime.example\n0.0.0.0 new.example\n')
  cmp "$hosts.bk" "$hosts.original"
  [ "$(mode_of "$hosts.bk")" = 600 ]
  [ "$(mode_of "$entries")" = 600 ]
}

@test "Workspace cannot append to hosts if the backup fails" {
  require_workspace_job_tools
  printf '127.0.0.1 localhost\n' >"$hosts"
  printf '0.0.0.0 new.example\n' >"$entries"
  "$csecret" encrypt-file "$entries"
  mkdir "$hosts.bk"
  run run_workspace_job init/hosts-init
  [ "$status" -ne 0 ]
  cmp "$hosts" <(printf '127.0.0.1 localhost\n')
}

@test "Workspace leaves hosts and its backup untouched if decryption fails" {
  require_workspace_job_tools
  printf '127.0.0.1 localhost\n' >"$hosts"
  printf '0.0.0.0 new.example\n' >"$entries"
  "$csecret" encrypt-file "$entries"
  truncate_ciphertext "$entries.gpg"
  run run_workspace_job init/hosts-init
  [ "$status" -ne 0 ]
  cmp "$hosts" <(printf '127.0.0.1 localhost\n')
  [ ! -e "$hosts.bk" ]
  [ ! -e "$entries" ]
}

@test "Workspace claude-login updates only the OAuth token and preserves settings on failure" {
  require_workspace_job_tools
  local settings="$HOME/.claude/settings.json" log="$BATS_TEST_TMPDIR/s6.claude-login.log"
  mkdir -p "$jobs/auth/claude-login" "$HOME/.claude"
  sed "s|/opt/csecret/csecret.sh|$workspace_csecret|" \
    "$s6_dir/auth/claude-login/run.sh" >"$jobs/auth/claude-login/run.sh"
  printf '%s\n' '{"effortLevel":"high","env":{"DISABLE_TELEMETRY":"1","CLAUDE_CODE_OAUTH_TOKEN":"old-token"}}' >"$settings"

  jq '.claude_code_oauth_token = "fixture-token\n"' "$plaintext" >"$plaintext.updated"
  mv "$plaintext.updated" "$plaintext"
  "$csecret" encrypt-file "$plaintext"
  run_workspace_job auth/claude-login
  [ "$(mode_of "$settings")" = 600 ]
  jq -e '. == {effortLevel:"high",env:{DISABLE_TELEMETRY:"1",CLAUDE_CODE_OAUTH_TOKEN:"fixture-token\n"}}' "$settings" >/dev/null
  [ ! -s "$log" ]

  cp "$settings" "$settings.expected"
  jq 'del(.claude_code_oauth_token)' "$plaintext" >"$plaintext.updated"
  mv "$plaintext.updated" "$plaintext"
  "$csecret" encrypt-file "$plaintext"
  run run_workspace_job auth/claude-login
  [ "$status" -ne 0 ]
  cmp "$settings" "$settings.expected"
  [[ $(<"$log") != *fixture-token* ]]
}

@test "Workspace antigravity-login replaces the OAuth file and keeps it on failure" {
  require_workspace_job_tools
  local source="$jobs/auth/antigravity-login/antigravity-oauth-token"
  local target="$HOME/.gemini/antigravity-cli/antigravity-oauth-token"
  local log="$BATS_TEST_TMPDIR/s6.antigravity-login.log"
  mkdir -p "${source%/*}" "${target%/*}"
  printf '%s' '{"token":{"refresh_token":"fixture-token"}}' >"$source"
  cp "$source" "$target.expected"
  "$csecret" encrypt-file "$source"
  rm "$source"
  printf '%s' old-token >"$target"

  run_workspace_job auth/antigravity-login
  cmp "$target" "$target.expected"
  [ "$(mode_of "$target")" = 600 ]
  [ ! -e "$source" ]
  [ ! -s "$log" ]

  truncate_ciphertext "$source.gpg"
  run run_workspace_job auth/antigravity-login
  [ "$status" -ne 0 ]
  cmp "$target" "$target.expected"
  [[ $(<"$log") != *fixture-token* ]]
}

@test "Workspace gh-login validates the token and reports auth failure" {
  require_workspace_job_tools
  local gh="$BATS_TEST_TMPDIR/gh" log="$BATS_TEST_TMPDIR/s6.gh-login.log" token
  export GH_TEST_CALL="$BATS_TEST_TMPDIR/gh-called"
  mkdir -p "$jobs/auth/gh-login"
  sed -e "s|/opt/csecret/csecret.sh|$workspace_csecret|" \
    -e "s|/usr/local/store/gh/bin/gh|$gh|" \
    "$s6_dir/auth/gh-login/run.sh" >"$jobs/auth/gh-login/run.sh"
  cat >"$gh" <<'EOF'
#!/usr/bin/env bash
set -eu
[[ "$*" == 'auth login --hostname github.com --git-protocol ssh --skip-ssh-key --insecure-storage --with-token' ]]
[[ "$GH_PROMPT_DISABLED" == 1 && "$(cat)" == fixture-token ]]
touch "$GH_TEST_CALL"
exit "${GH_TEST_STATUS:-0}"
EOF
  chmod +x "$gh"

  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase","github_token_public_read":"fixture-token"}' >"$plaintext"
  "$csecret" encrypt-file "$plaintext"
  rm "$plaintext"
  run_workspace_job auth/gh-login
  [ -e "$GH_TEST_CALL" ]

  rm "$GH_TEST_CALL"
  GH_TEST_STATUS=42 run -42 run_workspace_job auth/gh-login
  [ -e "$GH_TEST_CALL" ]

  rm "$GH_TEST_CALL"
  for token in 'null' '""' '"fixture-token\n"' '"fixture-token\u0000"'; do
    printf '{"codespace_workspace_key":"fixture-passphrase","github_token_public_read":%s}\n' "$token" >"$plaintext"
    "$csecret" encrypt-file "$plaintext"
    rm "$plaintext"
    : >"$log"
    run -1 run_workspace_job auth/gh-login
    [ ! -e "$GH_TEST_CALL" ]
    grep -Fq 'unable to load a non-blank, single-line GitHub token' "$log"
    run ! grep -Fq 'fixture-token' "$log"
  done
}

write_colab_stub() {
  local stub="$1"
  mkdir -p "$stub/colab_cli"
  : >"$stub/colab_cli/__init__.py"
  cat >"$stub/colab_cli/auth.py" <<'EOF'
KEYRING_SERVICE_NAME = "google-colab-cli"
KEYRING_USERNAME = "oauth_token"
EOF
  cat >"$stub/colab_cli/oauth_config.json" <<'EOF'
{"installed":{"client_id":"fixture-client-id","client_secret":"fixture-client-secret","token_uri":"https://oauth2.googleapis.com/token"}}
EOF
  cat >"$stub/keyring.py" <<'EOF'
import json, os
from pathlib import Path

class _Backend:
    @property
    def file_path(self):
        return str(Path(os.environ["HOME"]) / ".local/share/python_keyring/keyring_pass.cfg")

def get_keyring():
    return _Backend()

def get_password(service, username):
    path = Path(get_keyring().file_path)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8")).get(f"{service}:{username}")

def set_password(service, username, password):
    path = Path(get_keyring().file_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    data[f"{service}:{username}"] = password
    path.write_text(json.dumps(data), encoding="utf-8")
EOF
}

@test "Workspace colab-login seeds, preserves, rotates, and rejects invalid refresh tokens" {
  require_workspace_job_tools
  local stub="$BATS_TEST_TMPDIR/colab-stub"
  local keyring_file="$HOME/.local/share/python_keyring/keyring_pass.cfg"
  local log="$BATS_TEST_TMPDIR/s6.colab-login.log"
  local colab_python
  colab_python="$(command -v python3)"
  cp "$s6_dir/auth/colab-login/seed.py" "$jobs/auth/colab-login/seed.py"
  write_colab_stub "$stub"

  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase","colab_refresh_token":"refresh-token-1"}' >"$plaintext"
  "$csecret" encrypt-file "$plaintext"
  rm "$plaintext"

  PYTHONPATH="$stub" run_workspace_job auth/colab-login
  [ "$(mode_of "$keyring_file")" = 600 ]
  [ ! -s "$log" ]
  jq -e '."google-colab-cli:oauth_token" | fromjson | . == {
    client_id: "fixture-client-id",
    client_secret: "fixture-client-secret",
    token_uri: "https://oauth2.googleapis.com/token",
    refresh_token: "refresh-token-1"
  }' "$keyring_file" >/dev/null

  # Preserve a cached access token on restart when the refresh token is unchanged.
  jq --arg token '{"client_id":"fixture-client-id","client_secret":"fixture-client-secret","token_uri":"https://oauth2.googleapis.com/token","refresh_token":"refresh-token-1","token":"cached-access"}' \
    '."google-colab-cli:oauth_token" = $token' "$keyring_file" >"$keyring_file.tmp"
  mv "$keyring_file.tmp" "$keyring_file"
  chmod 0644 "$keyring_file"
  PYTHONPATH="$stub" run_workspace_job auth/colab-login
  [ "$(mode_of "$keyring_file")" = 600 ]
  jq -e '."google-colab-cli:oauth_token" | fromjson | .token == "cached-access"' "$keyring_file" >/dev/null

  # Rotate when csecret provides a new refresh token.
  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase","colab_refresh_token":"refresh-token-2"}' >"$plaintext"
  "$csecret" encrypt-file "$plaintext"
  rm "$plaintext"
  PYTHONPATH="$stub" run_workspace_job auth/colab-login
  jq -e '."google-colab-cli:oauth_token" | fromjson | .refresh_token == "refresh-token-2" and (has("token") | not)' "$keyring_file" >/dev/null

  # Reject whitespace or missing tokens without overwriting the keyring or logging secrets.
  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase","colab_refresh_token":"bad-secret\n"}' >"$plaintext"
  "$csecret" encrypt-file "$plaintext"
  rm "$plaintext"
  PYTHONPATH="$stub" run run_workspace_job auth/colab-login
  [ "$status" -ne 0 ]
  run ! grep -q "bad-secret" "$log"
  jq -e '."google-colab-cli:oauth_token" | fromjson | .refresh_token == "refresh-token-2"' "$keyring_file" >/dev/null

  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase"}' >"$plaintext"
  "$csecret" encrypt-file "$plaintext"
  rm "$plaintext"
  PYTHONPATH="$stub" run run_workspace_job auth/colab-login
  [ "$status" -ne 0 ]
  jq -e '."google-colab-cli:oauth_token" | fromjson | .refresh_token == "refresh-token-2"' "$keyring_file" >/dev/null
}

@test "macOS colab-login seeds the file keyring from csecret and refuses macOS Keychain" {
  local stub="$BATS_TEST_TMPDIR/macos-colab-stub"
  local keyring_file="$HOME/.local/share/python_keyring/keyring_pass.cfg"
  local colab_python="$HOME/.local/opt/uv/tools/google-colab-cli/bin/python"
  local seed_dst="$repo/remote/workspace/rootfs/etc/s6/s6-rc.d/auth/colab-login/seed.py"
  local maintenance="$repo/macos/maintenance/colab-login.sh"

  mkdir -p "$(dirname "$seed_dst")" "$(dirname "$maintenance")" "$(dirname "$colab_python")"
  cp "$s6_dir/auth/colab-login/seed.py" "$seed_dst"
  cp "$BATS_TEST_DIRNAME/../maintenance/colab-login.sh" "$maintenance"
  chmod +x "$maintenance"
  write_colab_stub "$stub"
  cat >"$colab_python" <<EOF
#!/usr/bin/env bash
exec env PYTHONPATH="$stub" "$(command -v python3)" "\$@"
EOF
  chmod +x "$colab_python"

  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase","colab_refresh_token":"macos-refresh-1"}' >"$plaintext"
  "$csecret" encrypt-file "$plaintext"
  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase"}' >"$plaintext"

  run "$maintenance"
  [ "$status" -ne 0 ]
  [ ! -e "$keyring_file" ]

  mkdir -p "$HOME/.config/python_keyring"
  cp "$BATS_TEST_DIRNAME/../../remote/workspace/rootfs/home/x/.config/python_keyring/keyringrc.cfg" \
    "$HOME/.config/python_keyring/keyringrc.cfg"

  "$maintenance"
  [ "$(mode_of "$keyring_file")" = 600 ]
  jq -e '."google-colab-cli:oauth_token" | fromjson | .refresh_token == "macos-refresh-1"' "$keyring_file" >/dev/null

  # Verify seed.py refuses macOS Keychain before touching any password API.
  rm "$stub/keyring.py"
  mkdir -p "$stub/keyring/backends"
  : >"$stub/keyring/backends/__init__.py"
  printf 'class Keyring:\n    pass\n' >"$stub/keyring/backends/macOS.py"
  printf 'from keyring.backends.macOS import Keyring\nget_keyring = Keyring\n' >"$stub/keyring/__init__.py"
  run "$maintenance"
  [ "$status" -ne 0 ]
  [[ "$output" == *"refusing to use macOS Keychain"* ]]
}

@test "macOS gh-login authenticates with --insecure-storage from csecret" {
  local gh="$HOME/.local/bin/gh"
  local maintenance="$repo/macos/maintenance/gh-login.sh"
  export MACOS_GH_TEST_CALL="$BATS_TEST_TMPDIR/macos-gh-called"

  mkdir -p "$(dirname "$gh")" "$(dirname "$maintenance")"
  cp "$BATS_TEST_DIRNAME/../maintenance/gh-login.sh" "$maintenance"
  chmod +x "$maintenance"
  cat >"$gh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
[[ "$*" == "auth login --hostname github.com --git-protocol ssh --skip-ssh-key --insecure-storage --with-token" ]]
[[ "${GH_PROMPT_DISABLED:-}" == 1 ]]
cat >"$MACOS_GH_TEST_CALL"
EOF
  chmod +x "$gh"

  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase","github_token_public_read":"ghp_macos_fixture"}' >"$plaintext"
  "$csecret" encrypt-file "$plaintext"
  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase"}' >"$plaintext"

  "$maintenance"
  [ "$(cat "$MACOS_GH_TEST_CALL")" = ghp_macos_fixture ]

  rm "$MACOS_GH_TEST_CALL"
  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase","github_token_public_read":"bad\ntoken"}' >"$plaintext"
  "$csecret" encrypt-file "$plaintext"
  printf '%s\n' '{"codespace_workspace_key":"fixture-passphrase"}' >"$plaintext"
  run "$maintenance"
  [ "$status" -ne 0 ]
  [ ! -e "$MACOS_GH_TEST_CALL" ]
}

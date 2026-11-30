#!/usr/bin/env bats

setup_file() {
  bats_require_minimum_version 1.5.0
}

setup() {
  MACOS_DIR="$(cd "$BATS_TEST_DIRNAME/.." && pwd -P)"
  MACOS_HOME="$MACOS_DIR/rootfs/Users/x"
  WORKSPACE_HOME="$(cd "$MACOS_DIR/../container/workspace/rootfs/home/x" && pwd -P)"
  TEST_ROOT="$(mktemp -d)"
  HOME="$TEST_ROOT/home"
  TEST_EVENTS="$TEST_ROOT/events"
  export HOME TEST_EVENTS TEST_ROOT
  mkdir -p "$HOME" "$TEST_ROOT/bin"

  cat >"$TEST_ROOT/bin/launchctl" <<'EOF'
#!/usr/bin/env bash
printf 'launchctl %s\n' "$*" >>"$TEST_EVENTS"
case "$1" in
  bootout)
    rm -f "$TEST_ROOT/launchctl-loaded" "$HOME/.local/share/atuin/atuin.sock"
    ;;
  bootstrap)
    touch "$TEST_ROOT/launchctl-loaded"
    mkdir -p "$HOME/.local/share/atuin"
    python3 - "$HOME/.local/share/atuin/atuin.sock" <<'PY'
import socket
import sys

server = socket.socket(socket.AF_UNIX)
server.bind(sys.argv[1])
server.close()
PY
    ;;
  print)
    [[ -f "$TEST_ROOT/launchctl-loaded" ]]
    ;;
esac
EOF
  chmod +x "$TEST_ROOT/bin/"*
  PATH="$TEST_ROOT/bin:$PATH"
  export PATH
}

teardown() {
  rm -rf "$TEST_ROOT"
}

file_mode() {
  if [[ "$(uname -s)" == Darwin ]]; then
    /usr/bin/stat -L -f "%Lp" "$1"
  else
    stat -L -c "%a" "$1"
  fi
}

@test "home configuration overwrites declared configs and leaves Go user state" {
  local relative_path
  local workspace_configs=(.bazelrc .npmrc)
  for relative_path in "${workspace_configs[@]}"; do
    mkdir -p "$(dirname "$HOME/$relative_path")"
    printf 'fixture-token\n' >"$HOME/$relative_path"
  done
  local go_env="$HOME/Library/Application Support/go/env"
  mkdir -p "$(dirname "$go_env")"
  printf 'GOTOOLCHAIN=local\n' >"$go_env"
  cp "$go_env" "$TEST_ROOT/go-env.expected"

  local _
  for _ in 1 2; do
    run "$MACOS_DIR/maintenance/home-links.sh"
    [ "$status" -eq 0 ]
    [[ "$output" != *fixture-token* ]]
    for relative_path in "${workspace_configs[@]}"; do
      cmp "$HOME/$relative_path" "$WORKSPACE_HOME/$relative_path"
    done
    [ -L "$HOME/.bazelrc" ]
    [ ! -L "$HOME/.npmrc" ]
    [ ! "$HOME/.npmrc" -ef "$WORKSPACE_HOME/.npmrc" ]
    [ "$(file_mode "$HOME/.npmrc")" = 600 ]
    cmp "$go_env" "$TEST_ROOT/go-env.expected"
  done
}

@test "home configuration replaces symlink and directory targets" {
  local relative_path config target source
  printf 'fixture-token\n' >"$TEST_ROOT/config.target"
  for relative_path in .bazelrc .npmrc; do
    config="$HOME/$relative_path"
    source="$WORKSPACE_HOME/$relative_path"
    mkdir -p "$(dirname "$config")"
    for target in "$TEST_ROOT/config.target" "$TEST_ROOT/missing"; do
      rm -rf "$config"
      ln -s "$target" "$config"
      run "$MACOS_DIR/maintenance/home-links.sh"
      [ "$status" -eq 0 ]
      [[ "$output" != *fixture-token* ]]
      cmp "$config" "$source"
      [ "$(<"$TEST_ROOT/config.target")" = fixture-token ]
      [ ! -e "$TEST_ROOT/missing" ]
    done
    rm -rf "$config"
    mkdir "$config"
    touch "$config/stale"
    run "$MACOS_DIR/maintenance/home-links.sh"
    [ "$status" -eq 0 ]
    [ ! -d "$config" ]
    cmp "$config" "$source"
  done
}

@test "T3 links converge without managing private runtime state" {
  local config relative_path
  mkdir -p "$HOME/.t3/userdata/secrets" "$HOME/.t3/caches"
  local private_paths=(
    .t3/userdata/desktop-settings.json
    .t3/userdata/connection-catalog.json
    .t3/userdata/statev2.sqlite
    .t3/userdata/secrets/server-signing-key.bin
    .t3/caches/codex.json
  )
  for relative_path in "${private_paths[@]}"; do
    printf 'fixture-private-state\n' >"$HOME/$relative_path"
  done
  for config in settings client-settings keybindings; do
    mkdir "$HOME/.t3/userdata/$config.json"
    touch "$HOME/.t3/userdata/$config.json/stale"
  done

  local _
  for _ in 1 2; do
    run "$MACOS_DIR/maintenance/home-links.sh"
    [ "$status" -eq 0 ]
    [[ "$output" != *fixture-private-state* ]]
    for config in settings keybindings; do
      [ -L "$HOME/.t3/userdata/$config.json" ]
      [ "$HOME/.t3/userdata/$config.json" -ef "$MACOS_HOME/.t3/userdata/$config.json" ]
      [ "$(file_mode "$HOME/.t3/userdata/$config.json")" = 600 ]
    done
    [ ! -L "$HOME/.t3/userdata/client-settings.json" ]
    [ ! "$HOME/.t3/userdata/client-settings.json" -ef "$MACOS_HOME/.t3/userdata/client-settings.json" ]
    cmp "$HOME/.t3/userdata/client-settings.json" "$MACOS_HOME/.t3/userdata/client-settings.json"
    [ "$(file_mode "$HOME/.t3/userdata/client-settings.json")" = 600 ]
    for relative_path in "${private_paths[@]}"; do
      [ ! -L "$HOME/$relative_path" ]
      [ "$(<"$HOME/$relative_path")" = fixture-private-state ]
    done
  done
}

@test "T3 configuration leaves existing Codex profile homes and credentials untouched" {
  mkdir -p "$HOME/.codex/skills" "$HOME/.t3/codex/sessions" \
    "$HOME/.codex-profile-llmbox/sessions"
  printf 'model_provider = "llmbox"\n' >"$HOME/.codex/llmbox.config.toml"
  printf 'fixture-token\n' >"$HOME/.codex/llmbox.auth.json"
  printf 'old-session\n' >"$HOME/.t3/codex/sessions/keep"
  printf 'profile-session\n' >"$HOME/.codex-profile-llmbox/sessions/keep"
  local path
  for path in config.toml AGENTS.md skills; do
    mkdir "$HOME/.codex-profile-llmbox/$path"
    touch "$HOME/.codex-profile-llmbox/$path/stale"
  done

  local _
  for _ in 1 2; do
    run "$MACOS_DIR/maintenance/home-links.sh"
    [ "$status" -eq 0 ]
    [[ "$output" != *fixture-token* ]]
    for path in config.toml AGENTS.md skills; do
      [ ! -L "$HOME/.codex-profile-llmbox/$path" ]
      [ -f "$HOME/.codex-profile-llmbox/$path/stale" ]
    done
    [ ! -e "$HOME/.codex-profile-llmbox/llmbox.auth.json" ]
    [ ! -e "$HOME/.codex-profile-llmbox/auth.json" ]
    [ "$(<"$HOME/.codex/llmbox.auth.json")" = fixture-token ]
    [ "$(<"$HOME/.t3/codex/sessions/keep")" = old-session ]
    [ "$(<"$HOME/.codex-profile-llmbox/sessions/keep")" = profile-session ]
  done
}

@test "T3 client device state cannot write back to the source" {
  cp "$MACOS_HOME/.t3/userdata/client-settings.json" "$TEST_ROOT/client.expected"
  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]
  printf '{"onboardingCompletedAt":"fixture-date","voiceMicrophones":[{"deviceId":"fixture-device"}]}\n' \
    >"$HOME/.t3/userdata/client-settings.json"
  cmp "$MACOS_HOME/.t3/userdata/client-settings.json" "$TEST_ROOT/client.expected"

  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]
  cmp "$HOME/.t3/userdata/client-settings.json" "$TEST_ROOT/client.expected"
  [ ! -L "$HOME/.t3/userdata/client-settings.json" ]
}

@test "T3 configuration does not follow unrelated Codex profile home symlinks" {
  mkdir "$TEST_ROOT/profile-source"
  printf 'keep-source\n' >"$TEST_ROOT/profile-source/config.toml"
  local target
  for target in "$TEST_ROOT/profile-source" "$TEST_ROOT/missing"; do
    ln -s "$target" "$HOME/.codex-profile-llmbox"
    run "$MACOS_DIR/maintenance/home-links.sh"
    [ "$status" -eq 0 ]
    [ "$(readlink "$HOME/.codex-profile-llmbox")" = "$target" ]
    [ "$(<"$TEST_ROOT/profile-source/config.toml")" = keep-source ]
    [ -L "$HOME/.t3/userdata/settings.json" ]
    [ ! -e "$TEST_ROOT/missing" ]
    rm "$HOME/.codex-profile-llmbox"
  done
}

@test "Atuin daemon replaces its declaration without following an existing symlink" {
  local target="$HOME/Library/LaunchAgents/sh.atuin.daemon.plist"
  mkdir -p "$(dirname "$target")"
  printf 'keep-source\n' >"$TEST_ROOT/other.plist"
  ln -s "$TEST_ROOT/other.plist" "$target"
  printf 'keep-server\n' >"$HOME/Library/LaunchAgents/sh.atuin.server.plist"

  run "$MACOS_DIR/maintenance/atuin-daemon.sh"

  [ "$status" -eq 0 ]
  [ -L "$target" ]
  [ "$target" -ef "$MACOS_HOME/Library/LaunchAgents/sh.atuin.daemon.plist" ]
  [ "$(file_mode "$target")" = 600 ]
  [ "$(<"$TEST_ROOT/other.plist")" = keep-source ]
  [ "$(<"$HOME/Library/LaunchAgents/sh.atuin.server.plist")" = keep-server ]
}

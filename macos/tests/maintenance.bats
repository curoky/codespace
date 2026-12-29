#!/usr/bin/env bats

setup() {
  MACOS_DIR="$(cd "$BATS_TEST_DIRNAME/.." && pwd -P)"
  WORKSPACE_HOME="$(cd "$MACOS_DIR/../remote/workspace/rootfs/home/x" && pwd -P)"
  export HOME="$BATS_TEST_TMPDIR/home"
  mkdir -p "$HOME/.bazelrc" "$HOME/.codex/skills/manage-software"
}

@test "home links replace declared targets without following symlinks or overwriting user assets" {
  printf 'stale\n' >"$HOME/.bazelrc/stale"
  printf 'private-token\n' >"$BATS_TEST_TMPDIR/private"
  ln -s "$BATS_TEST_TMPDIR/private" "$HOME/.npmrc"
  printf 'user-skill\n' >"$HOME/.codex/skills/manage-software/keep"
  mkdir -p "$HOME/.ssh/codespace-client"
  printf 'local-identity\n' >"$HOME/.ssh/codespace-client/workspace_login_key_ed25519"
  cp "$WORKSPACE_HOME/.npmrc" "$BATS_TEST_TMPDIR/source"

  local _
  for _ in 1 2; do
    run "$MACOS_DIR/maintenance/home-links.sh"
    [ "$status" -eq 0 ]
    [[ "$output" != *private-token* ]]
    [ "$HOME/.bazelrc" -ef "$WORKSPACE_HOME/.bazelrc" ]
    [ "$HOME/.ssh/config" -ef "$MACOS_DIR/home/.ssh/config" ]
    [ "$HOME/.ssh/codespace-client/known_hosts" -ef "$WORKSPACE_HOME/.ssh/known_hosts" ]
    [ ! -L "$HOME/.ssh/codespace-client/workspace_login_key_ed25519" ]
    [ "$(<"$HOME/.ssh/codespace-client/workspace_login_key_ed25519")" = local-identity ]
    [ ! -e "$HOME/.local/bin/csecret" ]
    [ ! -L "$HOME/.local/bin/csecret" ]
    [ ! -e "$HOME/.local/bin/secret.json" ]
    [ ! -L "$HOME/.local/bin/secret.json" ]
    [ ! -L "$HOME/.npmrc" ]
    cmp "$HOME/.npmrc" "$BATS_TEST_TMPDIR/source"
    [ "$(<"$BATS_TEST_TMPDIR/private")" = private-token ]
    [ "$(<"$HOME/.codex/skills/manage-software/keep")" = user-skill ]
    if [[ "$OSTYPE" == darwin* ]]; then
      [ "$(stat -f %Lp "$HOME/.npmrc")" = 600 ]
    else
      [ "$(stat -c %a "$HOME/.npmrc")" = 600 ]
    fi
    printf 'local-edit\n' >"$HOME/.npmrc"
    cmp "$WORKSPACE_HOME/.npmrc" "$BATS_TEST_TMPDIR/source"
  done
}

@test "home links install Atuin config without creating or migrating client state" {
  local old_dir="$HOME/.config/atuin"

  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]
  [ "$HOME/.atuin/config.toml" -ef "$WORKSPACE_HOME/.atuin/config.toml" ]
  [ ! -e "$old_dir" ]
  [ ! -e "$HOME/.atuin/data" ]
  mkdir -p "$old_dir"
  printf 'local-key\n' >"$old_dir/key"

  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]
  [ "$(<"$old_dir/key")" = local-key ]
  [ ! -e "$HOME/.atuin/data" ]
}

@test "Kerberos profile uses a private cache directory before the first ticket is issued" {
  local profile="$HOME/Library/Preferences/edu.mit.Kerberos" cache="$HOME/.local/state/krb5"
  mkdir -p "$HOME/Library/Preferences"
  printf 'old profile\n' >"$BATS_TEST_TMPDIR/old-profile"
  ln -s "$BATS_TEST_TMPDIR/old-profile" "$profile"

  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]
  [ ! -L "$profile" ]
  [ "$(<"$BATS_TEST_TMPDIR/old-profile")" = 'old profile' ]
  grep -Fx "default_cc_name = FILE:$cache/krb5_ccache" "$profile"
  grep -Fx "default_ccache_name = FILE:$cache/krb5_ccache" "$profile"
  [ -d "$cache" ]
  [ ! -e "$cache/krb5_ccache" ]
  printf 'fixture ticket\n' >"$cache/krb5_ccache"
  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]
  [ "$(<"$cache/krb5_ccache")" = 'fixture ticket' ]
}

@test "Atuin login reads credentials from the fixed checkout without a Home launcher" {
  local cli="$HOME/workspace/codespace/tools/csecret/csecret.sh"
  mkdir -p "$(dirname "$cli")"
  # shellcheck disable=SC2016 # Arguments belong to the fixture executable.
  printf '%s\n' '#!/bin/sh' '[ "$1" = get ] || exit 1' 'case "$2" in' \
    '  atuin_username) printf fixture-user ;;' \
    '  atuin_password) printf fixture-password ;;' \
    '  atuin_encryption_key) printf fixture-key ;;' \
    '  *) exit 1 ;;' 'esac' >"$cli"
  chmod 700 "$cli"

  # shellcheck disable=SC2329 # Invoked by the maintenance script.
  atuin() {
    [[ "$*" == 'login --username fixture-user' &&
      "$ATUIN_PASSWORD" == fixture-password && "$ATUIN_ENCRYPTION_KEY" == fixture-key ]]
  }
  export -f atuin

  run "$MACOS_DIR/maintenance/atuin-login.sh"
  [ "$status" -eq 0 ]
}

@test "T3's dedicated Codex home keeps local state and links the shared rules and skills" {
  local profile="$HOME/.codex-profile-llmbox"

  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]
  [[ $(<"$HOME/.t3/userdata/settings.json") == *'"homePath": "~/.codex-profile-llmbox"'* ]]
  [ "$profile/AGENTS.md" -ef "$MACOS_DIR/home/.codex/AGENTS.md" ]
  [ -L "$profile/config.toml" ]
  [ ! -e "$profile/config.toml" ]
  [ ! -e "$HOME/.codex/llmbox.auth.json" ]
  printf 'local-config\n' >"$HOME/.codex/llmbox.config.toml"
  mkdir -p "$profile/sessions"
  printf 'local-session\n' >"$profile/sessions/keep"

  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]
  [ "$profile/config.toml" -ef "$HOME/.codex/llmbox.config.toml" ]
  [ "$(<"$profile/config.toml")" = local-config ]
  [ "$(<"$profile/sessions/keep")" = local-session ]
  for skill in git-commit-message project-setup refactor rewrite-git-history write-agents-md; do
    [ "$profile/skills/$skill/SKILL.md" -ef "$WORKSPACE_HOME/.codex/skills/$skill/SKILL.md" ]
  done
}

@test "Control startup reports a running rootless Machine without switching it" {
  # shellcheck disable=SC2329 # Invoked by the maintenance script.
  podman() {
    case "$1 $2" in
      "machine list") printf '[{"Name":"podman-machine-default","Default":true}]\n' ;;
      "machine inspect") printf 'false running\n' ;;
      *) printf '%s\n' "$*" >>"$BATS_TEST_TMPDIR/unexpected" && return 35 ;;
    esac
  }
  export -f podman
  run "$MACOS_DIR/maintenance/start-podman.sh"
  [ "$status" -eq 1 ]
  [[ "$output" == *"false running"* ]]
  [ ! -e "$BATS_TEST_TMPDIR/unexpected" ]
}

@test "Kerberos profile installation reports an unexpected directory and preserves its contents" {
  local profile_dir="$HOME/Library/Preferences/edu.mit.Kerberos"
  mkdir -p "$profile_dir"
  printf 'keep\n' >"$profile_dir/keep"
  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -ne 0 ]
  [[ "$output" == *"expected a Kerberos profile file"* ]]
  [ "$(<"$profile_dir/keep")" = keep ]
}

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
  mkdir -p "$HOME/.ssh"
  printf 'local-identity\n' >"$HOME/.ssh/workspace_login_key_ed25519"
  cp "$WORKSPACE_HOME/.npmrc" "$BATS_TEST_TMPDIR/source"

  local _
  for _ in 1 2; do
    run "$MACOS_DIR/maintenance/home-links.sh"
    [ "$status" -eq 0 ]
    [[ "$output" != *private-token* ]]
    [ "$HOME/.bazelrc" -ef "$WORKSPACE_HOME/.bazelrc" ]
    [ "$HOME/.gemini/AGENTS.md" -ef "$MACOS_DIR/home/.codex/AGENTS.md" ]
    [ ! -e "$HOME/.gemini/config/AGENTS.md" ]
    [ "$HOME/.ssh/config" -ef "$MACOS_DIR/home/.ssh/config" ]
    [ -d "$HOME/.ssh/codespace" ]
    [ ! -e "$HOME/.ssh/codespace/workspaces" ]
    [ ! -e "$HOME/.ssh/codespace-client" ]
    [ ! -L "$HOME/.ssh/workspace_login_key_ed25519" ]
    [ "$(<"$HOME/.ssh/workspace_login_key_ed25519")" = local-identity ]
    [ ! -e "$HOME/.local/bin/csecret" ]
    [ ! -L "$HOME/.local/bin/csecret" ]
    [ ! -e "$HOME/.local/bin/secret.json" ]
    [ ! -L "$HOME/.local/bin/secret.json" ]
    [ ! -L "$HOME/.npmrc" ]
    cmp "$HOME/.npmrc" "$BATS_TEST_TMPDIR/source"
    [ "$(<"$BATS_TEST_TMPDIR/private")" = private-token ]
    [ "$(<"$HOME/.codex/skills/manage-software/keep")" = user-skill ]
    if [[ "$OSTYPE" == darwin* ]]; then
      [ "$(/usr/bin/stat -f %Lp "$HOME/.npmrc")" = 600 ]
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

@test "Kerberos profile shares the fixed FILE cache path with Control" {
  local profile="$HOME/Library/Preferences/edu.mit.Kerberos"
  mkdir -p "$HOME/Library/Preferences"
  printf 'old profile\n' >"$BATS_TEST_TMPDIR/old-profile"
  ln -s "$BATS_TEST_TMPDIR/old-profile" "$profile"

  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]
  [ "$profile" -ef "$MACOS_DIR/home/Library/Preferences/edu.mit.Kerberos" ]
  [ "$(<"$BATS_TEST_TMPDIR/old-profile")" = 'old profile' ]
  grep -Fx 'default_cc_name = FILE:/tmp/krb5_ccache' "$profile"
  grep -Fx 'default_ccache_name = FILE:/tmp/krb5_ccache' "$profile"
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
  for skill in choose-library colab-drive-sync compact-git-history git-commit-message github-deploy-key plan-data-refactor retime-git-history upgrade-toolchain use-github use-secrets write-agents-md; do
    [ "$profile/skills/$skill/SKILL.md" -ef "$WORKSPACE_HOME/.codex/skills/$skill/SKILL.md" ]
  done
}

@test "Claude Code links shared settings, rules, and skills without touching local state" {
  mkdir -p "$HOME/.claude/skills/synced"
  printf 'synced-manifest\n' >"$HOME/.claude/skills/synced/manifest.json"
  printf 'runtime-state\n' >"$HOME/.claude.json"

  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]
  [ -L "$HOME/.claude/settings.json" ]
  [ "$HOME/.claude/settings.json" -ef "$WORKSPACE_HOME/.claude/settings.json" ]
  [ -L "$HOME/.claude/CLAUDE.md" ]
  [ "$HOME/.claude/CLAUDE.md" -ef "$MACOS_DIR/home/.codex/AGENTS.md" ]
  [ "$(<"$HOME/.claude/skills/synced/manifest.json")" = synced-manifest ]
  [ "$(<"$HOME/.claude.json")" = runtime-state ]
  for skill in choose-library colab-drive-sync compact-git-history git-commit-message github-deploy-key plan-data-refactor retime-git-history upgrade-toolchain use-github use-secrets write-agents-md; do
    [ "$HOME/.claude/skills/$skill/SKILL.md" -ef "$WORKSPACE_HOME/.codex/skills/$skill/SKILL.md" ]
  done
}

@test "shared shell profile exposes csecret.sh on PATH for both Linux and macOS" {
  local app_sh="$MACOS_DIR/../remote/workspace/rootfs/etc/profile.d/app.sh"
  local darwin_path linux_path

  darwin_path="$(
    # shellcheck disable=SC2329 # Invoked when sourcing app.sh.
    uname() { printf 'Darwin\n'; }
    PATH=/usr/bin:/bin
    # shellcheck source-path=SCRIPTDIR source=../../remote/workspace/rootfs/etc/profile.d/app.sh
    source "$app_sh"
    printf '%s\n' "$PATH"
  )"
  [[ ":$darwin_path:" == *":$HOME/workspace/codespace/tools/csecret:"* ]]
  [[ ":$darwin_path:" != *":/opt/csecret:"* ]]

  linux_path="$(
    # shellcheck disable=SC2329 # Invoked when sourcing app.sh.
    uname() { printf 'Linux\n'; }
    PATH=/usr/bin:/bin
    # shellcheck source-path=SCRIPTDIR source=../../remote/workspace/rootfs/etc/profile.d/app.sh
    source "$app_sh"
    printf '%s\n' "$PATH"
  )"
  [[ ":$linux_path:" == *":/opt/csecret:"* ]]
  [[ ":$linux_path:" != *":$HOME/workspace/codespace/tools/csecret:"* ]]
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

@test "home links check reports differences without contents or writes" {
  run "$MACOS_DIR/maintenance/home-links.sh" --check
  [ "$status" -eq 0 ]
  [[ "$output" == *"MISSING  $HOME/.npmrc <- $WORKSPACE_HOME/.npmrc"* ]]
  [[ "$output" == *"REPLACED $HOME/.bazelrc <- $WORKSPACE_HOME/.bazelrc"* ]]
  [ ! -e "$HOME/.npmrc" ]
  [ ! -e "$HOME/.ssh" ]
  [ ! -e "$HOME/.codex-profile-llmbox" ]
  [ ! -L "$HOME/.bazelrc" ]

  "$MACOS_DIR/maintenance/home-links.sh"
  run "$MACOS_DIR/maintenance/home-links.sh" --check
  [ "$status" -eq 0 ]
  [ -z "$output" ]

  printf 'private-token\n' >"$HOME/.npmrc"
  rm "$HOME/.vimrc"
  ln -s "$BATS_TEST_TMPDIR/elsewhere" "$HOME/.vimrc"
  run "$MACOS_DIR/maintenance/home-links.sh" --check
  [ "$status" -eq 0 ]
  [ "${#lines[@]}" -eq 2 ]
  [[ "$output" == *"CHANGED  $HOME/.npmrc <- "* ]]
  [[ "$output" == *"LINK     $HOME/.vimrc <- "* ]]
  [[ "$output" != *private-token* ]]
  [ "$(<"$HOME/.npmrc")" = private-token ]
}

@test "home links check distinguishes copies from an older checkout" {
  local repo="$BATS_TEST_TMPDIR/repo"
  local workspace_home="$repo/remote/workspace/rootfs/home/x"
  mkdir -p "$repo/macos" "$(dirname "$workspace_home")"
  cp -R "$MACOS_DIR/home" "$MACOS_DIR/maintenance" "$repo/macos/"
  cp -R "$WORKSPACE_HOME" "$workspace_home"
  commit() {
    git -C "$repo" add --force "$workspace_home/.npmrc"
    git -C "$repo" -c user.name=fixture -c user.email=fixture@example.com \
      -c commit.gpgsign=false -c core.hooksPath=/dev/null commit --quiet -m fixture
  }
  git init --quiet "$repo"
  commit
  "$repo/macos/maintenance/home-links.sh"
  printf '# newer\n' >>"$workspace_home/.npmrc"
  commit

  run "$repo/macos/maintenance/home-links.sh" --check
  [ "$status" -eq 0 ]
  [ "${#lines[@]}" -eq 1 ]
  [[ "$output" == "OUTDATED $HOME/.npmrc <- "* ]]
}

@test "app preferences check compares declared keys without values or imports" {
  # shellcheck disable=SC2329 # Invoked by the maintenance script.
  defaults() {
    [[ "$1" == export ]] || return 1
    if [[ "$2" == com.colliderli.iina ]]; then
      python3 - "$PREFERENCES_DIR/$2.plist" <<'PY'
import plistlib
import sys

with open(sys.argv[1], "rb") as file:
    values = plistlib.load(file)
changed, missing, *_ = values
values[changed] = "private-value"
del values[missing]
values["undeclared"] = "private-value"
plistlib.dump(values, sys.stdout.buffer)
PY
    else
      cat "$PREFERENCES_DIR/$2.plist"
    fi
  }
  export -f defaults
  export PREFERENCES_DIR="$MACOS_DIR/home/Library/Preferences"

  run "$MACOS_DIR/maintenance/app-preferences.sh" --check
  [ "$status" -eq 0 ]
  [ "${#lines[@]}" -eq 2 ]
  [[ "${lines[0]}" == "CHANGED  com.colliderli.iina "* ]]
  [[ "${lines[1]}" == "MISSING  com.colliderli.iina "* ]]
  [[ "$output" != *private-value* && "$output" != *undeclared* ]]
}

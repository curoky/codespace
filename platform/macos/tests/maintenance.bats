#!/usr/bin/env bats

# shellcheck disable=SC2016 # Tests match literal runtime expansion in zshrc.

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

  cat >"$TEST_ROOT/bin/swift" <<'EOF'
#!/usr/bin/env bash
printf 'swift %s\n' "$*" >>"$TEST_EVENTS"
EOF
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

@test "maintenance operations are standalone executable scripts" {
  local script
  for script in \
    antigravity \
    atuin-daemon \
    atuin-login \
    binman \
    default-apps \
    go \
    home-links \
    homebrew \
    java-runtime \
    java-tools \
    llvm \
    node-runtime \
    node-tools \
    python-tools \
    rust \
    uv; do
    [ -x "$MACOS_DIR/maintenance/$script.sh" ]
  done

  run grep -R -nE '(^|[[:space:]])source[[:space:]].*maintenance/' \
    "$MACOS_DIR/maintenance"
  [ "$status" -eq 1 ]
}

@test "home links converge independently" {
  mkdir -p \
    "$HOME/.codex/skills/manage-software" \
    "$HOME/.trae-cn/skills/manage-software"
  touch \
    "$HOME/.codex/skills/manage-software/stale" \
    "$HOME/.trae-cn/skills/manage-software/stale"

  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]

  local relative_path
  for relative_path in \
    .gitconfig \
    .gitignore_global \
    .bazelrc \
    .config/zsh/aliases.zsh \
    .config/zsh/functions.zsh \
    .config/zsh/git.zsh \
    .config/atuin/config.toml \
    .config/bat/config \
    .config/ruff/ruff.toml \
    .config/mypy/config \
    .config/nixpkgs/config.nix \
    .config/starship.toml \
    .config/tmux/tmux.conf \
    .local/bin/eza-wrapper \
    .vimrc; do
    [ -L "$HOME/$relative_path" ]
    [ "$HOME/$relative_path" -ef "$WORKSPACE_HOME/$relative_path" ]
  done

  for relative_path in \
    .config/git/user.gitconfig \
    .config/nix/nix.conf \
    .config/uv/uv.toml \
    Library/Preferences/edu.mit.Kerberos \
    .ssh/config \
    .ssh/codespace/config \
    .ssh/codespace/known_hosts/codespace \
    .zshrc \
    .codex/AGENTS.md \
    .warp/settings.toml; do
    [ -L "$HOME/$relative_path" ]
    [ "$HOME/$relative_path" -ef "$MACOS_HOME/$relative_path" ]
  done

  [ -L "$HOME/.gemini/config/AGENTS.md" ]
  [ "$HOME/.gemini/config/AGENTS.md" -ef "$MACOS_HOME/.codex/AGENTS.md" ]
  [ "$HOME/.ssh/codespace/workspace_login_key_ed25519" -ef \
    "$WORKSPACE_HOME/.ssh/workspace_login_key_ed25519" ]
  [ ! -e "$HOME/.codex/skills/manage-software" ]
  [ ! -e "$HOME/.trae-cn/skills/manage-software" ]

  for relative_path in \
    .trae/sandbox.json \
    .trae/traecli.toml \
    .trae-cn/sandbox.json \
    .trae-cn/traecli.toml; do
    [ ! -L "$HOME/$relative_path" ]
    cmp "$HOME/$relative_path" "$WORKSPACE_HOME/$relative_path"
  done

  [ "$(file_mode "$HOME/.ssh/codespace")" = 700 ]
  [ -f "$HOME/.npmrc" ]
  [ ! -L "$HOME/.npmrc" ]
  [ ! "$HOME/.npmrc" -ef "$WORKSPACE_HOME/.npmrc" ]
  cmp "$HOME/.npmrc" "$WORKSPACE_HOME/.npmrc"
  [ "$(file_mode "$HOME/.npmrc")" = 600 ]
  for relative_path in .gemini/antigravity-cli/settings.json .gemini/config/config.json; do
    [ -f "$HOME/$relative_path" ]
    [ ! -L "$HOME/$relative_path" ]
    [ ! "$HOME/$relative_path" -ef "$WORKSPACE_HOME/$relative_path" ]
    cmp "$HOME/$relative_path" "$WORKSPACE_HOME/$relative_path"
    [ "$(file_mode "$HOME/$relative_path")" = 600 ]
  done
  [ ! -e "$HOME/Library/Application Support/go/env" ]
  [ ! -L "$HOME/Library/Application Support/go/env" ]
  [ "$(file_mode "$WORKSPACE_HOME/.local/bin/eza-wrapper")" = 755 ]
  [ ! -e "$HOME/.local/bin/csecret" ]
  [ ! -L "$HOME/.local/bin/csecret" ]
  [ ! -e "$HOME/.local/opt/csecret" ]
  [ ! -e "$HOME/.config/csecret/key" ]
  [ -L "$HOME/.config/codespace/app.sh" ]
  [ "$HOME/.config/codespace/app.sh" -ef "$WORKSPACE_HOME/../../etc/profile.d/app.sh" ]
  [ "$(file_mode "$HOME/.config/codespace/app.sh")" = 644 ]
}

@test "home configuration preserves npm credentials and Go user state" {
  printf 'prefix=${HOME}/custom\n//registry.example.invalid/:_authToken=fixture-token\n' >"$HOME/.npmrc"
  chmod 0600 "$HOME/.npmrc"
  cp "$HOME/.npmrc" "$TEST_ROOT/npmrc.expected"
  local go_env="$HOME/Library/Application Support/go/env"
  mkdir -p "$(dirname "$go_env")"
  printf 'GOTOOLCHAIN=local\n' >"$go_env"
  cp "$go_env" "$TEST_ROOT/go-env.expected"

  local _
  for _ in 1 2; do
    run "$MACOS_DIR/maintenance/home-links.sh"
    [ "$status" -eq 0 ]
    [[ "$output" != *fixture-token* ]]
    [ ! -L "$HOME/.npmrc" ]
    cmp "$HOME/.npmrc" "$TEST_ROOT/npmrc.expected"
    cmp "$go_env" "$TEST_ROOT/go-env.expected"
  done
}

@test "home configuration rejects linked or non-file npm user config" {
  cp "$WORKSPACE_HOME/.npmrc" "$TEST_ROOT/npmrc.target"
  local target
  for target in "$TEST_ROOT/npmrc.target" "$TEST_ROOT/missing"; do
    ln -s "$target" "$HOME/.npmrc"
    run "$MACOS_DIR/maintenance/home-links.sh"
    [ "$status" -ne 0 ]
    [[ "$output" == *'user config must be an independent regular file'* ]]
    [[ "$output" == *"$HOME/.npmrc"* ]]
    [ -L "$HOME/.npmrc" ]
    cmp "$TEST_ROOT/npmrc.target" "$WORKSPACE_HOME/.npmrc"
    rm "$HOME/.npmrc"
  done
  mkdir "$HOME/.npmrc"
  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -ne 0 ]
  [ -d "$HOME/.npmrc" ]
}

@test "home configuration preserves Antigravity preferences and trusted workspaces" {
  local settings="$HOME/.gemini/antigravity-cli/settings.json"
  local config="$HOME/.gemini/config/config.json"
  mkdir -p "$(dirname "$settings")"
  mkdir -p "$(dirname "$config")"
  printf '{"colorScheme":"dark","trustedWorkspaces":["/local/project"]}\n' >"$settings"
  printf '{"plugins":{"swarm":{"enabled":false}}}\n' >"$config"
  chmod 0600 "$settings"
  chmod 0600 "$config"
  cp "$settings" "$TEST_ROOT/settings.expected"
  cp "$config" "$TEST_ROOT/config.expected"
  cp "$WORKSPACE_HOME/.gemini/antigravity-cli/settings.json" "$TEST_ROOT/settings.source"
  cp "$WORKSPACE_HOME/.gemini/config/config.json" "$TEST_ROOT/config.source"

  local _
  for _ in 1 2; do
    run "$MACOS_DIR/maintenance/home-links.sh"
    [ "$status" -eq 0 ]
    [ ! -L "$settings" ]
    [ ! -L "$config" ]
    cmp "$settings" "$TEST_ROOT/settings.expected"
    cmp "$config" "$TEST_ROOT/config.expected"
    cmp "$WORKSPACE_HOME/.gemini/antigravity-cli/settings.json" "$TEST_ROOT/settings.source"
    cmp "$WORKSPACE_HOME/.gemini/config/config.json" "$TEST_ROOT/config.source"
  done
}

@test "home configuration rejects linked or non-file Antigravity configs" {
  local relative_path config target
  for relative_path in .gemini/antigravity-cli/settings.json .gemini/config/config.json; do
    config="$HOME/$relative_path"
    mkdir -p "$(dirname "$config")"
    cp "$WORKSPACE_HOME/$relative_path" "$TEST_ROOT/config.target"
    for target in "$TEST_ROOT/config.target" "$TEST_ROOT/missing"; do
      ln -s "$target" "$config"
      run "$MACOS_DIR/maintenance/home-links.sh"
      [ "$status" -ne 0 ]
      [[ "$output" == *'user config must be an independent regular file'* ]]
      [[ "$output" == *"$config"* ]]
      [ -L "$config" ]
      cmp "$TEST_ROOT/config.target" "$WORKSPACE_HOME/$relative_path"
      [ ! -e "$HOME/.gitconfig" ]
      rm "$config"
    done
    mkdir "$config"
    run "$MACOS_DIR/maintenance/home-links.sh"
    [ "$status" -ne 0 ]
    [ -d "$config" ]
    [ ! -e "$HOME/.gitconfig" ]
    rmdir "$config"
  done
}

@test "editor links converge independently" {
  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]

  local code_user="$MACOS_HOME/Library/Application Support/Code/User"
  local editor editor_user
  for editor in Code Trae "Trae CN"; do
    editor_user="$HOME/Library/Application Support/$editor/User"
    [ "$editor_user/settings.json" -ef "$code_user/settings.json" ]
    [ "$editor_user/keybindings.json" -ef "$code_user/keybindings.json" ]
    [ "$editor_user/snippets" -ef "$code_user/snippets" ]
  done
}

@test "default apps operation invokes the Swift setup" {
  run "$MACOS_DIR/maintenance/default-apps.sh"

  [ "$status" -eq 0 ]
  grep -Fqx "swift $MACOS_DIR/scripts/set-default-apps.swift" "$TEST_EVENTS"
}

@test "Atuin daemon operation installs and reloads only its plist" {
  run "$MACOS_DIR/maintenance/atuin-daemon.sh"

  [ "$status" -eq 0 ]
  local target="$HOME/Library/LaunchAgents/sh.atuin.daemon.plist"
  [ ! -L "$target" ]
  cmp "$target" "$MACOS_HOME/Library/LaunchAgents/sh.atuin.daemon.plist"
  grep -Fqx "launchctl bootstrap gui/$(id -u) $target" "$TEST_EVENTS"
  grep -Fqx "launchctl kickstart -k gui/$(id -u)/sh.atuin.daemon" "$TEST_EVENTS"
  run grep -F "sh.atuin.server" "$TEST_EVENTS"
  [ "$status" -eq 1 ]
}

@test "user-local shell paths match maintenance outputs" {
  local zshrc="$MACOS_HOME/.zshrc"
  grep -Fqx 'source "$HOME/.config/codespace/app.sh"' "$zshrc"
  run grep -E '^export (CARGO_HOME|RUSTUP_HOME|JAVA_HOME|UV_|NPM_CONFIG_CACHE|TRAE|HOMEBREW_)' "$zshrc"
  [ "$status" -eq 1 ]
}

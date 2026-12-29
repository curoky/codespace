#!/usr/bin/env bash
set -euo pipefail

macos_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
macos_home="$macos_dir/home"
workspace_home="$(cd "$macos_dir/../remote/workspace/rootfs/home/x" && pwd -P)"

link_path() {
  local source="$1"
  local destination="$2"
  if [[ -L "$destination" && "$(readlink "$destination")" == "$source" ]]; then
    return
  fi

  mkdir -p "$(dirname "$destination")"
  rm -rf "$destination"
  ln -s "$source" "$destination"
  printf 'linked %s -> %s\n' "$destination" "$source"
}

link_home_path() {
  local source_root="$1"
  local source_path="$2"
  local destination_path="${3:-$source_path}"
  local mode="${4:-0600}"
  local source="$source_root/$source_path"
  local destination="$HOME/$destination_path"

  [[ -e "$source" ]] || {
    printf 'error: source does not exist: %s\n' "$source" >&2
    return 1
  }
  [[ ! -f "$source" ]] || chmod "$mode" "$source"
  link_path "$source" "$destination"
}

copy_home_path() {
  local source_root="$1"
  local relative_path="$2"
  local source="$source_root/$relative_path"
  local destination="$HOME/${3:-$relative_path}"

  [[ -f "$source" ]] || {
    printf 'error: source does not exist: %s\n' "$source" >&2
    return 1
  }
  mkdir -p "$(dirname "$destination")"
  rm -rf "$destination"
  install -m 0600 "$source" "$destination"
  printf 'copied %s\n' "$destination"
}

install -d -m 0700 "$HOME/.ssh" "$HOME/.ssh/codespace-client" "$HOME/.ssh/codespace" "$HOME/.ssh/codespace/workspaces" "$HOME/.ssh/codespace/known_hosts.d"
link_home_path "$workspace_home" .ssh/known_hosts .ssh/codespace-client/known_hosts

# Native writes mix defaults with credentials or machine state; copies isolate the source.
# npm login writes registry tokens.
copy_home_path "$workspace_home" ".npmrc"
# Antigravity writes trust/sidecars/migration state; plugin updates also replace the file.
copy_home_path "$workspace_home" ".gemini/antigravity-cli/settings.json"
copy_home_path "$workspace_home" ".gemini/config/config.json"
# MCP commands can persist authentication headers.
copy_home_path "$workspace_home" ".gemini/config/mcp_config.json"
# Codex stores MCP credentials, trust and Desktop state with its defaults.
copy_home_path "$workspace_home" ".codex/config.toml"
for editor in .trae .trae-cn; do
  # Trae stores local trust/MCP data and derived plugin/skill installation state.
  copy_home_path "$workspace_home" ".trae/traecli.toml" "$editor/traecli.toml"
  link_home_path "$workspace_home" ".trae/sandbox.json" "$editor/sandbox.json"
  copy_home_path "$workspace_home" "$editor/plugin-config.json"
  copy_home_path "$workspace_home" "$editor/skill-config.json"
done

link_home_path "$macos_home" ".gitconfig"
link_home_path "$macos_home" ".ssh/config"

link_home_path "$macos_home" ".zshrc"
link_home_path "$macos_home" ".config/homebrew/brew.env"
link_home_path "$macos_home" ".config/homebrew/brew.env" ".homebrew/brew.env"
link_home_path "$workspace_home" ".bazelrc"
link_home_path "$workspace_home" ".config/ruff/ruff.toml"
link_home_path "$workspace_home" ".config/mypy/config"
# Keep Atuin's native discovery consistent across Shell, launchd and explicit login.
link_home_path "$workspace_home" ".atuin/config.toml"
link_home_path "$workspace_home" ".config/bat/config"
link_home_path "$workspace_home" ".config/nixpkgs/config.nix"
link_home_path "$macos_home" ".config/nix/nix.conf"
link_home_path "$macos_home" ".config/uv/uv.toml"
# Both Kerberos clients need the absolute FILE cache path in the installed profile.
cache_dir="$HOME/.local/state/krb5"
preferences="$HOME/Library/Preferences"
install -d -m 0700 "$cache_dir"
mkdir -p "$preferences"
if [[ -d "$preferences/edu.mit.Kerberos" ]]; then
  printf 'expected a Kerberos profile file at %s/edu.mit.Kerberos\n' "$preferences" >&2
  exit 1
fi
profile=$(<"$macos_home/Library/Preferences/edu.mit.Kerberos.in")
temporary=$(mktemp "$preferences/.edu.mit.Kerberos.XXXXXXXX")
trap 'rm -f -- "$temporary"' EXIT
printf '%s\n' "${profile//@CACHE_DIR@/"$cache_dir"}" >"$temporary"
mv -f -- "$temporary" "$preferences/edu.mit.Kerberos"
trap - EXIT
link_home_path "$workspace_home" ".config/starship.toml"
link_home_path "$macos_home" ".config/tmux/tmux.conf"
link_home_path "$workspace_home" ".vimrc"

link_home_path "$macos_home" ".codex/AGENTS.md"
link_home_path "$macos_home" ".codex/AGENTS.md" ".gemini/config/AGENTS.md"
# T3's Codex app-server needs a separate home. Login may create the config later.
install -d -m 0700 "$HOME/.codex-profile-llmbox"
link_path "$HOME/.codex/llmbox.config.toml" "$HOME/.codex-profile-llmbox/config.toml"
link_home_path "$macos_home" ".codex/AGENTS.md" ".codex-profile-llmbox/AGENTS.md"
for skill in git-commit-message project-setup refactor rewrite-git-history write-agents-md; do
  for agent_home in .codex .gemini/config .codex-profile-llmbox .trae .trae-cn; do
    link_home_path "$workspace_home" ".codex/skills/$skill" "$agent_home/skills/$skill"
  done
done
for editor in .trae .trae-cn; do
  for rule in ai-collaboration git-commit-message; do
    link_home_path "$workspace_home" ".trae/user_rules/$rule.md" "$editor/user_rules/$rule.md"
  done
  link_home_path "$macos_home" ".trae/user_rules/macos-environment.md" "$editor/user_rules/macos-environment.md"
done
link_home_path "$macos_home" ".config/mpv/mpv.conf"
link_home_path "$macos_home" "Library/Application Support/obs-studio/basic/profiles/Untitled/basic.ini"
link_home_path "$macos_home" "Library/Application Support/obs-studio/basic/profiles/Untitled/recordEncoder.json"
# Snipaste writes save paths and first-run state even with an explicit config selector.
copy_home_path "$macos_home" ".snipaste/config.ini"
link_home_path "$macos_home" ".warp/settings.toml"

# T3 has no separate config-file selector; moving its data home would put secrets in the repo.
# T3 settings, client settings and keybindings follow symlink targets.
# Client settings intentionally persist device/onboarding state with UI preferences.
link_home_path "$macos_home" ".t3/userdata/client-settings.json"
link_home_path "$macos_home" ".t3/userdata/settings.json"
link_home_path "$macos_home" ".t3/userdata/keybindings.json"

for editor in Code Trae "Trae CN"; do
  for config in settings.json keybindings.json snippets; do
    link_home_path "$macos_home" "Library/Application Support/Code/User/$config" "Library/Application Support/$editor/User/$config"
  done
done

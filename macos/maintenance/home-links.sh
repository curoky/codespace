#!/usr/bin/env bash
set -euo pipefail

macos_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
macos_home="$macos_dir/home"
workspace_home="$(cd "$macos_dir/../remote/workspace/rootfs/home/x" && pwd -P)"

check=false
case "$#:${1:-}" in
  0:) ;;
  1:--check) check=true ;;
  *)
    printf 'usage: %s [--check]\n' "$0" >&2
    exit 2
    ;;
esac

# Print status and paths only, because live copies may contain credentials.
report() {
  local status="$1"
  local source="$2"
  local destination="$3"
  printf '%-8s %s <- %s\n' "$status" "$destination" "$source"
}

# A copy whose exact content was once committed at the source path was installed from an older checkout.
is_committed_version() {
  local source_dir blob
  source_dir="$(dirname "$1")"
  blob="$(git hash-object --no-filters -- "$2")"
  git -C "$source_dir" cat-file -e "$blob" 2>/dev/null &&
    [[ -n "$(git -C "$source_dir" log -1 --format=%h --find-object="$blob" -- "$(basename "$1")")" ]]
}

check_link() {
  local source="$1"
  local destination="$2"
  if [[ -L "$destination" ]]; then
    report LINK "$source" "$destination"
  elif [[ -e "$destination" ]]; then
    report REPLACED "$source" "$destination"
  else
    report MISSING "$source" "$destination"
  fi
}

check_copy() {
  local source="$1"
  local destination="$2"
  if [[ -L "$destination" ]]; then
    report LINK "$source" "$destination"
  elif [[ ! -e "$destination" ]]; then
    report MISSING "$source" "$destination"
  elif [[ ! -f "$destination" ]]; then
    report REPLACED "$source" "$destination"
  elif cmp -s "$source" "$destination"; then
    return
  elif is_committed_version "$source" "$destination"; then
    report OUTDATED "$source" "$destination"
  else
    report CHANGED "$source" "$destination"
  fi
}

link_path() {
  local source="$1"
  local destination="$2"
  if [[ -L "$destination" && "$(readlink "$destination")" == "$source" ]]; then
    return
  fi
  if "$check"; then
    check_link "$source" "$destination"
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
  if [[ -f "$source" ]] && ! "$check"; then
    chmod "$mode" "$source"
  fi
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
  if "$check"; then
    check_copy "$source" "$destination"
    return
  fi

  mkdir -p "$(dirname "$destination")"
  rm -rf "$destination"
  install -m 0600 "$source" "$destination"
  printf 'copied %s\n' "$destination"
}

"$check" || install -d -m 0700 "$HOME/.ssh" "$HOME/.ssh/codespace"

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
link_home_path "$workspace_home" ".config/python_keyring/keyringrc.cfg"
# Keep Atuin's native discovery consistent across Shell, launchd and explicit login.
link_home_path "$workspace_home" ".atuin/config.toml"
link_home_path "$workspace_home" ".config/bat/config"
link_home_path "$workspace_home" ".config/nixpkgs/config.nix"
link_home_path "$macos_home" ".config/nix/nix.conf"
link_home_path "$macos_home" ".config/uv/uv.toml"
kerberos_profile=Library/Preferences/edu.mit.Kerberos
if [[ -d "$HOME/$kerberos_profile" ]] && ! "$check"; then
  printf 'expected a Kerberos profile file at %s\n' "$HOME/$kerberos_profile" >&2
  exit 1
fi
link_home_path "$macos_home" "$kerberos_profile"
link_home_path "$workspace_home" ".config/starship.toml"
link_home_path "$macos_home" ".config/tmux/tmux.conf"
link_home_path "$workspace_home" ".vimrc"

link_home_path "$macos_home" ".codex/AGENTS.md"
# Antigravity reads both ~/.gemini/AGENTS.md and ~/.gemini/config/AGENTS.md; T3 v0.1.18 bridges the top-level path.
link_home_path "$macos_home" ".codex/AGENTS.md" ".gemini/AGENTS.md"
# Claude Code keeps OAuth/account cache in ~/.claude.json (unmanaged; macOS has no native file-only auth switch).
link_home_path "$workspace_home" ".claude/settings.json"
link_home_path "$macos_home" ".codex/AGENTS.md" ".claude/CLAUDE.md"
# T3's Codex app-server needs a separate home. Login may create the config later.
"$check" || install -d -m 0700 "$HOME/.codex-profile-llmbox"
link_path "$HOME/.codex/llmbox.config.toml" "$HOME/.codex-profile-llmbox/config.toml"
link_home_path "$macos_home" ".codex/AGENTS.md" ".codex-profile-llmbox/AGENTS.md"
for skill in choose-library colab-drive-sync compact-git-history git-commit-message github-deploy-key retime-git-history upgrade-toolchain use-github use-secrets write-agents-md; do
  for agent_home in .codex .gemini/config .codex-profile-llmbox .trae .trae-cn .claude; do
    link_home_path "$workspace_home" ".codex/skills/$skill" "$agent_home/skills/$skill"
  done
done
# Link only to agents that can hide this skill until the user invokes it.
for agent_home in .codex .codex-profile-llmbox .claude; do
  link_home_path "$workspace_home" ".codex/skills/plan-data-refactor" "$agent_home/skills/plan-data-refactor"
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

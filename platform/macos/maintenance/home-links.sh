#!/usr/bin/env bash
set -euo pipefail

macos_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
macos_home="$macos_dir/rootfs/Users/x"
workspace_rootfs="$(cd "$macos_dir/../container/workspace/rootfs" && pwd -P)"
workspace_home="$(cd "$macos_dir/../container/workspace/rootfs/home/x" && pwd -P)"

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
  if [[ -L "$destination" && "$(readlink "$destination")" == "$source" ]]; then
    return
  fi

  mkdir -p "$(dirname "$destination")"
  rm -rf "$destination"
  ln -s "$source" "$destination"
  printf 'linked %s -> %s\n' "$destination" "$source"
}

copy_home_path() {
  local source_root="$1"
  local relative_path="$2"
  local source="$source_root/$relative_path"
  local destination="$HOME/$relative_path"

  [[ -f "$source" ]] || {
    printf 'error: source does not exist: %s\n' "$source" >&2
    return 1
  }
  mkdir -p "$(dirname "$destination")"
  rm -rf "$destination"
  install -m 0600 "$source" "$destination"
  printf 'copied %s\n' "$destination"
}

install -d -m 0700 "$HOME/.ssh" "$HOME/.ssh/codespace" \
  "$HOME/.ssh/codespace/known_hosts" "$HOME/.ssh/codespace/workspaces"

copy_home_path "$workspace_home" ".npmrc"
copy_home_path "$workspace_home" ".gemini/antigravity-cli/settings.json"
copy_home_path "$workspace_home" ".gemini/config/config.json"
copy_home_path "$workspace_home" ".gemini/config/mcp_config.json"
copy_home_path "$workspace_home" ".codex/config.toml"
for editor in .trae .trae-cn; do
  copy_home_path "$workspace_home" "$editor/traecli.toml"
  link_home_path "$workspace_home" "$editor/sandbox.json"
  copy_home_path "$workspace_home" "$editor/plugin-config.json"
  copy_home_path "$workspace_home" "$editor/skill-config.json"
done

link_home_path "$workspace_home" ".gitconfig"
link_home_path "$workspace_home" ".gitignore_global"
link_home_path "$macos_home" ".config/git/user.gitconfig"
link_home_path "$macos_home" ".ssh/config"
link_home_path "$macos_home" ".ssh/codespace/config"
link_home_path "$workspace_home" ".ssh/workspace_login_key_ed25519" \
  ".ssh/codespace/workspace_login_key_ed25519"
link_home_path "$macos_home" ".ssh/codespace/known_hosts/codespace"

link_home_path "$macos_home" ".zshrc"
link_home_path "$workspace_home" ".local/share/zsh/site-functions/_ssh_hosts"
link_home_path "$workspace_rootfs" "etc/profile.d/app.sh" ".config/codespace/app.sh" 0644
link_home_path "$workspace_home" ".bazelrc"
link_home_path "$workspace_home" ".config/ruff/ruff.toml"
link_home_path "$workspace_home" ".config/mypy/config"
link_home_path "$workspace_home" ".config/zsh/aliases.zsh"
link_home_path "$workspace_home" ".config/zsh/functions.zsh"
link_home_path "$workspace_home" ".config/zsh/git.zsh"
link_home_path "$workspace_home" ".config/atuin/config.toml"
link_home_path "$workspace_home" ".config/bat/config"
link_home_path "$workspace_home" ".config/nixpkgs/config.nix"
link_home_path "$macos_home" ".config/nix/nix.conf"
link_home_path "$macos_home" ".config/uv/uv.toml"
link_home_path "$macos_home" "Library/Preferences/edu.mit.Kerberos"
link_home_path "$workspace_home" ".config/starship.toml"
link_home_path "$workspace_home" ".config/tmux/tmux.conf"
link_home_path "$workspace_home" ".local/bin/eza-wrapper" ".local/bin/eza-wrapper" 0755
link_home_path "$workspace_home" ".vimrc"

link_home_path "$macos_home" ".codex/AGENTS.md"
link_home_path "$macos_home" ".codex/AGENTS.md" ".gemini/config/AGENTS.md"
for skill in git-commit-message project-setup refactor rewrite-git-history write-agents-md; do
  link_home_path "$workspace_home" ".codex/skills/$skill"
  link_home_path "$workspace_home" ".codex/skills/$skill" ".gemini/config/skills/$skill"
done
for editor in .trae .trae-cn; do
  for skill in project-setup refactor write-agents-md; do
    link_home_path "$workspace_home" ".codex/skills/$skill" "$editor/skills/$skill"
  done
  for rule in ai-collaboration git-commit-message; do
    link_home_path "$workspace_home" ".trae/user_rules/$rule.md" "$editor/user_rules/$rule.md"
  done
  link_home_path "$macos_home" ".trae/user_rules/macos-environment.md" "$editor/user_rules/macos-environment.md"
done
rm -rf "$HOME/.codex/skills/manage-software" "$HOME/.trae-cn/skills/manage-software"
link_home_path "$macos_home" ".config/mpv/mpv.conf"
link_home_path "$macos_home" ".snipaste/config.ini"
link_home_path "$macos_home" ".warp/settings.toml"

# T3 has no separate config-file selector; moving its data home would put secrets in the repo.
# settings/keybindings follow symlink targets. Client settings also write device/onboarding
# state, so use an independent copy to keep that state out of the repository.
copy_home_path "$macos_home" ".t3/userdata/client-settings.json"
for config in settings keybindings; do
  link_home_path "$macos_home" ".t3/userdata/$config.json"
done

for editor in Code Trae "Trae CN"; do
  link_home_path "$macos_home" "Library/Application Support/$editor/User/settings.json"
  link_home_path "$macos_home" "Library/Application Support/$editor/User/keybindings.json"
  link_home_path "$macos_home" "Library/Application Support/$editor/User/snippets"
done

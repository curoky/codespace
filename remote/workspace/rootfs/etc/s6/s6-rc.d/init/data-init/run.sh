#!/usr/bin/env bash
set -euo pipefail

umask 077

link_data_dir() {
  local path=$1
  local target="/data/$path" link="$HOME/$path"
  mkdir -p -- "$target" "${link%/*}"
  if [[ -L $link && $(readlink -- "$link") == "$target" ]]; then
    return
  fi
  ln -sT -- "$target" "$link"
}

link_data_dir .t3
link_data_dir .codex-profile-llmbox/sessions
link_data_dir .codex-profile-llmbox/archived_sessions
link_data_dir .codex-profile-llmbox/sqlite
link_data_dir .claude/projects
link_data_dir .claude/file-history
link_data_dir .claude/plans
link_data_dir .claude/tasks
link_data_dir .claude/agent-memory
link_data_dir .vscode-server/cli
link_data_dir .vscode-server/extensions
link_data_dir .vscode-server/data/User
link_data_dir .trae/bin
link_data_dir .trae-cn/bin
link_data_dir .trae-server/bin
link_data_dir .trae-server/extensions
link_data_dir .trae-server/data/User
link_data_dir .trae-cn-server/ai-agent
link_data_dir .trae-cn-server/bin
link_data_dir .trae-cn-server/extensions
link_data_dir .trae-cn-server/data/User

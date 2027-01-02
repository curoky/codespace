#!/usr/bin/env bash
set -euo pipefail

umask 077

persist_dir() {
  local home="$HOME/$1"
  if [[ -L $home ]]; then
    return
  fi
  mkdir -p -- "$home"
  # Image configuration overrides persisted copies once per container. --force lets an
  # image file or symlink replace a persisted directory, such as a skill later added to rootfs.
  rsync -a --ignore-times --force -- "$home" /data/
  rm -rf -- "$home"
  ln -sT -- "/data/$1" "$home"
}

persist_dir .t3
persist_dir .codex-profile-llmbox
persist_dir .claude
persist_dir .vscode-server
persist_dir .trae
persist_dir .trae-cn
persist_dir .trae-server
persist_dir .trae-cn-server

# Relative links such as ../.codex/AGENTS.md resolve from /data.
ln -sfnT -- "$HOME/.codex" /data/.codex

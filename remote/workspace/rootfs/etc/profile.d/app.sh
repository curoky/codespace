#!/usr/bin/env bash

# shellcheck shell=bash

# Workspace/macOS 共享默认环境与 PATH，不执行启动操作；项目覆盖在加载后设置。
# PATH 按下列顺序补齐缺失目录，重复加载保留调用方顺序；平台差异留在所属工具分组，
# 不另建 PATH 清单或运行模式。容器专属路径只进入 Linux；XDG/TMPDIR 与目录创建由 .zshrc 拥有。
# 非登录 Bash 继承环境或显式加载本文件，不用 BASH_ENV、wrapper 或 OCI ENV 替代。

codespace_platform="$(uname -s)"

# 首次加载让受管工具优先于系统工具；重复加载不重排调用方的 PATH。
codespace_paths=
add_path() {
  case ":${PATH:-}:${codespace_paths}:" in
    *":$1:"*) ;;
    *) codespace_paths="${codespace_paths:+$codespace_paths:}$1" ;;
  esac
}

add_path_linux() {
  if [ "$codespace_platform" = Linux ]; then
    add_path "$1"
  fi
}

add_path_darwin() {
  if [ "$codespace_platform" = Darwin ]; then
    add_path "$1"
  fi
}

export_linux() {
  if [ "$codespace_platform" = Linux ]; then
    export "${@?}"
  fi
}

export_darwin() {
  if [ "$codespace_platform" = Darwin ]; then
    export "${@?}"
  fi
}

# user tools
add_path "$HOME/.local/bin"
add_path_linux /opt/csecret
add_path_darwin "$HOME/workspace/codespace/tools/csecret"
add_path_linux "$HOME/.local/opt/codex-llmbox/bin"

# rust
export CARGO_HOME="$HOME/.cargo"
export RUSTUP_HOME="$HOME/.local/opt/rust/rustup"
add_path "$CARGO_HOME/bin"
add_path "$HOME/.local/opt/rust/cargo/bin"

# python
# uv's installation layout has no equivalent fields in its native config file.
export UV_TOOL_DIR="$HOME/.local/opt/uv/tools"
export UV_TOOL_BIN_DIR="$HOME/.local/opt/uv/bin"
export UV_PYTHON_INSTALL_DIR="$HOME/.local/opt/uv/python"
export UV_PYTHON_BIN_DIR="$HOME/.local/opt/uv/bin"
add_path "$UV_TOOL_BIN_DIR"
add_path "$UV_PYTHON_BIN_DIR"
add_path_linux /opt/toolpack/home/x/.local/opt/uv/bin

# conda
# add_path_linux "$HOME/.local/opt/conda/condabin"

# pixi
add_path "$HOME/.pixi/bin"

# Optional Toolpack
add_path_linux /opt/toolpack/usr/local/bin

# go
add_path "$HOME/go/bin"
add_path "$HOME/.local/opt/go/go1.27/bin"
add_path_linux /usr/local/profile/go/bin
add_path_darwin "$HOME/.local/profile/go/bin"

# llvm
add_path_linux "$HOME/.local/opt/llvm/llvm23/bin"
add_path_linux /usr/local/profile/clang-tools/bin

# protobuf
add_path_linux /usr/local/profile/protobuf/bin

# java
export JAVA_HOME="$HOME/.local/opt/java/openjdk27"
add_path "$HOME/.local/opt/java"
add_path "$HOME/.local/opt/java/tools/bin"
add_path_linux /opt/toolpack/home/x/.local/opt/java/tools/bin
add_path "$JAVA_HOME/bin"

# nodejs
add_path_linux "$HOME/.local/share/pnpm/bin"
add_path "$HOME/.local/opt/node"
add_path "$HOME/.local/opt/node/tools/bin"
add_path "$HOME/.local/opt/node/nodejs26/bin"

# codespace
export_linux WORKSPACE=/workspace
add_path_linux /opt/podman/bin

# buildah
export_linux BUILDAH_ISOLATION=chroot

# nix
add_path /nix/var/nix/profiles/default/bin
add_path_linux "$HOME/.local/state/nix/profiles/profile/bin"

# chromium
# Let tools honoring CHROME_PATH launch the Nix Chromium binary directly.
# xvfb-run provides a default FONTCONFIG_FILE that includes /etc/fonts/conf.d.
export_linux CHROME_PATH=/nix/var/nix/profiles/default/bin/chromium

# cuda
export_linux CUDA_HOME=/usr/local/cuda
add_path_linux /usr/local/cuda/bin
add_path_linux /opt/toolpack/opt/nvidia/nsight-systems-cli/2026.5.1/bin
export_linux LD_LIBRARY_PATH=/usr/local/cuda/lib64

# kerberos
# Host mounts can replace /etc/krb5.conf; this selects the Workspace secret cache.
export_linux KRB5CCNAME=FILE:/opt/secret/krb5_ccache
# Keep the macOS shell export in sync with ~/Library/Preferences/edu.mit.Kerberos.
export_darwin KRB5CCNAME=FILE:/tmp/krb5_ccache

# t3 code
add_path_linux "$HOME/.local/opt/t3code"
# Resolve zsh through PATH because its install path differs by platform.
export T3CODE_TERMINAL_SHELL=zsh
# Desktop reads shell opt-outs; Linux uses /etc/t3code/policy.json.
export_darwin T3CODE_TELEMETRY_ENABLED=false
export_darwin DO_NOT_TRACK=1

export PATH="${codespace_paths:+$codespace_paths:}${PATH:-}"
unset codespace_paths codespace_platform
unset -f add_path add_path_linux add_path_darwin export_linux export_darwin

# trae
# These independent telemetry channels have no verified equivalent file settings.
export TRAECLI_TRACE_ENABLED=false
export TRAECLI_TRACE_INGEST_ENDPOINT="http://127.0.0.1:1"
export TRAECLI_METRICS_ENDPOINT="http://127.0.0.1:1"
export TRAECLI_FILE_LOG_ENDPOINT="http://127.0.0.1:1"
export TRAE_ACTIVE_FEEDBACK_REPORT_ENDPOINT="http://127.0.0.1:1"
export TRAEX_FEEDBACK_UPLOAD_BASE_URL="http://127.0.0.1:1"
export TRAECLI_FEEDBACK_UPLOAD_BASE_URL="http://127.0.0.1:1"
# Project-required environment override, retained alongside the native relay setting.
export TRAE_SEED_SUPER_RELAY_ENABLED=true

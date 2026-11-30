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

# homebrew
export_darwin HOMEBREW_NO_ANALYTICS=1
export_darwin HOMEBREW_NO_AUTO_UPDATE=1

# user tools
add_path "$HOME/.local/bin"

# rust
export CARGO_HOME="$HOME/.cargo"
export RUSTUP_HOME="$HOME/.local/opt/rust/rustup"
add_path "$CARGO_HOME/bin"
add_path "$HOME/.local/opt/rust/cargo/bin"

# python
export RUFF_CACHE_DIR="$HOME/.cache/ruff"
export MYPY_CACHE_DIR="$HOME/.cache/mypy"
export UV_TOOL_DIR="$HOME/.local/opt/uv/tools"
export UV_TOOL_BIN_DIR="$HOME/.local/opt/uv/bin"
export UV_PYTHON_INSTALL_DIR="$HOME/.local/opt/uv/python"
export UV_PYTHON_BIN_DIR="$HOME/.local/opt/uv/bin"
export_darwin UV_SYSTEM_CERTS=true
add_path "$UV_TOOL_BIN_DIR"
add_path "$UV_PYTHON_BIN_DIR"
add_path_linux /opt/resource/home/x/.local/opt/uv/bin

# conda
export_linux CONDA_PLUGINS_AUTO_ACCEPT_TOS=yes
add_path_linux "$HOME/.local/opt/conda/condabin"

# resource
add_path_linux /opt/resource/usr/local/bin

# go
# export_darwin GOPROXY="https://goproxy.cn,direct"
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
add_path_linux /opt/resource/home/x/.local/opt/java/tools/bin
add_path "$JAVA_HOME/bin"

# nodejs
export NPM_CONFIG_CACHE="$HOME/.cache/npm"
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
export_linux NIX_PATH="$HOME/.nix-defexpr/channels"
add_path /nix/var/nix/profiles/default/bin
add_path_linux "$HOME/.local/state/nix/profiles/profile/bin"

# cuda
export_linux CUDA_HOME=/usr/local/cuda
add_path_linux /usr/local/cuda/bin
add_path_linux /opt/nvidia/nsight-systems-cli/2026.3.1/bin
export_linux LD_LIBRARY_PATH=/usr/local/cuda/lib64

# kerberos
export_linux KRB5CCNAME=FILE:/opt/secret/krb5_ccache
export_darwin KRB5CCNAME=FILE:/tmp/krb5_ccache

# tmux
export TMUX_CONF_LOCAL="$HOME/.config/tmux/tmux.conf.local"

export PATH="${codespace_paths:+$codespace_paths:}${PATH:-}"
unset codespace_paths codespace_platform
unset -f add_path add_path_linux add_path_darwin export_linux export_darwin

# trae
export TRAECLI_TRACE_ENABLED=false
export TRAECLI_TRACE_INGEST_ENDPOINT="http://127.0.0.1:1"
export TRAECLI_METRICS_ENDPOINT="http://127.0.0.1:1"
export TRAECLI_FILE_LOG_ENDPOINT="http://127.0.0.1:1"
export TRAE_ACTIVE_FEEDBACK_REPORT_ENDPOINT="http://127.0.0.1:1"
export TRAEX_FEEDBACK_UPLOAD_BASE_URL="http://127.0.0.1:1"
export TRAECLI_FEEDBACK_UPLOAD_BASE_URL="http://127.0.0.1:1"
export TRAE_SEED_SUPER_RELAY_ENABLED=true

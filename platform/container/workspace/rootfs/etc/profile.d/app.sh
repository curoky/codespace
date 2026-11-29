#!/usr/bin/env bash

# shellcheck shell=bash

codespace_platform="$(uname -s)"

# 默认重复加载不重排 PATH；macOS Shell 初始化重新提升受管工具优先级。
codespace_inherited_paths="${PATH:-}"
codespace_paths=
add_path() {
  case ":${codespace_inherited_paths}:${codespace_paths}:" in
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

# xdg
if [ "${1:-}" = --shell-init ]; then
  export XDG_CACHE_HOME="$HOME/.cache"
  export XDG_CONFIG_HOME="$HOME/.config"
  export XDG_DATA_HOME="$HOME/.local/share"
  export XDG_RUNTIME_DIR="$XDG_CACHE_HOME/runtime"
  export TMPDIR="$XDG_CACHE_HOME/tmp"
  mkdir -p "$XDG_CACHE_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR"
fi

# homebrew
export_darwin HOMEBREW_NO_ANALYTICS=1
export_darwin HOMEBREW_NO_AUTO_UPDATE=1
if [ "$codespace_platform" = Darwin ] && [ "${1:-}" = --shell-init ]; then
  eval "$(/opt/homebrew/bin/brew shellenv)"
  if [ -r /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh ]; then
    # shellcheck source=/dev/null
    . /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh
  fi
  codespace_inherited_paths=
fi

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
unset codespace_paths codespace_platform codespace_inherited_paths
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

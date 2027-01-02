#!/usr/bin/env bash
set -euo pipefail

uv_root="$HOME/.local/opt/uv"

test -x "$HOME/.local/bin/uv"

export UV_TOOL_DIR="$uv_root/tools"
export UV_TOOL_BIN_DIR="$uv_root/bin"
export UV_PYTHON_INSTALL_DIR="$uv_root/python"
export UV_PYTHON_BIN_DIR="$uv_root/bin"

test -x "$UV_PYTHON_BIN_DIR/python3.15"

"$HOME/.local/bin/uv" tool install copyparty==1.20.29 --python "$UV_PYTHON_BIN_DIR/python3.15" --upgrade
"$HOME/.local/bin/uv" tool install licenseheaders==0.8.8 --python "$UV_PYTHON_BIN_DIR/python3.15" --upgrade
"$HOME/.local/bin/uv" tool install netron==9.4.3 --python "$UV_PYTHON_BIN_DIR/python3.15" --upgrade
"$HOME/.local/bin/uv" tool install mitmproxy==12.3.2 --python "$UV_PYTHON_BIN_DIR/python3.15" --upgrade
"$HOME/.local/bin/uv" tool install git-filter-repo==2.47.0 --python "$UV_PYTHON_BIN_DIR/python3.15" --upgrade
"$HOME/.local/bin/uv" tool install google-colab-cli==0.8.1 --with keyrings.alt==5.0.2 --python "$UV_PYTHON_BIN_DIR/python3.15" --upgrade

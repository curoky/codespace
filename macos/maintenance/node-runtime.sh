#!/usr/bin/env bash
set -euo pipefail

node_root="$HOME/.local/opt/node"

install_node() (
  local major="$1"
  local version="$2"
  local expected_sha256="$3"
  local destination="$node_root/nodejs${major}"
  local marker="$destination/.codespace-version"

  if [[ -x "$destination/bin/node" && -f "$marker" ]] &&
    [[ "$(<"$marker")" == "$version" ]]; then
    return
  fi

  local work_dir archive actual
  work_dir="$(mktemp -d)"
  archive="$work_dir/node.tar.xz"
  trap 'rm -rf "$work_dir" "${destination}.installing"' EXIT

  curl -fsSL \
    "https://nodejs.org/dist/v${version}/node-v${version}-darwin-arm64.tar.xz" \
    -o "$archive"
  actual="$(shasum -a 256 "$archive" | awk '{print $1}')"
  if [[ "$actual" != "$expected_sha256" ]]; then
    printf 'error: Node.js %s checksum mismatch\n' "$version" >&2
    return 1
  fi

  rm -rf "${destination}.installing"
  mkdir -p "${destination}.installing"
  tar -xf "$archive" --strip-components=1 -C "${destination}.installing"
  test -x "${destination}.installing/bin/node"
  printf '%s\n' "$version" >"${destination}.installing/.codespace-version"
  rm -rf "$destination"
  mv "${destination}.installing" "$destination"
)

install_node \
  24 \
  24.23.0 \
  4826b81554389e505b393282725544a0dbf3604701d6a1f3701810632200c017
install_node \
  26 \
  26.14.0 \
  57b68150e469154b550b3c7cc37311c53daeeb8517641d601e40c53e4c8ce26a

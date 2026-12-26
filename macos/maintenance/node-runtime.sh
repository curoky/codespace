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
  24.24.0 \
  b44dda7ea8b483f634fc68905757ce3f75f20a52467d748a12dfc364eb605960
install_node \
  26 \
  26.15.1 \
  6c0bb15defe2f5ce840456c1fbb47a9e53a5783ae6a6da0014b73bb81f0d2d20

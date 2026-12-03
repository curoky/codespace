#!/usr/bin/env bash

# Export a Workspace image as a gzip-compressed rootfs for WSL.
# Usage: windows/export-wsl.sh [image] [output.wsl]
# Requires Bash 4+, gzip and a local image in Podman (Docker in CI).

set -euo pipefail

if (($# > 2)); then
  echo "usage: export-wsl.sh [image] [output.wsl]" >&2
  exit 2
fi

image=${1:-ghcr.io/curoky/codespace:workspace-ubuntu26.04}
out=${2:-codespace.wsl}
engine=${CONTAINER_ENGINE:-/opt/podman/bin/podman}

cid=$("$engine" create "$image")
trap '"$engine" rm -f "$cid" >/dev/null 2>&1 || true' EXIT

"$engine" export "$cid" | gzip >"$out"

echo "exported ${image} -> ${out}"
printf 'install on Windows:  wsl --install --from-file "%s" --name codespace --version 2\n' "$out"
printf '         or:         wsl --import codespace <InstallDir> "%s" --version 2\n' "$out"

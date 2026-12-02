#!/usr/bin/env bash
set -euo pipefail

macos_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
swift "$macos_dir/apps/set-default-apps/set-default-apps.swift"

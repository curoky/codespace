#!/usr/bin/env bash
set -euo pipefail

macos_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
prefs_dir="$macos_dir/home/Library/Preferences"

check=false
case "$#:${1:-}" in
  0:) ;;
  1:--check) check=true ;;
  *)
    printf 'usage: %s [--check]\n' "$0" >&2
    exit 2
    ;;
esac

# Compare declared keys only. Print key names without values, because a domain may contain private data.
check_preference() {
  local domain="$1"
  local source="$2"
  python3 - "$domain" "$source" <(defaults export "$domain" -) <<'PY'
import plistlib
import sys

domain, *paths = sys.argv[1:]
declared, live = (plistlib.loads(open(path, "rb").read()) for path in paths)
for key, value in declared.items():
    if key not in live:
        print(f"{'MISSING':<8} {domain} {key}")
    elif live[key] != value:
        print(f"{'CHANGED':<8} {domain} {key}")
PY
}

import_preference() {
  local domain="$1"
  local source="$prefs_dir/$domain.plist"

  [[ -f "$source" ]] || {
    printf 'error: source does not exist: %s\n' "$source" >&2
    return 1
  }
  if "$check"; then
    check_preference "$domain" "$source"
    return
  fi

  plutil -lint "$source" >/dev/null
  defaults import "$domain" "$source"
  printf 'imported %s\n' "$domain"
}

# macOS cfprefsd rejects symlinks in ~/Library/Preferences and caches values in memory.
# Import readable XML plists through defaults while target GUI apps are closed.
import_preference "com.colliderli.iina"
import_preference "com.runjuu.Input-Source-Pro"
# Keep iStat Menus UI layout isolated from com.bjango.istatmenus (which stores license data).
import_preference "com.bjango.istatmenus6.extras"
import_preference "com.obsproject.obs-studio"

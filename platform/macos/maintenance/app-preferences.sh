#!/usr/bin/env bash
set -euo pipefail

macos_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
prefs_dir="$macos_dir/rootfs/Users/x/Library/Preferences"

import_preference() {
  local domain="$1"
  local source="$prefs_dir/$domain.plist"

  [[ -f "$source" ]] || {
    printf 'error: source does not exist: %s\n' "$source" >&2
    return 1
  }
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

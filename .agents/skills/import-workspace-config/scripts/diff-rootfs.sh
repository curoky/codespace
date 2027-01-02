#!/usr/bin/env bash
# List tracked rootfs paths that differ from the live container. Prints status and path only,
# because live files may contain injected credentials.
set -euo pipefail

cd "$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)/remote/workspace/rootfs"

# A live file whose exact content was once committed at this path comes from an older image.
is_committed_version() {
  local blob
  blob=$(git hash-object --no-filters -- "$2")
  git cat-file -e "$blob" 2>/dev/null &&
    [[ -n $(git log -1 --format=%h --find-object="$blob" -- "$1") ]]
}

git ls-files -z | while IFS= read -r -d '' path; do
  live="/$path"
  if [[ ! -e $path && ! -L $path ]]; then
    status=DELETED
  elif [[ ! -e $live && ! -L $live ]]; then
    status=MISSING
  elif [[ -L $path || -L $live ]]; then
    [[ -L $path && -L $live && $(readlink -- "$path") == "$(readlink -- "$live")" ]] && continue
    status=LINK
  elif [[ ! -r $live ]]; then
    status=UNREADABLE
  elif cmp -s -- "$path" "$live"; then
    continue
  elif findmnt --mountpoint "$live" >/dev/null; then
    status=MOUNT
  elif is_committed_version "$path" "$live"; then
    status=OUTDATED
  else
    status=CHANGED
  fi
  printf '%-10s %s\n' "$status" "$live"
done

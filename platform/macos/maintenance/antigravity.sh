#!/usr/bin/env bash
set -euo pipefail

version="1.5.20"
url="https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.20-6722198040346624/darwin-arm/cli_mac_arm64.tar.gz"
# Release metadata: https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/darwin_arm64.json
expected_sha512="06e86a6cf6d7a23b81228675603bd7550bdb5d491d78fb01100dad8880b07e87435c40f636399bf3437ab377712d5d35f180041c7324b8a1c4860428e60779c0"
destination="$HOME/.local/opt/antigravity/$version"
command_path="$HOME/.local/bin/agy"

if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  printf 'error: Antigravity installation requires macOS arm64\n' >&2
  exit 1
fi
if [[ -d "$command_path" ]]; then
  printf 'error: Antigravity command path is a directory: %s\n' "$command_path" >&2
  exit 1
fi

if [[ -x "$destination/bin/agy" ]] &&
  [[ "$("$destination/bin/agy" --version)" == "$version" ]]; then
  install -d "$HOME/.local/bin"
  ln -sfn "../opt/antigravity/$version/bin/agy" "$command_path"
  exit 0
fi

work_dir="$(mktemp -d)"
archive="$work_dir/antigravity.tar.gz"
trap 'rm -rf "$work_dir" "${destination}.installing"' EXIT

curl -fsSL "$url" -o "$archive"
actual="$(shasum -a 512 "$archive" | awk '{print $1}')"
if [[ "$actual" != "$expected_sha512" ]]; then
  printf 'error: Antigravity %s checksum mismatch\n' "$version" >&2
  exit 1
fi
if [[ "$(tar -tzf "$archive")" != antigravity ]]; then
  printf 'error: unexpected Antigravity archive layout\n' >&2
  exit 1
fi

tar -xzf "$archive" -C "$work_dir" antigravity
test -f "$work_dir/antigravity"
test ! -L "$work_dir/antigravity"
chmod 0755 "$work_dir/antigravity"
test "$("$work_dir/antigravity" --version)" = "$version"

rm -rf "${destination}.installing"
install -d "${destination}.installing/bin"
install -m 0755 "$work_dir/antigravity" "${destination}.installing/bin/agy"
rm -rf "$destination"
mv "${destination}.installing" "$destination"
install -d "$HOME/.local/bin"
ln -sfn "../opt/antigravity/$version/bin/agy" "$command_path"

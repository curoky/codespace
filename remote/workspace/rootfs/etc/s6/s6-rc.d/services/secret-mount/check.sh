#!/usr/bin/env bash
set -euo pipefail

grep -qF ' /opt/secret fuse.rclone ' /proc/mounts
# Skip the curl wrapper so -q is the binary's first argument.
/usr/local/store/curl/bin/_curl -q --noproxy '*' -fsS --max-time 2 -o /dev/null http://codespace-service-credential-share:8080/

# Exercise the FUSE view as its consumer; never emit directory entries or credentials.
exec timeout --kill-after=1s 3s ls -A /opt/secret >/dev/null

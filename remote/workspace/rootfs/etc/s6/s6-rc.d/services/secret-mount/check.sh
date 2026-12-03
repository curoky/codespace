#!/usr/bin/env bash
set -euo pipefail

grep -qF ' /opt/secret fuse.rclone ' /proc/mounts
curl --noproxy '*' -fsS --max-time 2 -o /dev/null http://codespace-service-credential-share:8080/

# Exercise the FUSE view as its consumer; never emit directory entries or credentials.
exec /usr/local/bin/s6-setuidgid x /usr/bin/timeout --kill-after=1s 3s \
  /usr/bin/ls -A /opt/secret >/dev/null

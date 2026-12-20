#!/usr/bin/env bash

# WSL reserves PID 1 for /init, so this starts the Workspace s6 graph directly.

set -euo pipefail

export PATH=/usr/local/bin:/usr/local/sbin:/usr/local/libexec:/usr/bin:/usr/sbin:/bin:/sbin

sysctl -p /etc/sysctl.d/custom.conf || true

mkdir -p /run/s6 /run/service

# s6-svscan's fd notification is the readiness signal for s6-rc-init.
rm -f /run/s6/.wsl-notify
mkfifo /run/s6/.wsl-notify
{
  read -r _ <"/run/s6/.wsl-notify" || true
  rm -f /run/s6/.wsl-notify
  s6-rc-init -c /etc/s6/db /run/service
  bash /etc/s6/start-bundle.sh wsl
} &

exec 4>/run/s6/.wsl-notify
exec s6-svscan -d 4 /run/service

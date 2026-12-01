#!/usr/bin/env bash

set -xeuo pipefail

if (($# == 0)); then
  printf 'usage: install-s6.sh <source-directory>...\n' >&2
  exit 2
fi

rm -rf /etc/s6/db
s6-rc-compile /etc/s6/db "$@"

rm -rf /etc/s6/init
s6-linux-init-maker \
  -C \
  -N \
  -V 2 \
  -B \
  -c /etc/s6/init \
  -D default \
  -p /usr/local/bin:/usr/local/sbin:/usr/local/libexec:/usr/bin:/usr/sbin:/bin:/sbin \
  -s /run/s6/container_environment \
  -f /etc/s6/skel \
  /etc/s6/init

# The generated entrypoint runs before the image PATH is available.
sed -i 's|s6-linux-init |/usr/local/bin/s6-linux-init |' /etc/s6/init/bin/init

mkdir -p /etc/s6/init/run-image/s6

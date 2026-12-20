#!/usr/bin/env bash

set -euo pipefail

status=0
s6-rc -v2 -up change "$1" || status=$?
case "$status" in
  0) ;;
  # s6-rc has finished all independent transitions and logged the failed ones.
  1) printf 's6 startup: one or more services failed in %s; continuing\n' "$1" >&2 ;;
  *) exit "$status" ;;
esac

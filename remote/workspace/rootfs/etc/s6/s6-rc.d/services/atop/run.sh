#!/usr/bin/env bash
set -euo pipefail

# Disable kernel process accounting (acct(2)) in containers and WSL; rely on /proc polling.
export ATOPACCT=""

log_dir=/var/log/atop
interval=60
retention_days=30

umask 0022
install -d -m 0755 -- "$log_dir"

now="$(date +%s)"
today="$(date -d "@${now}" +%Y%m%d)"
find "$log_dir" -maxdepth 1 -type f -name 'atop_[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]' \
  ! -name "atop_${today}" ! -newermt "${retention_days} days ago" -delete

next_midnight="$(date -d "${today} + 1 day" +%s)"
remaining=$((next_midnight - now))
if ((remaining < 1)); then
  remaining=1
fi
# Sample 1 runs immediately; +2 ensures the final sample crosses midnight so s6 restarts into the next day.
samples=$((remaining / interval + 2))

exec /usr/local/store/atop/bin/atop -R -w "${log_dir}/atop_${today}" "$interval" "$samples"

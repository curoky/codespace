#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C

readonly marker='# codespace hosts-blackhole'

# The encrypted script and csecret are user-owned. Bound the data before reading it as root.
# The sentinel preserves trailing newlines for the byte limit.
hosts=$(/usr/local/bin/s6-setuidgid x /usr/local/bin/s6-env HOME=/home/x \
  /home/x/.local/opt/csecret/csecret.sh run startup.sh --hosts | head -c 16385 && printf '.')
if ((${#hosts} > 16385)); then
  printf 'error: csecret startup hostname list is too large\n' >&2
  exit 1
fi
hosts=${hosts%.}
hosts=${hosts%$'\n'}

while IFS= read -r name; do
  if [[ ${#name} -gt 253 || ! $name =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$ ]]; then
    printf 'error: invalid hostname in csecret startup data\n' >&2
    exit 1
  fi
done <<<"$hosts"

# Append in place: container runtimes can bind-mount /etc/hosts.
entries=$(awk '
  FILENAME != "-" {
    if ($1 == "0.0.0.0") {
      for (i = 2; i <= NF && $i !~ /^#/; i++) seen[tolower($i)] = 1
    }
    next
  }
  !seen[tolower($0)]++ { printf "0.0.0.0\t%s\n", $0 }
' /etc/hosts - <<<"$hosts")
if [[ -n $entries ]]; then
  printf '%s\n' '' "$marker" "$entries" >>/etc/hosts
fi

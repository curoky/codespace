#!/usr/bin/env bash

set -euo pipefail

if (($#)); then
  printf 'usage: %s\n' "${0##*/}" >&2
  exit 2
fi

machine=podman-machine-default
exists=$(podman machine list --format json | jq --arg name "$machine" 'any(.[]; .Name == $name)')
if [[ "$exists" == true ]]; then
  state=$(podman machine inspect --format '{{.Rootful}} {{.State}}' "$machine")
  case "$state" in
    "true running") ;;
    "true stopped") podman machine start "$machine" ;;
    *)
      printf 'expected a running or stopped rootful %s, got Rootful/State: %s\n' "$machine" "$state" >&2
      exit 1
      ;;
  esac
else
  podman machine init --cpus 8 --memory 16384 --disk-size 100 --rootful --now "$machine"
fi
podman --connection "${machine}-root" info

#!/usr/bin/env bash

set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo_root=$(cd -- "${script_dir}/../.." && pwd)

if [[ ${1:-} == "--toolpack" ]]; then
  shift
  image="ghcr.io/curoky/codespace:workspace-toolpack"
  printf 'building %s\n' "$image"
  exec /opt/podman/bin/podman build "$repo_root" --network=host \
    --file "$script_dir/toolpack/Dockerfile" "$@" \
    --target toolpack \
    --tag "$image" \
    --pull=missing
fi

base_image=${1:-debian:13}
if (($# > 0)); then
  shift
fi
if [[ $base_image != *:* ]]; then
  echo "base image must include a tag: ${base_image}" >&2
  exit 2
fi

flavor=${base_image##*/}
image="ghcr.io/curoky/codespace:workspace-${flavor//:/}"

printf 'building %s from %s\n' "$image" "$base_image"
exec /opt/podman/bin/podman build "$repo_root" --network=host --file "$script_dir/Dockerfile" "$@" \
  --build-arg="BASE_IMAGE=${base_image}" \
  --tag "$image" \
  --pull=missing

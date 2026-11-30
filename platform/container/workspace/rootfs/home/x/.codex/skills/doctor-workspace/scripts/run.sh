#!/usr/bin/env bash

set -euo pipefail
set +m

project="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
temporary="$(mktemp -d)"
child=
cleanup() {
  trap '' INT TERM
  if [[ -n "$child" ]]; then
    kill -TERM -- "-$child" 2>/dev/null || true
    wait "$child" 2>/dev/null || true
  fi
  rm -rf -- "$temporary"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# A dedicated process group keeps cancellation scoped to this invocation.
run() {
  setsid "$@" &
  child=$!
  wait "$child"
  child=
}

offline=()
for argument in "$@"; do
  if [[ "$argument" == --offline ]]; then offline=(--offline); fi
done

TMPDIR="$temporary" UV_PROJECT_ENVIRONMENT="$temporary/venv" run timeout --kill-after=5s 180s \
  uv sync --locked --no-dev --no-editable --no-python-downloads \
  --python "$HOME/.local/opt/uv/bin/python" --project "$project" "${offline[@]}"

PYTHONDONTWRITEBYTECODE=1 run timeout --kill-after=5s 60s "$temporary/venv/bin/workspace-doctor" "$@"

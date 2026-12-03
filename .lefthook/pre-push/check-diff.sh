#!/bin/sh
set -eu

export GIT_NO_LAZY_FETCH=1

while read -r _ local_oid remote_ref remote_oid; do
  case "$remote_ref" in
    refs/heads/*) ;;
    *) continue ;;
  esac
  case "$local_oid" in
    *[!0]*) ;;
    *) continue ;; # Branch deletion.
  esac

  base=$remote_oid
  if ! git cat-file -e "$base^{commit}" 2>/dev/null; then
    # New branches are compared with their fork point from the remote default branch.
    if ! base=$(git merge-base "$local_oid" "refs/remotes/$1/HEAD" 2>/dev/null); then
      # With no known remote base, check only the tip rather than unrelated history.
      git diff-tree --check --no-commit-id --root -r --diff-merges=first-parent "$local_oid" --
      continue
    fi
  fi

  git diff --check --no-ext-diff --no-textconv "$base" "$local_oid" --
done

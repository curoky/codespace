#!/usr/bin/env bats

setup_file() {
  bats_require_minimum_version 1.5.0
}

setup() {
  MACOS_DIR="$(cd "$BATS_TEST_DIRNAME/.." && pwd -P)"
  WORKSPACE_HOME="$(cd "$MACOS_DIR/../remote/workspace/rootfs/home/x" && pwd -P)"
  TEST_ROOT="$(mktemp -d)"
  HOME="$TEST_ROOT/home"
  export HOME
  mkdir -p "$HOME"
}

teardown() {
  rm -rf "$TEST_ROOT"
}

@test "history helper rejects a signed commit with a large message" {
  local source="$TEST_ROOT/source" rewritten="$TEST_ROOT/rewritten" tree commit
  git init --quiet --initial-branch=main "$source"
  tree="$(git -C "$source" mktree </dev/null)"
  commit="$(
    {
      printf 'tree %s\n' "$tree"
      printf '%s\n' 'author AI Test <ai-test@example.invalid> 1735689600 +0000' \
        'committer AI Test <ai-test@example.invalid> 1735689600 +0000' \
        'gpgsig fixture' ''
      awk 'BEGIN { for (i = 0; i < 100000; i++) print "Long commit message" }'
    } | git -C "$source" hash-object -w -t commit --stdin
  )"
  git -C "$source" update-ref HEAD "$commit"

  run "$WORKSPACE_HOME/.codex/skills/rewrite-git-history/scripts/rewrite_dates_in_clone.sh" \
    --repo "$source" --output "$rewritten"
  [ "$status" -eq 1 ]
  [[ "$output" == "signed commit is not supported: $commit" ]]
  [ ! -e "$rewritten" ]
}

@test "history helper rewrites only its disposable clone" {
  run date -d '2026-01-01 + 1 day' +%F
  if [[ "$status" -ne 0 ]]; then
    skip 'GNU date is required'
  fi
  local source="$TEST_ROOT/source" rewritten="$TEST_ROOT/rewritten"
  git init --quiet --initial-branch=main "$source"
  git -C "$source" config user.name 'AI Test'
  git -C "$source" config user.email 'ai-test@example.invalid'
  local revision
  for revision in 1 2 3 4 5 6; do
    printf '%s\n' "$revision" >"$source/revision"
    git -C "$source" add revision
    GIT_AUTHOR_DATE='2025-01-01T00:00:00+0000' GIT_COMMITTER_DATE='2025-01-01T00:00:00+0000' \
      git -C "$source" -c commit.gpgsign=false commit --quiet -m "test(ai): revision $revision"
  done
  local tip tree helper
  tip="$(git -C "$source" rev-parse HEAD)"
  tree="$(git -C "$source" rev-parse 'HEAD^{tree}')"
  helper="$WORKSPACE_HOME/.codex/skills/rewrite-git-history/scripts/rewrite_dates_in_clone.sh"
  run "$helper" --repo "$source" --output "$rewritten" --branch main \
    --start 2026-01-01 --end 2026-01-31 --timezone +0800 --seed 27491 --active-days 2
  [ "$status" -eq 0 ]
  [ "$(git -C "$source" rev-parse HEAD)" = "$tip" ]
  [ -z "$(git -C "$source" status --porcelain)" ]
  [ "$(git -C "$rewritten" rev-parse 'HEAD^{tree}')" = "$tree" ]
  [ "$(git -C "$rewritten" rev-list --count HEAD)" -eq 6 ]
  [ "$(git -C "$rewritten" rev-parse HEAD)" != "$tip" ]
  diff <(git -C "$source" log --reverse --format='%T %an %ae %cn %ce %s') \
    <(git -C "$rewritten" log --reverse --format='%T %an %ae %cn %ce %s')
  git -C "$rewritten" log --reverse --format='%at %ct' |
    awk '$1 != $2 || (NR > 1 && $1 <= previous) { exit 1 } { previous = $1 }'
  local timestamp weekday
  while read -r timestamp; do
    [[ "$timestamp" == 2026-01-*+08:00 ]]
    weekday="$(date -d "$timestamp" +%u)"
    [[ "$weekday" == 6 || "$weekday" == 7 ]]
  done < <(git -C "$rewritten" log --format=%aI)

  run "$helper" --repo "$source" --output "$rewritten"
  [ "$status" -ne 0 ]
  [[ "$output" == *'output already exists'* ]]
  printf 'dirty\n' >"$source/revision"
  run "$helper" --repo "$source" --output "$TEST_ROOT/dirty-output"
  [ "$status" -ne 0 ]
  [[ "$output" == *'source repository has tracked changes'* ]]
  [ ! -e "$TEST_ROOT/dirty-output" ]
  [ "$(git -C "$source" rev-parse HEAD)" = "$tip" ]
  [ "$(<"$source/revision")" = dirty ]
}

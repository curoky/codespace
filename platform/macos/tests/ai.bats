#!/usr/bin/env bats

setup_file() {
  bats_require_minimum_version 1.5.0
}

setup() {
  MACOS_DIR="$(cd "$BATS_TEST_DIRNAME/.." && pwd -P)"
  WORKSPACE_HOME="$(cd "$MACOS_DIR/../container/workspace/rootfs/home/x" && pwd -P)"
  TEST_ROOT="$(mktemp -d)"
  HOME="$TEST_ROOT/home"
  export HOME
  mkdir -p "$HOME"
}

teardown() {
  rm -rf "$TEST_ROOT"
}

@test "AI home links converge per entry and preserve unrelated assets" {
  local editor
  for editor in .codex .gemini/config .trae .trae-cn; do
    mkdir -p "$HOME/$editor/skills/.system" "$HOME/$editor/skills/user-installed" \
      "$HOME/$editor/skills/refactor"
    printf 'system\n' >"$HOME/$editor/skills/.system/keep"
    printf 'user\n' >"$HOME/$editor/skills/user-installed/keep"
    printf 'stale\n' >"$HOME/$editor/skills/refactor/stale"
  done
  mkdir -p "$HOME/.gemini/config/rules"
  printf '{}\n' >"$HOME/.gemini/config/mcp_config.json"
  printf 'custom\n' >"$HOME/.gemini/config/rules/custom.md"
  for editor in .trae .trae-cn; do
    mkdir -p "$HOME/$editor/user_rules" "$HOME/$editor/rules" "$HOME/$editor/plugins/custom"
    printf 'custom\n' >"$HOME/$editor/user_rules/custom.md"
    printf 'other\n' >"$HOME/$editor/rules/other.md"
    printf 'plugin\n' >"$HOME/$editor/plugins/custom/keep"
  done
  mkdir -p "$HOME/.codex/rules" "$HOME/.codex/plugins/custom"
  printf 'custom\n' >"$HOME/.codex/rules/custom.rules"
  printf 'plugin\n' >"$HOME/.codex/plugins/custom/keep"

  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]
  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]
  for editor in .codex .gemini/config .trae .trae-cn; do
    [ ! -L "$HOME/$editor/skills" ]
    [ "$(<"$HOME/$editor/skills/.system/keep")" = system ]
    [ "$(<"$HOME/$editor/skills/user-installed/keep")" = user ]
    [ ! -e "$HOME/$editor/skills/refactor/stale" ]
  done
  [ ! -L "$HOME/.gemini/config" ]
  cmp "$HOME/.gemini/config/mcp_config.json" \
    "$WORKSPACE_HOME/.gemini/config/mcp_config.json"
  [ "$(<"$HOME/.gemini/config/rules/custom.md")" = custom ]
  for editor in .trae .trae-cn; do
    [ ! -L "$HOME/$editor/user_rules" ]
    [ "$(<"$HOME/$editor/user_rules/custom.md")" = custom ]
    [ "$(<"$HOME/$editor/rules/other.md")" = other ]
    [ "$(<"$HOME/$editor/plugins/custom/keep")" = plugin ]
  done
  [ "$(<"$HOME/.codex/rules/custom.rules")" = custom ]
  [ "$(<"$HOME/.codex/plugins/custom/keep")" = plugin ]
}

@test "history helper rewrites only its disposable clone" {
  run date -d '2026-01-01 + 1 day' +%F
  if [[ "$status" -ne 0 ]]; then
    skip 'GNU date is required; native full-install CI repeats this test after binman'
  fi
  run "$MACOS_DIR/maintenance/home-links.sh"
  [ "$status" -eq 0 ]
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
  helper="$HOME/.codex/skills/rewrite-git-history/scripts/rewrite_dates_in_clone.sh"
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

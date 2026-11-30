#!/usr/bin/env bats

setup() {
  MACOS_DIR="$(cd "$BATS_TEST_DIRNAME/.." && pwd -P)"
  WORKSPACE_HOME="$(cd "$MACOS_DIR/../container/workspace/rootfs/home/x" && pwd -P)"
  export HOME="$BATS_TEST_TMPDIR/home"
  mkdir -p "$HOME/.bazelrc" "$HOME/.codex/skills/user-installed"
}

@test "home links replace declared targets without following symlinks or overwriting user assets" {
  printf 'stale\n' >"$HOME/.bazelrc/stale"
  printf 'private-token\n' >"$BATS_TEST_TMPDIR/private"
  ln -s "$BATS_TEST_TMPDIR/private" "$HOME/.npmrc"
  printf 'user-skill\n' >"$HOME/.codex/skills/user-installed/keep"
  cp "$WORKSPACE_HOME/.npmrc" "$BATS_TEST_TMPDIR/source"

  local _
  for _ in 1 2; do
    run "$MACOS_DIR/maintenance/home-links.sh"
    [ "$status" -eq 0 ]
    [[ "$output" != *private-token* ]]
    [ "$HOME/.bazelrc" -ef "$WORKSPACE_HOME/.bazelrc" ]
    [ ! -L "$HOME/.npmrc" ]
    cmp "$HOME/.npmrc" "$BATS_TEST_TMPDIR/source"
    [ "$(<"$BATS_TEST_TMPDIR/private")" = private-token ]
    [ "$(<"$HOME/.codex/skills/user-installed/keep")" = user-skill ]
    if [[ "$OSTYPE" == darwin* ]]; then
      [ "$(/usr/bin/stat -f %Lp "$HOME/.npmrc")" = 600 ]
    else
      [ "$(stat -c %a "$HOME/.npmrc")" = 600 ]
    fi
    printf 'local-edit\n' >"$HOME/.npmrc"
    cmp "$WORKSPACE_HOME/.npmrc" "$BATS_TEST_TMPDIR/source"
  done
}

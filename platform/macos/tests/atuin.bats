#!/usr/bin/env bats

setup_file() {
  bats_require_minimum_version 1.5.0
}

setup() {
  TEST_ROOT="$(mktemp -d)"
  export HOME="$TEST_ROOT/home"
  export TEST_EVENTS="$TEST_ROOT/events"
  export TEST_CREDENTIALS='test-user/test password/key/with slashes'
  mkdir -p "$HOME" "$TEST_ROOT/bin" \
    "$TEST_ROOT/platform/macos/maintenance" \
    "$TEST_ROOT/platform/container/workspace/tools/csecret"
  cp "$BATS_TEST_DIRNAME/../maintenance/atuin-login.sh" \
    "$TEST_ROOT/platform/macos/maintenance/atuin-login.sh"

  cat >"$TEST_ROOT/platform/container/workspace/tools/csecret/csecret.sh" <<'EOF'
#!/usr/bin/env bash
[[ "$#" == 2 && "$1" == get && "$2" == atuin_credentials ]] || exit 2
[[ "${TEST_CSECRET_STATUS:-0}" == 0 ]] || exit "$TEST_CSECRET_STATUS"
printf '%s' "$TEST_CREDENTIALS"
EOF
  cat >"$TEST_ROOT/bin/atuin" <<'EOF'
#!/usr/bin/env bash
printf 'atuin invoked\n' >>"$TEST_EVENTS"
[[ "$#" == 3 && "$1" == login && "$2" == --username && "$3" == test-user ]] || exit 2
[[ "$ATUIN_PASSWORD" == 'test password' && "$ATUIN_ENCRYPTION_KEY" == 'key/with slashes' ]] || exit 3
exit "${TEST_ATUIN_STATUS:-0}"
EOF
  chmod +x "$TEST_ROOT/bin/atuin" \
    "$TEST_ROOT/platform/container/workspace/tools/csecret/csecret.sh"
  export PATH="$TEST_ROOT/bin:$PATH"
}

teardown() {
  rm -rf "$TEST_ROOT"
}

@test "Atuin login reads csecret and passes password and complete key through environment" {
  run "$TEST_ROOT/platform/macos/maintenance/atuin-login.sh"

  [ "$status" -eq 0 ]
  [ -z "$output" ]
  [ "$(cat "$TEST_EVENTS")" = 'atuin invoked' ]
}

@test "Atuin login rejects malformed or empty credential fields before login" {
  local credentials
  for credentials in '' 'username' 'username/password' '/password/key' 'username//key' 'username/password/'; do
    export TEST_CREDENTIALS="$credentials"
    run "$TEST_ROOT/platform/macos/maintenance/atuin-login.sh"

    [ "$status" -eq 1 ]
    [ "$output" = 'error: atuin_credentials must contain username/password/encryption-key' ]
    [ ! -e "$TEST_EVENTS" ]
  done
}

@test "Atuin login stops when csecret fails" {
  export TEST_CSECRET_STATUS=7
  run "$TEST_ROOT/platform/macos/maintenance/atuin-login.sh"

  [ "$status" -eq 7 ]
  [ -z "$output" ]
  [ ! -e "$TEST_EVENTS" ]
}

@test "Atuin login validates credentials before reporting a missing executable" {
  rm "$TEST_ROOT/bin/atuin"
  ln -s /bin/bash "$TEST_ROOT/bin/bash"
  ln -s /usr/bin/dirname "$TEST_ROOT/bin/dirname"

  run -1 env PATH="$TEST_ROOT/bin" TEST_CREDENTIALS='username/password/' \
    "$TEST_ROOT/platform/macos/maintenance/atuin-login.sh"

  [ "$status" -eq 1 ]
  [ "$output" = 'error: atuin_credentials must contain username/password/encryption-key' ]
  [ ! -e "$TEST_EVENTS" ]

  run -127 env PATH="$TEST_ROOT/bin" TEST_CREDENTIALS='test-user/test password/key/with slashes' \
    "$TEST_ROOT/platform/macos/maintenance/atuin-login.sh"

  [ "$status" -eq 127 ]
  [[ "$output" == *'atuin: command not found'* ]]
  [[ "$output" != *'test password'* && "$output" != *'key/with slashes'* ]]
  [ ! -e "$TEST_EVENTS" ]
}

@test "Atuin login preserves authentication failure status" {
  export TEST_ATUIN_STATUS=9
  run "$TEST_ROOT/platform/macos/maintenance/atuin-login.sh"

  [ "$status" -eq 9 ]
  [ -z "$output" ]
  [ "$(cat "$TEST_EVENTS")" = 'atuin invoked' ]
}

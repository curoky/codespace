#!/usr/bin/env bats

setup() {
  export_script="$BATS_TEST_DIRNAME/../export-wsl.sh"
  cd "$BATS_TEST_TMPDIR" || return
  export CONTAINER_ENGINE="$PWD/engine" ENGINE_LOG="$PWD/engine.log"
  mkdir rootfs
  printf 'distribution config\n' >rootfs/wsl.conf
  tar -cf rootfs.tar -C rootfs .

  cat >"$CONTAINER_ENGINE" <<'EOF'
#!/bin/sh
set -eu
printf '%s\n' "$*" >>"$ENGINE_LOG"
case "$*" in
  'create '*) printf 'container-id\n' ;;
  'export container-id') cat rootfs.tar; exit "${EXPORT_STATUS:-0}" ;;
  'rm -f container-id') ;;
  *) exit 2 ;;
esac
EOF
  chmod +x "$CONTAINER_ENGINE"
}

@test "export flattens the Ubuntu Workspace image to a gzip tar and removes the container" {
  run "$export_script"
  [ "$status" -eq 0 ]
  [ "$(gzip -dc codespace.wsl | tar -xOf - ./wsl.conf)" = 'distribution config' ]
  [ "$(<"$ENGINE_LOG")" = "$(printf '%s\n' \
    'create ghcr.io/curoky/codespace:workspace-ubuntu26.04' \
    'export container-id' 'rm -f container-id')" ]
}

@test "install instructions use an explicit WSL 2 distribution name and quote the output path" {
  run "$export_script" test-image 'custom output.wsl'
  [ "$status" -eq 0 ]
  [ -f 'custom output.wsl' ]
  [[ "$output" == *'wsl --install --from-file "custom output.wsl" --name codespace --version 2'* ]]
  [[ "$output" == *'wsl --import codespace <InstallDir> "custom output.wsl" --version 2'* ]]
}

@test "export propagates an engine failure and still removes the container" {
  export EXPORT_STATUS=42
  run "$export_script" test-image 'custom output.wsl'
  [ "$status" -eq 42 ]
  [ "$(<"$ENGINE_LOG")" = "$(printf '%s\n' \
    'create test-image' 'export container-id' 'rm -f container-id')" ]
}

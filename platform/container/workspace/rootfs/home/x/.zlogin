if [[ -o interactive && -n ${SSH_CONNECTION-} && -r /run/s6/container_environment/CODESPACE_OPEN_PATH ]]; then
  cd "$(< /run/s6/container_environment/CODESPACE_OPEN_PATH)"
fi

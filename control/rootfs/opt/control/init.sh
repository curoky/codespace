#!/bin/sh
# Decrypt and validate the runtime files before starting the Control services.
set -eu
umask 077

key=${CODESPACE_WORKSPACE_KEY:?set CODESPACE_WORKSPACE_KEY to unlock Control}
unset CODESPACE_WORKSPACE_KEY
mkdir -p /tmp/codespace
printf '%s' "$key" | /opt/csecret/csecret.sh --passphrase-stdin decrypt-file \
  /opt/control/config.yaml.gpg /tmp/codespace/config.yaml
printf '%s' "$key" | /opt/csecret/csecret.sh --passphrase-stdin decrypt-file \
  /opt/csecret/secrets.json.gpg /tmp/codespace/secrets.json
unset key

python - <<'PY'
from control.shared.config import load_config
from control.web.credentials import load_tokens

load_tokens(load_config().required_providers())
PY

if [ "${1-}" = validate ]; then
  exit 0
fi

mkdir -p /tmp/codespace/services
cp -R /etc/s6/services/. /tmp/codespace/services/
exec s6-svscan /tmp/codespace/services

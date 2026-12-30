#!/bin/sh
# Decrypt the runtime files, then print the port plan or start the Control services.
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

if [ "${1-}" = ports ]; then
  exec python /opt/control/ports.py
fi
python /opt/control/ports.py >/dev/null

mkdir -p /tmp/codespace/services
cp -R /opt/control/services/. /tmp/codespace/services/
exec s6-svscan /tmp/codespace/services

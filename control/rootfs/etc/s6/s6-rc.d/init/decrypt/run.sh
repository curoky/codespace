#!/bin/sh
set -eu
umask 077

mkdir -p /tmp/codespace
/opt/csecret/csecret.sh decrypt-file \
  /opt/control/config.yaml.gpg /tmp/codespace/config.yaml
/opt/csecret/csecret.sh decrypt-file \
  /opt/csecret/secrets.json.gpg /tmp/codespace/secrets.json

#!/bin/sh
set -eu
umask 077

mkdir -p /run/control
/opt/csecret/csecret.sh decrypt-file \
  /opt/control/deployment.yaml.gpg /run/control/deployment.yaml
/opt/csecret/csecret.sh decrypt-file \
  /opt/csecret/secrets.json.gpg /run/control/secrets.json

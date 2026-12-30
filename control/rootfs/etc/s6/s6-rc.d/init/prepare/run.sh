#!/bin/sh
set -eu
umask 077

mkdir -p /run/control
ln -s /mnt/macos-tmp/krb5_ccache /tmp/krb5_ccache

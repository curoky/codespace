#!/usr/bin/env bash
set -euo pipefail

download_url=$(/home/x/.local/opt/csecret/csecret.sh get traecli_download_curl)
curl -fsSL "$download_url" | sh

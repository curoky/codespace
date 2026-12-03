#!/usr/bin/env bash
set -euo pipefail

download_url=$(/home/x/.local/bin/csecret get traecli_download_curl)
curl -fsSL "$download_url" | /bin/sh

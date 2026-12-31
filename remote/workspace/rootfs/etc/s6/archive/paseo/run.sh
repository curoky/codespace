#!/usr/bin/env bash
# Manual only: install the CLI on the workspace user's PATH before starting.
# With no port publication, the native configuration listens only on loopback.
# 原生 ~/.paseo/config.json 拥有监听、relay、Web UI 与语音开关；不加环境覆盖遮蔽 Web UI 修改。
# 语音默认关闭，按需启用以避免自动下载模型；配置变更按原生要求 reload/restart。
# Codex app-server 不接受 -p；JSON 中的 CODEX_HOME 与 T3 共用 LLMBox profile/rules/skills
# 和 Codex 状态，不继承 base config。HOME 不变，token helper 仍复用原凭据。
set -euo pipefail

# shellcheck source-path=SCRIPTDIR source=../../../../profile.d/app.sh
source /etc/profile.d/app.sh

if ! paseo_bin="$(type -P paseo)"; then
  printf '%s\n' 'Paseo is not installed on the workspace PATH' >&2
  exit 1
fi

PASEO_PASSWORD="$(/opt/csecret/csecret.sh get paseo_password)"
export PASEO_PASSWORD
exec "$paseo_bin" daemon run

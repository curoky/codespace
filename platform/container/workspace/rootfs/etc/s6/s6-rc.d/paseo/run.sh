#!/usr/bin/env bash
# 原生 ~/.paseo/config.json 拥有监听、relay、Web UI 与语音开关；不加环境覆盖遮蔽 Web UI 修改。
# 语音默认关闭，按需启用以避免自动下载模型；配置变更按原生要求 reload/restart。
# Codex app-server 不接受 -p；JSON 中的 CODEX_HOME 与 T3 共用 LLMBox profile/rules/skills
# 和 Codex 状态，不继承 base config。HOME 不变，token helper 仍复用原凭据。
set -euo pipefail

# shellcheck source-path=SCRIPTDIR source=../../../profile.d/app.sh
source /etc/profile.d/app.sh

PASEO_PASSWORD="$(/home/x/.local/bin/csecret get paseo_password)"
export PASEO_PASSWORD
# Match Paseo's own trimming so a blank secret cannot disable authentication.
if ! node -e 'if (!process.env.PASEO_PASSWORD?.trim()) process.exit(1)'; then
  printf '%s\n' 'Paseo requires a nonblank paseo_password secret' >&2
  exit 1
fi
exec /home/x/.local/opt/node/tools/bin/paseo daemon run

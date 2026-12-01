#!/usr/bin/env bash
# 原生 ~/.paseo/config.json 拥有监听、relay、Web UI 与语音开关；不加环境覆盖遮蔽 Web UI 修改。
# 语音默认关闭，按需启用以避免自动下载模型；配置变更按原生要求 reload/restart。
# Codex app-server 不接受 -p；JSON 中的 CODEX_HOME 与 T3 共用 LLMBox profile/rules/skills
# 和 Codex 状态，不继承 base config。HOME 不变，token helper 仍复用原凭据。
set -euo pipefail

# shellcheck source-path=SCRIPTDIR source=../../../../profile.d/app.sh
source /etc/profile.d/app.sh

PASEO_PASSWORD="$(/home/x/.local/bin/csecret get paseo_password)"
export PASEO_PASSWORD
# Match ECMAScript whitespace; literal UTF-8 sequences avoid locale-dependent character classes.
if [[ "$PASEO_PASSWORD" == *([$'\t\n\v\f\r ']|$'\xc2\xa0'|$'\xe1\x9a\x80'|$'\xe2\x80\x80'|$'\xe2\x80\x81'|$'\xe2\x80\x82'|$'\xe2\x80\x83'|$'\xe2\x80\x84'|$'\xe2\x80\x85'|$'\xe2\x80\x86'|$'\xe2\x80\x87'|$'\xe2\x80\x88'|$'\xe2\x80\x89'|$'\xe2\x80\x8a'|$'\xe2\x80\xa8'|$'\xe2\x80\xa9'|$'\xe2\x80\xaf'|$'\xe2\x81\x9f'|$'\xe3\x80\x80'|$'\xef\xbb\xbf') ]]; then
  printf '%s\n' 'Paseo requires a nonblank paseo_password secret' >&2
  exit 1
fi
exec /home/x/.local/opt/node/tools/bin/paseo daemon run

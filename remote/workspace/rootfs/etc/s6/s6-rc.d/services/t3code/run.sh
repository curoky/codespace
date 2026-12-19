#!/usr/bin/env bash
# 受管设置由 /etc/t3code/policy.json 锁定，随 image rebuild 更新。
# ~/.t3 与 Codex 会话/SQLite 数据由独立 bind 持久化，不遮蔽 image 内的
# LLMBox profile/rules/skills 链接，不在 ~/.t3 内装配 Codex home。
# 不覆盖 T3 settings、认证、历史或 worktrees。HOME 不变，LLMBox helper 复用原凭据。
set -euo pipefail
umask 077

# shellcheck source-path=SCRIPTDIR source=../../../../profile.d/app.sh
source /etc/profile.d/app.sh

# s6 clears the OCI environment; prefer an explicit label, falling back to container hostname.
if [[ -f /run/s6/container_environment/T3CODE_ENVIRONMENT_LABEL ]]; then
  T3CODE_ENVIRONMENT_LABEL=$(cat /run/s6/container_environment/T3CODE_ENVIRONMENT_LABEL)
elif [[ -z "${T3CODE_ENVIRONMENT_LABEL:-}" ]]; then
  T3CODE_ENVIRONMENT_LABEL=$(hostname)
fi
export T3CODE_ENVIRONMENT_LABEL

if [[ ! -s /home/x/.codex/llmbox.config.toml || ! -s /home/x/.codex/llmbox.auth.json ]]; then
  printf '%s\n' 'T3 Code requires the codex-llmbox-init configuration and credentials' >&2
  exit 1
fi

# An unmanaged `serve` prints a pairing token to stdout. Never put it in service logs;
# stderr stays in s6.t3code.log and native diagnostics stay in ~/.t3/userdata/logs.
# Pair on demand through `/opt/codespace/bin/workspace pair-t3` or `t3 pair`; s6 owns start/stop.
# Listen on all container interfaces for Host SSH forwarding; keep native pairing auth.
exec /home/x/.local/opt/t3code/t3 serve --host 0.0.0.0 --port 8040 --base-dir /home/x/.t3 >/dev/null

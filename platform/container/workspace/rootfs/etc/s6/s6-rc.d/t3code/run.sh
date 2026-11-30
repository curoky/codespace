#!/usr/bin/env bash
# policy.json 固定受管 Codex 入口，其余原生默认值可由 Web UI 覆盖；更新由 image rebuild 拥有。
# ~/.t3 由控制面声明的 bind 持久化；只刷新独立 CODEX_HOME 内这三个受管链接，不复制凭据，
# 不覆盖 T3 settings、认证、历史或 worktrees。HOME 不变，LLMBox helper 复用原凭据。
set -euo pipefail
umask 077

# shellcheck source-path=SCRIPTDIR source=../../../profile.d/app.sh
source /etc/profile.d/app.sh

if [[ ! -s /home/x/.codex/llmbox.config.toml || ! -s /home/x/.codex/llmbox.auth.json ]]; then
  printf '%s\n' 'T3 Code requires the custom-job LLMBox configuration and credentials' >&2
  exit 1
fi

mkdir -p /home/x/.t3/codex
ln -sfnT /home/x/.codex/llmbox.config.toml /home/x/.t3/codex/config.toml
ln -sfnT /home/x/.codex/AGENTS.md /home/x/.t3/codex/AGENTS.md
ln -sfnT /home/x/.codex/skills /home/x/.t3/codex/skills

# An unmanaged `serve` prints a pairing token to stdout. Never put it in service logs;
# stderr stays in s6.t3code.log and native diagnostics stay in ~/.t3/userdata/logs.
# Pair explicitly from a terminal with `t3 pair`; s6 owns start/stop, not `t3 service`.
# Listen beyond loopback for container port publication; keep native pairing auth.
exec /home/x/.local/bin/t3 serve --host 0.0.0.0 --port 8040 --base-dir /home/x/.t3 >/dev/null

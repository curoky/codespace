---
name: use-secrets
description: 使用 csecret 读取个人凭据；用户明确要求维护时更新加密的 JSON、启动脚本或独立密文。
---

# Use Secrets

- 日常用 `/opt/csecret/csecret.sh get KEY`（Workspace）或 `~/.local/bin/csecret get KEY`
  （macOS）。输出原始 value，不追加换行；不读取维护明文或展示真实凭据。
  Linux key 来自 `/run/secrets/codespace_workspace_key`；macOS 来自
  同一 checkout 的 `control/config.yaml` 的 `secrets.codespace_workspace_key`，缺失时停止。
- 仅用户明确要求维护时，在仓库的 `tools/csecret/`
  执行 `./csecret.sh decrypt`，编辑 `secrets.json`，再执行 `./csecret.sh encrypt`。
  数据为平铺字符串对象，条目名用小写 snake_case，按所属项目或工具加前缀；只提交密文，不提交明文或 key。
- 维护 Workspace 启动脚本时，在同目录编辑 `startup.sh`（已存在密文时先运行
  `./csecret.sh decrypt startup.sh`），再执行 `./csecret.sh encrypt startup.sh`，只提交
  `startup.sh.gpg`。重建后由 `csecret-startup` 在容器和 WSL 启动时以 `x` 在 `/home/x` 执行。
  `--hosts` 模式只输出逐行的 blackhole 域名，由 root helper 校验并向 `/etc/hosts` 追加缺失的映射。
  脚本不依赖交互式 profile，须可重复运行，且不得向 s6 日志输出凭据。
- Linux 密文更新后须重建 image 或同步副本，Codespace token 更新后须重启控制面。
- SSH 轮换：在仓库外生成 Ed25519 密钥，用 `tools/csecret/csecret.sh encrypt-file INPUT OUTPUT`
  更新 Workspace rootfs 中的 `etc/ssh/ssh_host_ed25519_key.gpg` 和
  `home/x/.ssh/workspace_login_key_ed25519.gpg`。核对 `known_hosts` 的 `codespace` 条目匹配主机公钥，
  `etc/ssh/authorized_keys/x` 匹配登录公钥，清理临时明文。轮换时协调所有 Workspace 重建与
  macOS 登录私钥更新；两端未同步时严格校验会拒绝连接。
- LLMBox 重新 login 后，将 `~/.codex/llmbox.auth.json` 的 `access_token` 和
  `expires_at`（UTC RFC3339）一起回存。Workspace 从 `startup.sh` 的 `--llmbox`
  入口发布 profile/auth；更新 `init_llmbox` 中的值后重新加密 `startup.sh.gpg` 并同步，
  否则重启会恢复旧凭据。macOS 维护流程仍从 JSON 密文读取 `llmbox_access_token` 和
  `llmbox_expires_at`，两边都使用新凭据时须分别更新。
  不存完整 auth JSON，不把凭据放进命令参数。

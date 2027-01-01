---
name: use-secrets
description: 使用 csecret 读取个人凭据；用户明确要求维护时更新加密的 JSON、启动脚本或独立密文。
---

# Use Secrets

- 日常用 `csecret.sh get KEY` 读取凭据；输出原始字符串且不追加换行。
  不直接读取维护明文，不向终端、日志或命令参数输出真实凭据。
  口令来源与首次恢复约定见 Codespace 的 `tools/csecret/AGENTS.md`；Control 启动解密约定见
  `control/AGENTS.md` 中的 Startup and credentials。
  通过 `gh` 访问私有仓库或执行 Actions 写操作时，按 `use-github` skill 选择对应的 `github_token_*`。
- 仅用户明确要求维护时，在仓库的 `tools/csecret/` 执行 `task decrypt`，编辑
  `secrets.json`，再执行 `task encrypt`。两个任务处理完整 JSON（含 `codespace_workspace_key`），
  数据为平铺字符串对象，条目名用小写 snake_case 并按所属项目或工具加前缀；只提交密文，不提交明文。
- Claude Code 凭据用 `claude setup-token` 生成，写入 `claude_code_oauth_token` 后重新加密。
  Workspace 和 WSL 启动时由 `claude-login` 写入 `~/.claude/settings.json` 的
  `env.CLAUDE_CODE_OAUTH_TOKEN`，保留其他用户设置。
- 独立文件用 `csecret.sh decrypt-file FILE.gpg` 和 `csecret.sh encrypt-file FILE` 在原目录维护。
  Workspace 启动密文按消费者放在 `remote/workspace/rootfs/etc/s6/s6-rc.d/` 下：
  `init/hosts-init/hosts.txt.gpg`、`init/extra-init/extra-init.sh.gpg`、
  `auth/codex-llmbox-init/llmbox-init.sh.gpg`。各 job 运行时解密到密文旁，s6 停止时不删除。
  `hosts-init` 将原 `/etc/hosts` 备份为 `/etc/hosts.bk`，再追加 `hosts.txt` 的内容，不去重。
  `hosts.txt` 可以只包含要追加的映射。`extra-init` 按需启动，以 `x` 执行自己的脚本。
  启动脚本加密前用 `bash -n` 校验，不依赖交互式 profile，须可重复运行，且不得向 s6 日志输出凭据。
- 密文更新后，受影响的容器镜像须重建或同步副本；更新 provider token 后部署新 Control 镜像。
  向 Host 分发 Workspace key 运行 `task control:maintenance -- sync-secrets`（默认预览，
  执行加 `--apply`）。编辑控制面配置时，按 `control/deployment.example.yaml` 的命令解密
  `control/deployment.yaml.gpg`，不入 Git。
- SSH 客户端登录密钥轮换：在仓库外生成 Ed25519 密钥，将加密私钥保存到
  `remote/workspace/rootfs/home/x/.ssh/workspace_login_key_ed25519.gpg`，将公钥写入
  `remote/workspace/rootfs/etc/ssh/authorized_keys/x`。清理临时明文，重建 Workspace 并刷新本机登录私钥。
  Workspace host key 随容器重建轮换，由控制面登记新公钥。
- `llmbox-init.sh.gpg` 用于发布 Codex LLMBox profile/auth。
  LLMBox 重新 login 后，将 `~/.codex/llmbox.auth.json` 的 `access_token` 和
  `expires_at`（UTC RFC3339）一起回存脚本并重新加密，再同步到消费环境。
  装配会用密文覆盖本机 auth；OAuth 登录参数由 JSON 密文提供，不存完整 auth JSON，不把凭据放进命令参数。

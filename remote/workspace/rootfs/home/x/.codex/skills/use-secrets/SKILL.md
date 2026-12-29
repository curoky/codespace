---
name: use-secrets
description: 使用 csecret 读取个人凭据；用户明确要求维护时更新加密的 JSON、启动脚本或独立密文。
---

# Use Secrets

- 日常用 `csecret.sh get KEY`（Workspace）或 `~/workspace/codespace/tools/csecret/csecret.sh get KEY`（macOS）。
  输出原始字符串，不追加换行；不读取维护明文或展示真实凭据。
  Workspace（含 WSL）只读 `/run/secrets/codespace_workspace_key`；macOS 只读脚本真实路径旁
  `tools/csecret/secrets.json` 中的 `codespace_workspace_key`。
  明文 JSON 保留在 checkout，Git 和 Home 装配排除该文件。只有私有 Control 镜像按
  Codespace 的 `control/DESIGN.md` 内置完整的 `tools/csecret/secrets.json` 和 `control/config.yaml`。
  其他镜像只分发密文，日志与命令参数排除真实凭据。
  通过 `gh` 访问私有仓库或执行 Actions 写操作时，按 `use-github` skill 选择对应的 `github_token_*`。
- 仅用户明确要求维护时，在仓库的 `tools/csecret/` 执行 `task decrypt`，编辑
  `secrets.json`，再执行 `task encrypt`。两个任务处理完整 JSON，包括 `codespace_workspace_key`。
  macOS 首次恢复时先从可信备份准备一个权限为 `0600`、仅含该 key 的本地 `secrets.json`；
  `task decrypt` 认证通过后会以完整 JSON 替换它。密文中的口令不能用来首次解锁自身。
  数据为平铺字符串对象，条目名用小写 snake_case，按所属项目或工具加前缀；只提交密文，不提交明文。
- 独立文件用 `csecret.sh decrypt-file FILE.gpg` 和 `csecret.sh encrypt-file FILE` 在原目录维护
  （macOS 直接指定仓库脚本的路径）。
  Workspace 启动密文按消费者放在 `remote/workspace/rootfs/etc/s6/s6-rc.d/` 下：
  `init/hosts-init/hosts.txt.gpg`、`init/extra-init/extra-init.sh.gpg`、
  `auth/codex-llmbox-init/llmbox-init.sh.gpg`。各 job 运行时解密到密文旁，s6 停止时不删除。
  `hosts-init` 将原 `/etc/hosts` 备份为 `/etc/hosts.bk`，再追加 `hosts.txt` 的内容，不去重。
  `hosts.txt` 可以只包含要追加的映射。`extra-init` 按需启动，以 `x` 执行自己的脚本。
  启动脚本加密前用 `bash -n` 校验，不依赖交互式 profile，须可重复运行，且不得向 s6 日志输出凭据。
- Linux 密文更新后须重建 image 或同步副本。控制面读取本地 `tools/csecret/secrets.json`：
  更新 provider token 后重建并替换私有 Control 镜像。向 Host 分发 Workspace key 使用
  `POST /api/maintenance/secrets/sync`，
  默认仅预览，执行时提交 JSON `{"apply":true}`。首次准备控制面配置时，按 checkout 中
  `control/config.example.yaml` 的命令用同一个 Workspace key 解密
  `control/config.yaml.gpg`，不入 Git。
- SSH 客户端登录密钥轮换：在仓库外生成 Ed25519 密钥，将加密后的私钥保存到
  `home/x/.ssh/workspace_login_key_ed25519.gpg`，将登录公钥写入 `etc/ssh/authorized_keys/x`。
  清理临时明文，协调 Workspace 重建与 macOS 登录私钥更新。Workspace host key 随容器重建轮换，
  由控制面登记新公钥。
- Workspace 启动和 macOS 维护共用 `llmbox-init.sh.gpg` 发布 profile/auth。
  LLMBox 重新 login 后，将 `~/.codex/llmbox.auth.json` 的 `access_token` 和
  `expires_at`（UTC RFC3339）一起回存脚本，再重新加密并同步到 Workspace。
  装配会用密文里的凭据覆盖本机 auth。OAuth 登录参数由 JSON 密文提供。
  不存完整 auth JSON，不把凭据放进命令参数。

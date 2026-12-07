---
name: use-secrets
description: 使用 csecret 读取个人凭据；用户明确要求维护时更新加密的 JSON、启动脚本或独立密文。
---

# Use Secrets

- 日常用 `csecret.sh get KEY`（Workspace）或 `~/workspace/codespace/tools/csecret/csecret.sh get KEY`（macOS）。
  输出原始字符串，不追加换行；不读取维护明文或展示真实凭据。
  优先用进程环境里的 `CODESPACE_WORKSPACE_KEY`；标准 Workspace 的 `/opt/csecret/csecret.sh`
  其次直接读取 Podman secret 挂载。
  其他场景在 `csecret.sh` 的真实路径旁用本地 `secrets.json` 保存
  `codespace_workspace_key`；macOS 路径为 checkout 的 `tools/csecret/secrets.json`。
  不链接到 Home、不入 Git 或镜像，不在日志或命令参数中传递真实凭据。
- 仅用户明确要求维护时，在仓库的 `tools/csecret/` 执行 `task decrypt`，编辑
  `secrets.json`，再执行 `task encrypt`。首次没有本地明文时，用环境变量或 Workspace 挂载提供口令。
  两个任务处理完整 JSON，包括 `codespace_workspace_key`；密文中的口令不能用来首次解锁自身。
  数据为平铺字符串对象，条目名用小写 snake_case，按所属项目或工具加前缀；只提交密文，不提交明文。
- 独立文件用 `csecret.sh decrypt-file FILE.gpg` 和 `csecret.sh encrypt-file FILE` 在原目录维护
  （macOS 直接指定仓库脚本的路径）。
  Workspace 启动密文按消费者放在 `remote/workspace/rootfs/etc/s6/s6-rc.d/` 下：
  `init/hosts-init/hosts.txt.gpg`、`init/extra-init/extra-init.sh.gpg`、
  `auth/codex-llmbox-init/llmbox-init.sh.gpg`。各 job 在容器和 WSL 启动时解密到密文旁，
  s6 停止时不删除。
  `hosts-init` 将原 `/etc/hosts` 备份为 `/etc/hosts.bk`，再追加 `hosts.txt` 的内容，不去重。
  `hosts.txt` 可以只包含要追加的映射。`extra-init` 不等待 hosts 更新，以 `x` 执行自己的脚本。
  启动脚本加密前用 `bash -n` 校验，不依赖交互式 profile，须可重复运行，且不得向 s6 日志输出凭据。
- Linux 密文更新后须重建 image 或同步副本。控制面读取本地 `tools/csecret/secrets.json`：
  更新 provider token 后须重启；向 Host 分发 Workspace key 使用 `task secrets:sync`，
  默认仅预览，应用须加 `-- --apply`。首次准备控制面配置时，按 checkout 中
  `control/config.example.yaml` 的命令用 macOS Keychain 解密
  `control/config.yaml.gpg`，不入 Git。
- SSH 轮换：在仓库外生成 Ed25519 密钥，用 `encrypt-file FILE` 加密后只将密文写入
  Workspace rootfs 中的 `etc/ssh/ssh_host_ed25519_key.gpg` 和
  `home/x/.ssh/workspace_login_key_ed25519.gpg`。核对 `known_hosts` 的 `codespace` 条目匹配主机公钥，
  `etc/ssh/authorized_keys/x` 匹配登录公钥，清理临时明文。轮换时协调所有 Workspace 重建与
  macOS 登录私钥更新；两端未同步时严格校验会拒绝连接。
- LLMBox 重新 login 后，将 `~/.codex/llmbox.auth.json` 的 `access_token` 和
  `expires_at`（UTC RFC3339）一起回存。Workspace 由 `llmbox-init.sh` 发布 profile/auth；
  更新其中的值后重新加密 `llmbox-init.sh.gpg` 并同步，
  否则重启会恢复旧凭据。macOS 维护流程仍从 JSON 密文读取 `llmbox_access_token` 和
  `llmbox_expires_at`，两边都使用新凭据时须分别更新。
  不存完整 auth JSON，不把凭据放进命令参数。

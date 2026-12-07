# Csecret

## Scope

[离线 secret CLI](csecret.sh) 只读查询加密 JSON，也可加解密独立文件。
维护流程见 [use-secrets](../../remote/workspace/rootfs/home/x/.codex/skills/use-secrets/SKILL.md)。

## Key Contracts

- KV 运行时只有 `get KEY`。条目为字符串，使用小写 snake_case 和项目或工具前缀。
- 优先读进程环境变量 `CODESPACE_WORKSPACE_KEY`；Workspace 安装版
  `/opt/csecret/csecret.sh` 其次读取 Podman 挂载的 `/run/secrets/codespace_workspace_key`。
  最后读取脚本真实路径旁的 `secrets.json` 中的 `codespace_workspace_key`。
  该 JSON 不链接到 Home，不入 Git 或镜像。
- `task decrypt` 和 `task encrypt` 处理完整 JSON，包含 `codespace_workspace_key`。
  首次没有本地明文时仍需从环境变量或 Workspace secret 挂载提供口令。
- 只读写 GnuPG AES-256-OCB（AEAD）密文；macOS 与 Workspace 的 GnuPG 都须支持 OCB。
- key 只经内存/stdin 传给 GPG；`get` 认证完整密文后才输出值，不落地明文。明文（含口令）不入 Git 或镜像。
- `encrypt-file FILE` 在原文件旁生成 `FILE.gpg`，不删除明文。
  `decrypt-file FILE.gpg [OUTPUT|-]` 默认写回同目录，也可指定目的文件或 stdout。
  只有完整认证后才发布明文；文件输出以 `0600` 原子替换目标。
- 人工加解密控制面配置时，通过 `--keychain codespace.config` 使用当前 macOS 登录用户的独立
  Keychain 条目，不共享 Workspace key。控制面运行时只读取本地明文，不调用 csecret。
- 文件密文归消费者目录；凭据发布、执行和续期归消费者。macOS 直接执行 checkout 中的 `csecret.sh`。
- Workspace 内部调用直接执行 `/opt/csecret/csecret.sh`；交互式 Shell 通过
  [app.sh](../../remote/workspace/rootfs/etc/profile.d/app.sh) 加入 `/opt/csecret`，使用 `csecret.sh`。

用 [csecret Bats 测试](../../macos/tests/csecret.bats)的非敏感数据验证原生 GPG 与实际 CLI，
不读取或输出个人凭据做测试。

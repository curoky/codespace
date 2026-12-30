# Csecret

## Scope

[离线 secret CLI](csecret.sh) 只读查询加密 JSON，也可加解密独立文件。
维护流程见 [use-secrets](../../remote/workspace/rootfs/home/x/.codex/skills/use-secrets/SKILL.md)。

## Key Contracts

- KV 运行时只有 `get KEY`。条目为字符串，使用小写 snake_case 和项目或工具前缀。
- Control 和 Workspace（含 WSL）从 `/run/secrets/codespace_workspace_key` 读口令。macOS 从脚本
  真实路径旁的 `secrets.json` 读取 `codespace_workspace_key`，该 JSON 保留在 checkout。
  口令是非空单行字符串，Linux 口令文件可带一个末尾 LF。
- `task decrypt` 和 `task encrypt` 处理完整 JSON，包含 `codespace_workspace_key`。
  macOS 首次恢复时须从可信备份准备只含该 key 的本地 JSON，再解密完整内容。
- 只读写 GnuPG AES-256-OCB（AEAD）密文；macOS 与 Workspace 的 GnuPG 都须支持 OCB。
- key 只经内存/stdin 传给 GPG，`get` 认证完整密文后才输出值，不落地明文。Git 排除明文。
  镜像分发密文。构建合同见 Codespace checkout 的
  [Control Plane Design](../../control/DESIGN.md#image-and-network)。
- `encrypt-file FILE` 在原文件旁生成 `FILE.gpg`，不删除明文。
  `decrypt-file FILE.gpg [OUTPUT|-]` 默认写回同目录，也可指定目的文件或 stdout。
  只有完整认证后才发布明文；文件输出以 `0600` 原子替换目标。
- 调用方可以显式用 `--passphrase-stdin` 提供原样的单行口令。Control 启动时用挂载的
  Workspace key 解密配置和凭据到 tmpfs。持有该 key 的 Workspace 可解密 Control 配置密文。
- 文件密文归消费者目录；凭据发布、执行和续期归消费者。macOS 直接执行 checkout 中的 `csecret.sh`。
- Workspace 内部调用直接执行 `/opt/csecret/csecret.sh`；交互式 Shell 通过
  [app.sh](../../remote/workspace/rootfs/etc/profile.d/app.sh) 加入 `/opt/csecret`，使用 `csecret.sh`。

用 [csecret Bats 测试](../../macos/tests/csecret.bats)的非敏感数据验证原生 GPG 与实际 CLI，
不读取或输出个人凭据做测试。

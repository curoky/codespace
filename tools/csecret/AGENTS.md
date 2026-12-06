# Csecret

## Scope

[离线 secret CLI](csecret.sh) 维护 JSON、Workspace 启动脚本和独立密文。
维护流程见 [use-secrets](../../remote/workspace/rootfs/home/x/.codex/skills/use-secrets/SKILL.md)。

## Key Contracts

- csecret 条目使用小写 snake_case，前缀按所属项目或工具命名；不改变 Podman 注入的 secret 名称。
- 只读写 GnuPG AES-256-OCB（AEAD）密文；macOS 与 Workspace 的 GnuPG 都须支持 OCB。
- key 只经内存/stdin 传给 GPG；`get` 认证完整密文后才输出值，不落地明文。明文和 key 不入 Git 或镜像。
- macOS 用当前登录用户的 Keychain 条目 `codespace.config` 保存独立的配置密钥。
  `encrypt-config INPUT OUTPUT` 加密整份配置，`decrypt-config INPUT [OUTPUT]` 仅在完整认证后
  输出到 stdout 或写入指定文件。macOS 从同一 checkout 的 `control/config.yaml.gpg` 取 Workspace key，
  不读编辑明文；Workspace key 仍用于其他 csecret 密文和 Podman secret，不与配置密钥共用。
  已有配置密文须保留匹配的 Keychain 密钥。
- 文件输出经验证后以 `0600` 原子替换目标；encrypt 不清理源明文。
- `run startup.sh` 只执行完整认证的 Bash，不读取维护明文。运行用的临时明文不出私有目录，命令退出时清理。
- macOS 读仓库来源；Workspace 直接运行 root 管理的 `/opt/csecret/csecret.sh`，
  与镜像内的密文同目录。凭据发布、认证与续期归消费者。

用 [csecret Bats 测试](../../macos/tests/csecret.bats)的非敏感数据验证原生 GPG 与实际 CLI，
不读取或输出个人凭据做测试。

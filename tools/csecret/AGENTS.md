# Csecret

## Scope

[离线 secret CLI](csecret.sh)，维护平铺 JSON 字符串对象和 Workspace 启动脚本。密文更新和分发按
[use-secrets](../../remote/workspace/rootfs/home/x/.codex/skills/use-secrets/SKILL.md)。

## Key Contracts

- csecret 条目使用小写 snake_case，前缀按所属项目或工具命名；不改变 Podman 注入的 secret 名称。
- 只读写 GnuPG AES-256-OCB（AEAD）密文；macOS 与 Workspace 的 GnuPG 都须支持 OCB。
- key 只经内存/stdin 传给 GPG；`get` 认证完整密文后才输出值，不落地明文。明文和 key 不入 Git 或镜像。
- 显式 decrypt 写明文，encrypt 不删除明文；同目录 staging 成功后才替换目标。
- `run startup.sh` 只执行完整认证的 Bash，不读取维护明文。运行用的临时明文不出私有目录，命令退出时清理。
- macOS 读仓库来源，Linux 镜像读构建副本；凭据发布、认证与续期归消费者。

用 [csecret Bats 测试](../../macos/tests/csecret.bats)的非敏感数据验证原生 GPG 与实际 CLI，
不读取或输出个人凭据做测试。

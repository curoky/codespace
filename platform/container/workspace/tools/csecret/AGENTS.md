# Csecret

## Scope

个人 Bash secret CLI；入口见 [csecret.sh](csecret.sh)，使用与维护见
[use-secrets](../../rootfs/home/x/.codex/skills/use-secrets/SKILL.md)。

## Key Contracts

- 数据合同为平铺字符串对象；encrypt 的 object 检查不等于逐字段 schema 校验。
  `get KEY` 输出原始 value，不追加换行或落地明文；导出明文由显式 decrypt 拥有。
- Linux key 来自 `/run/secrets/codespace_workspace_key`；macOS 用 yq 读取
  `~/.config/codespace/config.yaml` 的 `secrets.codespace_workspace_key` 并校验非空字符串。
  key 只经内存与 stdin 传给 GPG；缺失或无效直接失败。
- macOS 直接使用仓库脚本和密文；Linux image 使用独立副本，更新后须显式分发。
- 加解密 staging 成功后才替换目标，失败保留原文件并清理临时文件。
- 明文和 key 不进入 Git/image；凭据发布、认证与续期由消费者拥有。

### Validation

`task csecret:test` 使用真实 GPG/jq/yq；image 验证遵循 Workspace 文档。

## External Interactions & Side Effects

- **Reads**：解析脚本符号链接后，从实际脚本目录读取 `secrets.json.gpg` 或 `secrets.json`；
  key 来源见上文，GPG 不读取用户 GPG 配置。CLI 本身不访问网络或修改系统配置。
- **Writes**：`get` 只向 stdout 输出 value；`encrypt` 读取明文并替换密文，保留原明文；
  `decrypt` 创建或替换脚本旁的明文文件，成功导出的明文不会自动删除。消费者负责后续
  凭据发布、认证与续期，不能把本 CLI 的离线边界推广到消费者。
- **Failure State**：命令以 `umask 077` 创建临时 GPG home；加解密输出在目标同目录
  staging，成功后才替换目标。准备失败保留原目标，EXIT 尝试清理临时输出与 GPG home；
  清理不包含已成功发布的明文。

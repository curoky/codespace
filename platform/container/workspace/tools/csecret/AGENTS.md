# Csecret

## Scope

Bash secret CLI；实现与输入路径读 [csecret.sh](csecret.sh)，密文维护按
[use-secrets](../../rootfs/home/x/.codex/skills/use-secrets/SKILL.md)。

## Key Contracts

- 数据合同是平铺字符串对象；顶层 object 检查不代表逐字段 schema 校验。
- key 只经内存/stdin 传给 GPG，缺失或无效直接失败；明文/key 不进入 Git/image。
- `get` 只输出原始值，不落地明文；显式 decrypt 会写明文，encrypt 不删除已有明文。
  加解密先在同目录 staging，成功才替换；准备失败保留原目标，退出清理不删除已发布明文。
- macOS 读仓库来源，Linux image 读副本，更新须显式分发。CLI 离线边界不覆盖消费者；
  凭据发布、认证与续期由消费者拥有。

`task csecret:test` 用真实 GPG 验证私密输出与失败保护；custom-job 只验证凭据发布边界，
不重复加解密或第三方 YAML/Git 语义。image 验证遵循 Workspace 指南。

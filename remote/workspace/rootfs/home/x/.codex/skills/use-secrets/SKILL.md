---
name: use-secrets
description: 用 csecret 读取个人凭据，或按用户明确要求更新加密凭据和独立密文。
---

# Use Secrets

- 日常用 `csecret.sh get KEY` 读取原始值，输出无末尾换行。凭据值不得写入命令参数、终端或日志。
  GitHub token 按 `use-github` skill 选择。口令来源、恢复和条目命名见 Codespace 的 `tools/csecret/AGENTS.md`。
- 用户明确要求维护时，在 `tools/csecret/` 执行 `task decrypt`，编辑 `secrets.json`，再运行
  `task encrypt`。保留完整 JSON，凭据变更只提交密文。
- 独立密文在消费者目录用 `csecret.sh decrypt-file FILE.gpg` 和 `csecret.sh encrypt-file FILE` 维护。
  Workspace 启动密文位于 `remote/workspace/rootfs/etc/s6/s6-rc.d/` 下的对应 job，执行约定见
  `remote/workspace/AGENTS.md`。启动脚本须可重复执行，独立于交互式 profile，加密前用 `bash -n` 检查。
- 密文更新后重建受影响的镜像和实例，或同步密文副本。Control 的挂载和重建见 `control/AGENTS.md`，
  部署配置解密命令见 `control/deployment.example.yaml`。向 Host 分发 Workspace key 用
  `task control:maintenance -- sync-secrets` 预览，确认目标后加 `--apply`。

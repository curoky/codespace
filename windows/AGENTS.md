# Windows Development Environment

## Scope

维护 WSL rootfs 导出及 Windows 宿主机的导入与 keep-alive。Linux 配置和启动归
[Workspace](../remote/workspace/AGENTS.md)；WSL 不由控制面部署。

## Key Contracts

- [export-wsl.sh](export-wsl.sh) 从本机 Workspace 镜像导出 flat rootfs，不保留 OCI
  启动 metadata。导出覆盖输出文件，失败可留下部分文件。
  [WSL workflow](../.github/workflows/publish-wsl-rootfs.yaml) 在 Workspace 发布成功后或
  手动触发时，直接从已发布的 Ubuntu Workspace 标签导出 `codespace-wsl` artifact。
- 在 Windows 运行 `wsl --install --from-file codespace-amd64.wsl --name codespace --version 2`，
  或用 `wsl --import codespace <InstallDir> codespace-amd64.wsl --version 2` 指定安装目录。
  构建和导出不写 Windows 状态。
- [wslconfig.sample](wslconfig.sample) 只供手工合并，不自动覆盖用户配置。
  仅在 idle-timeout 未生效时，以导入发行版的 Windows 用户运行
  [setup-keepalive.ps1](setup-keepalive.ps1)。它注册并立即启动仅在该用户登录期间运行的
  Scheduled Task；启动失败可能保留已注册的任务。

## Validation

在 Windows 验证导入后默认用户为 `x`、s6 能启动 SSH，并在关闭全部终端后验证 distribution
仍能维持运行并接受 SSH 连接。Linux 构建或导出成功不能替代这些检查。

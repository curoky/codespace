# Windows Development Environment

## Scope

维护 WSL rootfs 导出及 Windows 宿主机的导入与 keep-alive。Linux 配置和启动归
[Workspace](../remote/workspace/AGENTS.md)；WSL 不由控制面部署。

## Key Contracts

- [export-wsl.sh](export-wsl.sh) 从本机 Workspace 镜像导出 flat rootfs，不保留 OCI
  启动 metadata。导出覆盖输出文件，失败可留下部分文件。
  [Publish WSL Rootfs](../.github/workflows/publish-wsl-rootfs.yaml) 在 Workspace 发布成功后或
  手动触发时，从已发布的 Ubuntu Workspace 镜像导出 `codespace-amd64.wsl`，发布为
  `ghcr.io/curoky/codespace:wsl-amd64` OCI artifact。
- 在 Windows 运行 `wsl --install --from-file codespace-amd64.wsl --name codespace --version 2`，
  或用 `wsl --import codespace <InstallDir> codespace-amd64.wsl --version 2` 指定安装目录。
  构建和导出不写 Windows 状态。
- [wslconfig.sample](wslconfig.sample) 只供手工合并，不自动覆盖用户配置。
  仅在 idle-timeout 未生效时，以导入发行版的 Windows 用户运行
  [setup-keepalive.ps1](setup-keepalive.ps1)。它注册并立即启动仅在该用户登录期间运行的
  Scheduled Task；启动失败可能保留已注册的任务。
- WSL 不自动注入 csecret key；需要解密的服务启动前须将原始口令提供到
  `/run/secrets/codespace_workspace_key`（`root:x`、`0640`）。若 `/run` 随启动清空，
  须在启动时重新提供。SSH host key 由 `sshd` 首次启动生成，保存在实例文件系统。

## Validation

手动运行 [Validate WSL](../.github/workflows/validate-wsl.yaml)，从 GHCR 拉取触发时已发布的
rootfs，验证 WSL 2 默认用户 `x` 及 SSH 握手使用首次启动生成的主机公钥；该 workflow 不等待发布。
仍需在实际 Windows 环境关闭全部终端后，验证 distribution 持续运行并接受 SSH 连接。

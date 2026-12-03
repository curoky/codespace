# WSL Platform

## Scope

从 Workspace filesystem 派生本地开发 distribution。WSL 不是远端 Linux Host，
不经过 macOS 控制面部署；配方、导出与 Windows 操作分别见
[Dockerfile](Dockerfile)、[export.sh](export.sh)、[windows](windows/)。

## Key Contracts

- WSL 差异留在 overlay，构建期编译独立 s6 graph，不向共享 source 增加平台分支。
  不启 rootless Podman，不依赖控制面注入 secret/mount/environment。
- Atuin daemon 不依赖 Workspace 自动登录；认证由用户原生 `atuin login` 完成，
  使用本机持久 session/key，不向 distribution 烘焙或注入 csecret 解密 key。
- flat rootfs 不保留 OCI 启动 metadata；导出成功不代表 WSL boot 成功。
- build/export 不修改 Windows 状态；import、keep-alive 显式执行，boot 由 WSL `/init`
  按 [wsl.conf](rootfs/etc/wsl.conf) 自动调用。
  只有 idle-timeout 支持缺失/失效才安装 keep-alive，不自动应用 `.wslconfig` 示例。
- export 会覆盖输出，失败可留下部分文件；Scheduled Task 启动失败可保留注册项，
  不自动 rollback，不将 distribution 内 root 权限扩展为 Host 系统操作。

## Validation

共享输入变化先读 [Workspace](../container/workspace/AGENTS.md)，核对 overlay/bundle 独立性。
artifact 变化构建/export 后在 Windows 验证 import、boot、keep-alive 与 SSH；Linux build
或通用检查不能替代。boot 入口见 [boot.sh](rootfs/opt/codespace/wsl/boot.sh)。

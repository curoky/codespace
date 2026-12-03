# Shared s6 Runtime

## Scope

为 [Workspace](../../workspace/AGENTS.md) 与 [Service 镜像](../../../.github/workflows/publish-service-container-images.yaml)
提供 s6 payload、skel、日志与 cron definitions。当前 consumers 为 linux/amd64。

## Key Contracts

- [install-s6.sh](install-s6.sh) 只在镜像构建期执行。调用方显式传入 source 目录，服务名全局唯一，
  依赖按名称声明；在最终 filesystem 编译 graph，不依赖目录顺序，也不在启动时重建。
- Workspace 与 Service 各自拥有 rc.init、启动 graph、权限和 cron policy。共享层不放 Workspace
  的 SSH、Agent、Home 或 Podman；用户服务的环境留在 definition，不假定加载 Shell profile。

共享 installer/skel/definitions 变更构建全部受影响的最终镜像，验证 graph 和实际进程启动/停止。

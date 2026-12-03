# Codespace

## Core Intent

Codespace 以 macOS 为日常工作和本地开发的入口，以 Linux 容器为主要开发环境。
控制面在 macOS 本机运行，通过 OpenSSH 管理 Linux Host 上的 rootful Podman。

Linux 容器分三类：主力开发容器用于交互式开发，协同支撑容器提供共享能力与 Host 维护，
独立应用容器封装较重的应用及其依赖。`Project` 是开发环境蓝图，`Workspace` 是它在
Host 上的命名实例；协同支撑与独立应用均由 `Service` 管理。

开发配置在仓库中声明，共享默认值随 Workspace 镜像发布，macOS 从本机 checkout 复用。
容器可以重建，需保留的工作区和应用数据通过 Host 挂载存放在容器之外。

## Key Contracts

- **开发用户**：受管开发环境统一使用 `x` 作为日常开发用户。Linux 宿主机的 SSH 登录
  账号由各 Host 决定，不受此约定限制。
- **跨平台布局**：Linux Workspace 与 macOS 尽可能对齐软件安装方式、相对于 Home 的
  安装与配置路径，以及 `PATH` 等环境变量所指向的目录。自管工具使用 `$HOME/.local/opt`，
  系统软件保留平台原生包管理方式。
- **配置优先**：工具的持久默认值优先写入原生配置文件，不用环境变量重复声明。
  无等价配置入口、必要的进程输入及平台例外按
  [maintain-tool-config](.agents/skills/maintain-tool-config/SKILL.md) 处理。

## Main Flows

1. **macOS 环境维护**：以本机 checkout 的声明为准，按
   [manage-macos-environment](.agents/skills/manage-macos-environment/SKILL.md) 定向安装或升级
   工具、装配 Home 配置、启用或重载本机服务。修改声明后按需应用，并在 macOS 验证。
2. **远端开发环境管理**：从 macOS 的 [控制面](src/codespace/AGENTS.md) 选择 `Project`
   和目标 Host，创建或重建 `Workspace`；仓库就绪后通过 SSH 进入开发环境。
   协同支撑和独立应用通过 `Service` 按需部署和更新，不需要重建 `Workspace`。

## Architecture

| 入口 | 职责与阅读时机 |
| --- | --- |
| [Control Plane](src/codespace/AGENTS.md) | Host 配置、部署、inventory、SSH 与维护。依赖方向为 `web -> control -> workspaces/services -> runtime`。 |
| [macOS](platform/macos/AGENTS.md) | 本地开发工具、Home、SSH client 与本机应用；不承担远端容器编排。 |
| [Workspace](platform/container/workspace/AGENTS.md) | 主力开发容器、可选 Resource、共享 rootfs 与容器内 Agent；共享输入变化检查 macOS、WSL 及 Service 消费者。 |
| [Service](platform/container/services/AGENTS.md) | 协同支撑与独立应用的镜像及运行边界；ASR 从此进入。 |
| [Framework](platform/container/frameworks/AGENTS.md) | 独立发布的 compute stack 镜像；不是受管资源类型。 |
| [WSL](platform/wsl/AGENTS.md) | 派生 distribution、导出与 Windows boot。 |
| [Skills](.agents/skills/) / [Workflows](.github/workflows/) | 维护流程与 CI/发布入口。 |

## External Interactions

远端管理会改动 Host 容器、挂载目录、Podman secret，并可能注册或撤销 provider deploy key。
普通 remove 保留实例数据，显式 purge/prune 才删除。安装、Home 装配、服务启停、发布与
Windows 导入均有独立副作用边界；不因修改配置或检查文档而触发，不修改无关用户、工作树或远端状态。

# Codespace

## Core Intent

Codespace 从 macOS 管理 Linux 开发环境。[Control](control/AGENTS.md#main-flows) 在 Lima VM 中运行，
通过 OpenSSH 管理远端 rootful Podman。Windows 可把 Workspace rootfs 导入本地 WSL。

`Project` 定义开发环境，`Workspace` 是它在 Host 上的实例。`Service` 管理共享支撑与独立应用。
Workspace Home 随镜像发布，macOS 从 checkout 复用。持久数据通过 Host 挂载存放在容器之外。

## Key Contracts

- **开发用户**：受管开发环境统一使用 `x` 作为日常开发用户。Linux 宿主机的 SSH 登录
  账号由各 Host 决定，不受此约定限制。
- **跨平台布局**：Linux Workspace 与 macOS 尽可能对齐软件安装方式、相对于 Home 的
  安装与配置路径，以及 `PATH` 等环境变量所指向的目录。自管工具使用 `$HOME/.local/opt`，
  系统软件保留平台原生包管理方式。
- **macOS 仓库路径**：Codespace checkout 固定在 `~/workspace/codespace`。
- **配置优先**：工具的持久默认值优先写入原生配置文件，不用环境变量重复声明。
  无等价配置入口、必要的进程输入及平台例外按
  [maintain-tool-config](.agents/skills/maintain-tool-config/SKILL.md) 处理。
- **凭据与认证**：项目内所有凭据统一由 [csecret](tools/csecret/AGENTS.md) 读取和分发，
  macOS 认证方式与 Workspace 对齐（统一采用受管文件存储）；任何工具、脚本或验证流程
  在任何情况下都不得触发或读写 macOS 钥匙串（Keychain）。
- **子项目指南**：除仓库根目录外，只在最小独立子项目的根目录按需维护 `AGENTS.md`。
  按职责与交付边界划分，不按目录深度；纯分类和组织实现的中间目录不设指南。

## Main Flows

1. **macOS 环境维护**：以本机 checkout 的声明为准，按
   [manage-macos-environment](.agents/skills/manage-macos-environment/SKILL.md) 定向安装或升级
   工具、装配 Home 配置、启用或重载本机服务。修改声明后按需应用，并在 macOS 验证。
2. **远端开发环境管理**：从 macOS 的 [控制面](control/AGENTS.md) 选择 `Project`
   和目标 Host，创建或重建 `Workspace`；仓库就绪后通过 SSH 进入开发环境。
   协同支撑和独立应用通过 `Service` 按需部署和更新，不需要重建 `Workspace`。
3. **本地 WSL 环境**：按 [Windows](windows/AGENTS.md) 流程从 Workspace 镜像导出
   rootfs，再在 Windows 显式导入并配置 keep-alive。

## Architecture

| 分组 | 最小独立子项目 | 职责 |
| --- | --- | --- |
| macOS | [开发环境](macos/AGENTS.md) | 装配本机工具、Home、SSH client 和用户服务。 |
| macOS | [Screen Task](macos/apps/screen-task/AGENTS.md) | 在亮屏或解锁时执行配置的任务。 |
| Windows | [开发环境](windows/AGENTS.md) | 管理 WSL rootfs 导出、本机导入和 keep-alive。 |
| Control | [Control Plane](control/AGENTS.md) | 管理远端 Workspace/Service、维护操作、常驻端口转发与 Mac SSH 路由。 |
| Remote / Workspace | [Workspace](remote/workspace/AGENTS.md) | 主力开发镜像、共享 Home 基线、工具链和按需挂载的 [Toolpack](remote/workspace/AGENTS.md#toolpack)。 |
| Remote / Runtime | [s6](remote/runtime/s6/) | 构建 Service 的 s6 基础镜像，从 Workspace 复用共享启动文件。 |
| Remote / Support | [Credential Share](remote/support/credential-share/) | 通过 WebDAV 向 Workspace 提供共享凭据目录。 |
| Remote / Support | [Image Maintenance](remote/support/image-maintenance/) | 预拉取镜像并清理 Host Podman 中的悬空镜像。 |
| Remote / Applications | [Chatbox](remote/applications/chatbox/) | 构建并托管 Chatbox 的 Web 界面。 |
| Remote / Applications | [SGLang Service](remote/applications/sglang/) | 可由控制面部署的 SGLang 推理服务。 |
| Remote / Applications | [vLLM Service](remote/applications/vllm/) | 可由控制面部署的 vLLM 推理服务。 |
| Remote / Applications | [Transcription](remote/applications/transcription/AGENTS.md) | 音频转写；客户端、调度、模型和回归归同一项目。 |
| Remote / Compute | [PyTorch](remote/compute/pytorch/) | 构建匹配 CUDA 工具链的 PyTorch 镜像。 |
| Remote / Compute | [SGLang](remote/compute/sglang/) | 构建 SGLang 引擎与 CUDA 依赖组合。 |
| Remote / Compute | [vLLM](remote/compute/vllm/) | 构建 vLLM 引擎与 CUDA 依赖组合。 |
| Tools | [node-tool](tools/node-tool/AGENTS.md) | 隔离安装 Node CLI 并固定 runtime。 |
| Tools | [java-tool](tools/java-tool/AGENTS.md) | 隔离安装 Java CLI 并管理 launcher 与 classpath。 |
| Tools | [csecret](tools/csecret/AGENTS.md) | 离线读取与维护加密凭据。 |
| Tools | [Codex LLMBox](tools/codex-llmbox/AGENTS.md) | 为原生 Codex 提供 OAuth 登录和离线 token helper。 |

Compute 镜像不由控制面管理，同名 Service 不一定以它为基础镜像。
维护流程见 [Skills](.agents/skills/)，CI 与发布入口见 [Workflows](.github/workflows/)。

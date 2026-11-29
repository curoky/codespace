---
name: maintain-tool-config
description: 维护本仓库工具默认配置与跨平台分发，已有环境默认值补安全的原生文件，不反向导出文件设置；凭据/本机状态文件和 s6/LaunchAgent 专属设置不机械补齐。新增、修改、批量检查或同步 Workspace/macOS/WSL 工具配置时使用；不负责软件安装、升级或 secret 维护。
---

# Maintain Tool Config

从仓库根目录执行，先读 `AGENTS.md` 与受影响平台的指南。默认只维护用户指定的工具或
设置；用户要求批量检查时再盘点受管工具，不扫描或覆盖未声明的用户配置。
批量维护先读 [Config Surfaces](references/config-surfaces.md)，区分已有环境/文件入口、原生
限制与平台专属消费路径；修改工具能力时同步该参考，不将例外误判成待补的假配置项。

## Discover & Edit

核实已安装或项目声明版本的官方文档、schema/类型定义和原生命令，确定配置项与环境变量
是否表达同一设置，以及配置发现、优先级和路径展开。文档与实测冲突时复查版本和调用
参数，以原生结果验证，不把帮助文案直接当成行为保障。不是每个环境变量都有文件等价项，
只配置工具原生支持的入口；会话状态、凭据、项目专属选项不作为持久默认设置批量补文件。

先区分普通工具默认值与服务启动专属设置。普通工具已有环境变量中的持久默认设置，
原生支持时补配置文件；已有文件设置不反向补环境变量。s6/LaunchAgent 专属设置直接
维护所属 definition、启动参数或环境，不额外建立配置文件副本，也不分发到用户 home。
这不是迁移已有必要原生文件或共享工具配置的理由。

工具会写入凭据或本机状态的用户文件不链接回仓库，已有环境默认值不机械补到这类文件。
npm cache 保留已有环境入口；`.npmrc` 的原有 prefix 保留文件，不反向
增加环境变量。macOS 仅在 `.npmrc` 缺失时安装独立副本，后续不整份覆盖用户内容；不分发
Go 用户 env 文件，不强制 `GOPROXY`，也不设置 `GOENV=off` 禁止用户原生写入。仅有 Shell
环境默认值不保证 GUI/LaunchAgent 生效，如需覆盖这些消费者先确认安全的原生入口，
不强加用户状态文件。

新增普通工具设置优先安全的原生文件；上述用户状态例外、原生 env-only 或必要的进程
输入保留环境。服务不加载交互式 Shell 不构成复制共享文件设置到环境的理由，先确认
原生文件发现。保留的文件/环境对应项在同一次修改中同步，避免环境优先掩盖文件、
项目覆盖或 GUI/热加载修改。

沿现有来源更新，不新增万能配置清单、模板生成器或 Shell wrapper。路径用工具原生
支持的 home 表达，不能假定 `~`、`${HOME}` 或 XDG 在任意配置格式中都会展开。
两端保持语义与相对布局一致，平台专属值留在所属平台；项目显式覆盖先核对优先级，
环境优先时须同步项目环境，不能声称
仅修改项目配置文件就一定生效。

| 来源 / 消费者 | 修改与检查入口 |
| --- | --- |
| Workspace 默认文件与环境 | `platform/container/workspace/rootfs/home/x/`、`rootfs/etc/profile.d/app.sh` 与 `.zshrc`；读取 Workspace 指南 |
| macOS 默认文件与环境 | `platform/macos/rootfs/Users/x/` 与 `maintenance/home-links.sh`；`.zshrc` 用 `--shell-init` 加载链接到 `.config/codespace/app.sh` 的共享 profile，初始化 Homebrew/Nix 后提升受管 PATH；工具变量在 `app.sh` 原有分组维护，平台值用 `export_linux/export_darwin`；读取 macOS 指南 |
| WSL | 继承 Workspace filesystem，仅核对 `platform/wsl/` overlay/boot 是否改变消费方式；不另存第三份共享配置 |
| Service、编辑器、GUI、安装任务 | 检查所属 definition、editor settings、LaunchAgent 或 maintenance 脚本；专属启动设置不额外补文件，不假设加载交互式 Shell |

检查现有声明的覆盖路径：只改 source 而没有装配到 home、只改 profile 而消费者不加载它，
都不算完成。macOS 安装与应用操作按
[manage-macos-environment](../manage-macos-environment/SKILL.md)，Workspace 构建/部署按
所属平台指南；配置维护本身不授权安装软件、修改远端/运行中实例、重新认证或重启服务。

## Verify & Apply

在隔离 HOME 和仓库外工作目录中去除继承的相关工具变量与项目配置，用工具原生解析或
实际命令验证文件发现和解析；仅对保留的文件/环境对应项分别检查文件、环境与两者同时
存在。比较展开后的实际值，不只匹配文本；测试读取仓库来源，避免优先级掩盖另一端的
漂移。文件拥有的设置检查没有新增环境覆盖，服务按实际启动入口验证。再用冲突值核实
原生优先级与项目显式覆盖方式。文件来源一致之外，还要检查装配链接/权限；用户可写
文件验证原生命令不会修改 source，重复维护保留用户内容且不输出凭据。

工具默认值、后台入口与原生解析回归见 `tests/test_tool_config.py`；Paseo 见
`tests/test_workspace_paseo.py`，macOS home 装配见 `platform/macos/tests/maintenance.bats`。
补文件或修改默认值时扩展所属测试；原生工具缺失时 declaration 检查仍须执行，并在所属
artifact/平台环境补原生验证，遵循根与平台指南的验证要求。

报告区分仓库声明、运行环境应用和原生验证。文件链接的更新不改变已有进程环境；环境
通常需要新会话，服务需要所属入口的 reload/restart，image 内容需要 rebuild/deploy。
仅在本次请求包含应用操作时执行这些副作用，遵守所属平台边界；无法验证的 macOS GUI、
WSL boot 或服务入口明确列出，不把静态检查或 Shell fixture 当成已生效证明。

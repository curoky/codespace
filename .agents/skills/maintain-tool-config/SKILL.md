---
name: maintain-tool-config
description: 维护本仓库工具默认配置与跨平台分发，已有环境默认值补安全的原生文件，不反向导出文件设置；凭据/本机状态文件和 s6/LaunchAgent 专属设置不机械补齐。新增、修改、批量检查或同步 Workspace/macOS/WSL 工具配置时使用；不负责软件安装、升级或 secret 维护。
---

# Maintain Tool Config

从仓库根目录执行，先读根与受影响平台的 `AGENTS.md`，再查
[Config Surfaces](references/config-surfaces.md) 中对应工具的入口与例外；批量维护时通读该表。
默认只维护指定工具或设置，不扫描或覆盖未声明的用户配置。

## Discover & Edit

1. 核实已安装或声明版本的官方文档、schema/类型定义及原生命令，确认文件与环境项
   是否等价、发现顺序、优先级和路径展开。文档与实测冲突时复查版本与调用参数；
   不从帮助文案推断保障，不编造文件 key 或假定 `~`、`${HOME}`、XDG 总会展开。
2. 按下表选择入口，沿现有来源修改。普通工具新增设置优先安全的原生文件；已有环境
   默认值在原生支持时补安全文件，并同次同步保留的对应项。文件设置不反向补环境。
3. 核对实际消费者与装配路径：source 须装配到原生消费位置，并确认入口实际读取配置。
   服务不加载 Shell 不构成复制共享文件设置到环境的理由；环境优先时，项目覆盖也须
   同步项目环境，不能承诺只改项目文件即生效。
4. 值由配置来源拥有，能力映射和例外变化同步 Config Surfaces；平台合同留在对应指南。
   不新增万能清单、生成器或 Shell wrapper。平台专属文件留在所属平台；共享 profile
   中的平台差异在原有工具分组内按既有条件分支维护，避免向其他平台泄漏设置。

| 设置类型 | 维护方式 |
| --- | --- |
| 普通工具的持久默认值 | 安全原生文件优先；env-only 或必要进程输入保留环境 |
| s6/LaunchAgent 专属启动设置 | 维护 definition、参数或环境，不额外补文件或分发到用户 home；保留已有必要原生文件与共享工具配置 |
| 凭据、本机状态、会话或项目专属设置 | 不作为默认值批量补齐，不写回仓库 |

macOS 配置维护强制覆盖声明目标，只用 link 或 copy，默认 link；每个 copy case 单独
review，并在 Config Surfaces 记录必要性。平台差异只决定 source，不构成 copy 的理由。

| 来源 / 消费者 | 修改与检查入口 |
| --- | --- |
| 共享 profile、Workspace home | [Workspace](../../../platform/container/workspace/AGENTS.md) 的配置来源与启动边界；共享变化联动 macOS/WSL |
| macOS home、装配与启动 | [macOS](../../../platform/macos/AGENTS.md) 的覆盖装配、权限与 copy 例外 |
| WSL | [WSL](../../../platform/wsl/AGENTS.md) overlay/boot；继承共享来源，不另存第三份配置 |
| Service、编辑器、GUI、安装任务 | 所属 definition、editor settings、LaunchAgent 或 maintenance 脚本；不假设继承交互式 Shell 环境 |

配置维护本身不授权安装软件、修改远端/运行中实例、重新认证或重启服务；请求包含应用
操作时，macOS 按 [manage-macos-environment](../manage-macos-environment/SKILL.md)，
Workspace 构建/部署按所属平台指南执行。

## Verify & Apply

在隔离 HOME 和仓库外工作目录中去除继承的相关工具变量与项目配置，用工具原生解析或
实际命令验证文件发现和解析；仅对保留的文件/环境对应项分别检查文件、环境与两者同时
存在。比较展开后的实际值，不只匹配文本；测试读取仓库来源，避免优先级掩盖另一端的
漂移。文件拥有的设置检查没有新增环境覆盖，服务按实际启动入口验证。再用冲突值核实
原生优先级与项目显式覆盖方式。文件来源一致之外，还要检查装配链接/权限；用户可写
文件验证原生命令不会将凭据/本机状态写入 source；macOS 重复维护验证覆盖收敛且不输出凭据。

工具文件发现、覆盖语义与原生解析回归见 [test_tool_config.py](../../../tests/test_tool_config.py)；
Paseo 与 macOS 装配的定向检查见对应平台指南。
文件发现、优先级、装配或写入边界变化时扩展所属行为测试，不为默认值、版本或软件清单
增加静态快照。原生工具缺失时记录未验证范围，并在所属 artifact/平台环境补原生验证，
遵循根与平台指南的验证要求。

报告区分仓库声明、运行环境应用和原生验证。文件链接的更新不改变已有进程环境；环境
通常需要新会话，服务需要所属入口的 reload/restart，image 内容需要 rebuild/deploy。
仅在本次请求包含应用操作时执行这些副作用，遵守所属平台边界；无法验证的 macOS GUI、
WSL boot 或服务入口明确列出，不把静态检查或 Shell fixture 当成已生效证明。

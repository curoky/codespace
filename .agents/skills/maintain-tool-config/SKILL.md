---
name: maintain-tool-config
description: 维护本仓库工具默认配置与跨平台分发，普通持久默认值由安全原生文件单独管理，删除等价环境声明；s6/LaunchAgent 既有环境变量保留，不修改 Service 镜像。新增、修改、批量检查或同步 Workspace/macOS/WSL 工具配置时使用；不负责软件安装、升级或 secret 维护。
---

# Maintain Tool Config

从仓库根目录执行，先读根与受影响平台的 `AGENTS.md`，再查
[Config Surfaces](references/config-surfaces.md) 中对应工具的入口与例外；批量维护时通读该表。
默认只维护指定工具或设置，不扫描或覆盖未声明的用户配置。

## Discover & Edit

1. 核实已安装或声明版本的官方文档、schema/类型定义及原生命令，确认文件与环境项
   是否等价、发现顺序、优先级和路径展开。文档与实测冲突时复查版本与调用参数；
   不从帮助文案推断保障，不编造文件 key 或假定 `~`、`${HOME}`、XDG 总会展开。
2. 按下表选择入口，沿现有来源修改。普通工具持久默认值由安全原生文件单独管理：已有
   等价文件设置时删除对应环境声明；尚未配置时先迁入文件，再删除环境声明。文件设置
   不反向补环境；没有等价文件入口或属于必要进程输入的变量继续保留。
3. Service 镜像不在本流程的迁移范围。s6/LaunchAgent 的既有环境变量继续留在所属
   definition，不迁入原生配置文件，也不在安装或启动脚本中生成配置。
4. 核对实际消费者与读取路径：原生 selector、include/source 优先直读最终 source；只有
   必须从默认位置发现或会混写本机状态的配置才分发到 Home，并确认入口实际读取配置。
   服务不加载 Shell 不构成复制共享文件设置到环境的理由；删除环境覆盖前核对项目配置、
   显式 selector 与平台差异。用户文件可能不与项目文件合并，须明确优先级和行为变化，
   不能仅凭文件存在就认定等价，也不因担心 Home 装配时序而保留环境兜底。
5. 值由配置来源拥有，能力映射和例外变化同步 Config Surfaces；平台合同留在对应指南。
   不新增万能清单、生成器或 Shell wrapper。平台专属文件留在所属平台；共享 profile
   中的平台差异在原有工具分组内按既有条件分支维护，避免向其他平台泄漏设置。

| 设置类型 | 维护方式 |
| --- | --- |
| 普通工具的持久默认值 | 安全原生文件优先；env-only 或必要进程输入保留环境 |
| s6/LaunchAgent 专属设置 | 保留所属 definition 的既有环境变量；不迁入配置文件或配置生成脚本，不机械复制共享工具设置 |
| 凭据、本机状态、会话或项目专属设置 | 不作为默认值批量补齐，不写回仓库 |

macOS 仓库固定在 `~/workspace/codespace`，共享配置直接引用 Workspace 最终来源，
不建立 macOS 或 Home 的中转 link。使用工具原生支持的 `~`、`$HOME` 或 home API；
不支持展开的字段用 `/Users/x/workspace/codespace`，不添加模板替换或 wrapper。
必要的 Home 发现入口直接 link 最终来源；配置与凭据/本机状态混写时保留 copy。
两者仍强制覆盖声明目标，每个例外在 Config Surfaces 记录原因；平台差异不构成 copy 理由。
macOS 的 link/copy 分发默认按目标逐行显式声明，每个调用保持单行，便于逐项 review diff。
Codex/Trae 的 skills、rules、区域配置及共享编辑器配置保留 `for` 循环批量分发。

环境 selector 只选择文件，不把文件设置反向导出；逐项确认配置优先级、写入位置及 Shell、
GUI、LaunchAgent、维护脚本是否实际读取。不能仅因变量存在就删分发，也不整体重定向
XDG、AI home 或其他数据根。撤销的分发不增加迁移/兼容层；实际应用时根据本次 diff
定向核对旧目标，仅清理能确认仍指向旧声明来源的 link，不删除已被用户替换的文件/目录。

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

普通配置变更按根指南 review `git diff`，核对来源、消费位置、环境覆盖与跨平台同步，
不增加默认值/分发清单快照，也不建立第三方工具文件发现或优先级的测试矩阵。

原生消费语义不确定时，在隔离 HOME 和仓库外工作目录中去除相关继承变量与项目配置，
用原生命令做一次针对性验证；只对当前疑点使用冲突值，比较展开后的实际值。装配检查
链接/权限，用户可写文件确认不会把凭据/本机状态写回 source。自有装配逻辑变化才按
具体失败边界选择或补充行为回归，入口见对应平台指南；原生工具缺失时记录未验证范围。

报告区分仓库声明、运行环境应用和原生验证。文件链接的更新不改变已有进程环境；环境
通常需要新会话，服务需要所属入口的 reload/restart，image 内容需要 rebuild/deploy。
仅在本次请求包含应用操作时执行这些副作用，遵守所属平台边界；无法验证的 macOS GUI、
WSL boot 或服务入口明确列出，不把静态检查或 Shell fixture 当成已生效证明。

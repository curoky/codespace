# Codespace

## Core Intent

以声明式配置管理个人开发环境，将持久数据与可重建运行环境分离。macOS 是唯一 client，
Linux 是唯一受管 Host，通过 OpenSSH 管理其 rootful Podman。Project 是蓝图，Workspace
是 Host 上的命名实例，Service 是 Host 单例；WSL 派生本地 filesystem，不属于受管 Host。

## Key Contracts

- 配置表达 desired state，Podman metadata 表达 actual state；不以新配置补齐旧 metadata，
  不自动迁移过时资源。
- 依赖方向为 `web -> control -> workspaces/services -> runtime`；Web 不拥有业务状态，
  runtime 不读应用配置，container artifact 不包含控制面逻辑。
- 同类写操作共用 identity、互斥与错误记录；副作用前校验输入、ownership、凭据和最终
  spec。失败保留现场，不伪装成功或自动 rollback。
- 失败或取消时先终止并等待关联子任务，再释放文件和容量；包装协程取消不代表线程结束。
- 自管 archive 先校验 checksum，在 staging 验证解包布局和 executable 后发布；准备
  失败保留旧安装，退出清理临时文件。原生 package manager 使用自身维护机制。
- 只抽取语义相同且 owner 明确的能力；不增加 `common`、`utils`、兼容包、fallback 或迁移层。
- 当前用户路径用 `$HOME`、`~` 或 home API；固定 rootfs 用户与 mount/COPY 合同用绝对路径。
  原生字段不支持展开时使用平台绝对路径，不增加模板或 Shell wrapper；Shell 用 `#!/usr/bin/env bash`。
- 自管 SDK/runtime 与语言 CLI 放在 `$HOME/.local/opt`，Workspace/macOS 相对布局一致；
  可移植 CLI、默认 runtime、binding、profile 和 editor 联动，Linux-only 工具独立声明。
  Rust 精确锁定；用户数据/cache/manager 保持原生布局。
- 工具默认值由原生配置单独拥有，无等价入口或必要进程输入保留环境；s6/LaunchAgent
  既有环境保持原入口，普通配置维护不修改 Service 镜像。按
  [maintain-tool-config](.agents/skills/maintain-tool-config/SKILL.md) 核实消费者与覆盖语义。
- 通用用户 rules/skills 以 Workspace home 为共享来源，平台规则归平台；容器/secret 专属
  skills 不跨平台，项目 skills 不安装为用户手册。Codex 保持完整规则文件，Antigravity
  复用它，通用正文与 Trae 同步，不用模板生成。
- 凭据、本机状态不写回仓库，不修改无关用户、工作树或远端状态。

### Documentation & Validation

- 配置即文档：当前值、清单、布局和实现看代码/配置；局部原因与例外就近注释，严格
  schema 的说明放在消费者旁。指南只保留关键约定与入口，不维护第二份现状清单。
  行为变化同步所属说明；按需用 `DESIGN.md`，不新增 `README.md`。
- 声明、版本、参数、分发链接与文档默认 review diff，核对消费者和跨平台影响；语义
  不确定才做定向原生验证。文档检查不执行安装、部署或真实数据操作。
- 测试只覆盖有回归价值的自有逻辑与失败/取消/数据保护边界；同一行为在合适层级测一次。
  不保留源码/AST 扫描、配置/文档快照、完整清单比对、mock 命令回放或第三方语义测试；不复制
  薄脚本、替换路径或伪造安装器搭建测试。已有低价值测试直接删除，不换写法补回。
  不采集或要求覆盖率，不为指标补测试；Go 保留 race 检查。
- 自有逻辑按影响做定向检查；跨模块静态检查用 `task check`，广泛行为变化用
  `task check:full`，范围以 [Taskfile](Taskfile.yaml) 为准，不运行包含用户排除模块的聚合任务。
  artifact 变化追加所属平台验证；原生 smoke 检查真实 payload，不重复版本/PATH 清单。
- Workspace 内构建/运行容器用 `/opt/podman/bin/podman`，context 为仓库根。
  静态检查、fixture 和历史基线都不证明实际环境已生效。

## Main Flows

[ControlPlane](src/codespace/control.py) 在占用 operation、验证最终 spec 后准备并部署资源；
Workspace 经 Agent bootstrap/checkout ready 后才发布 SSH route。生命周期与删除边界见
[控制面](src/codespace/AGENTS.md)，平台 artifact 与实例管理分离。

## Architecture

| 入口 | 负责范围与联动 |
| --- | --- |
| [控制面](src/codespace/AGENTS.md) | 配置、生命周期、Host maintenance；协议联动 [Agent](platform/container/workspace/agent/AGENTS.md) |
| [Workspace](platform/container/workspace/AGENTS.md) | 主 image、Resource、共享 home/s6；变化联动 macOS、Service、WSL |
| [Service](platform/container/services/AGENTS.md) / [Framework](platform/container/frameworks/AGENTS.md) | 独立 runtime 与 compute stack；ASR 从 Service 指南进入 |
| [macOS](platform/macos/AGENTS.md) / [WSL](platform/wsl/AGENTS.md) | 本机维护与派生 distribution，分别拥有应用/boot 边界 |
| [.agents/skills](.agents/skills/) / [.github/workflows](.github/workflows/) | 维护流程与 CI/发布入口 |

## External Interactions

控制面通过 SSH/Podman 修改 Host 资源，并向 provider 注册或撤销 deploy key；普通 remove
保留数据，purge/prune 才删除。安装、Home 装配、服务启停、发布与 Windows 导入均有独立
副作用边界，由所属模块说明；配置更新不代表运行期已应用，多个操作不构成整套事务。

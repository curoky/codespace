# Codespace

## Core Intent

以声明式配置管理个人开发环境，将持久数据与可重建的运行环境分离。macOS 是唯一 client，
Linux 是唯一受管 remote Host；本机控制面通过 OpenSSH 管理 Host 上的 rootful Podman。

- **Project** 是配置蓝图；**Workspace** 是指定 Host 上的命名实例，拥有持久数据、SSH
  入口和可选 repository checkout。
- **Service** 是 Host 级单例，配置声明 image、placement 和 container inputs。
- **WSL** 从 Workspace filesystem 派生本地 distribution，不属于受管 Host。

## Key Contracts

- 配置表达 desired state，Podman labels/inspect 表达 actual state；不以当前配置补齐
  已部署 metadata，不自动迁移过时资源。
- 依赖方向为 `web -> control -> workspaces/services -> runtime`；Web 不拥有业务状态，
  runtime 不读取应用配置，container artifact 不包含控制面逻辑。
- 同类资源写操作共用 identity、互斥与错误记录；副作用前校验输入、ownership、凭据与最终
  spec。失败保留现场，不伪装成功或自动 rollback。
- 异步子任务属于发起它们的请求/操作；失败或取消时先终止并等待全部关联任务，再清理
  文件。线程不随包装协程取消而停止，必须等待其完成才能释放文件或容量。
- 自管 archive 安装先校验 checksum、staging 解包和 layout/executable，再发布与 EXIT
  清理；准备失败保留已有安装。原生 package manager 使用自身维护机制。
- 只抽取语义相同且有明确 owner 的能力，不因外观相似合并业务算法；不增加 `common`、
  `utils`、compatibility package、fallback 或迁移层。
- 当前用户路径用 `$HOME`、`~` 或 home API；固定用户 `x` 的初始化、rootfs、跨 stage COPY
  和 mount 合同用绝对路径，不用带用户名的 tilde 或额外账户查询。应用路径展开须确认原生
  支持；macOS 原生字段不支持展开时可用 `/Users/x`，不增加模板替换或 Shell wrapper。
- 自管 SDK/runtime 与语言 CLI 放在 `$HOME/.local/opt`，macOS/Workspace 相对布局一致；
  可移植 Node/Python CLI 与默认 runtime、binding、profile、editor 路径同步，Linux-only
  CLI 独立声明。Rust SDK 精确锁定，不用浮动 channel；用户数据/cache/manager 保持原生布局。
- 工具默认配置按 [maintain-tool-config](.agents/skills/maintain-tool-config/SKILL.md) 维护：
  Workspace/macOS 保持语义和相对布局一致，WSL 继承共享来源；不将文件设置反向导出。
  macOS 仓库固定在 `~/workspace/codespace`，原生配置路径/include/source 优先直读最终来源；
  仅必要的发现入口或可写配置保留 Home 分发，link 不经中转，copy 须逐项说明必要性。
  保留的分发目标仍强制覆盖；环境 selector 须覆盖实际启动入口，不整体重定向配置/数据根。
  凭据/本机状态不写回仓库；仓库同步不代表运行期已应用。
- 通用 AI 工作手册以 Workspace home rootfs 为共享来源，macOS 按声明条目链接；平台环境
  规则由对应平台拥有，依赖容器服务或 secret 的 skills 不跨平台分发。项目维护 skills
  留在 `.agents/skills/`，不作为用户级工作手册安装。两端 Codex 全局规则保持完整文件，
  Antigravity 复用该单文件规则，通用协作正文与 Trae rule 同步，不使用模板生成。
- 不修改无关用户、工作树或远端状态；真实 token、secret 与机器配置不得提交。
- Shell 用 `#!/usr/bin/env bash`。

### Documentation

- 配置即文档：值、清单和依赖以声明为准；配置局部的重要上下文（用途、发现/覆盖语义、
  条件、原因与例外）在文件头部或相关字段旁维护，不在 `AGENTS.md` 逐文件解释。
  不支持注释的格式保持原生 schema，必要说明放在直接消费它的代码旁，不新增说明文件。
  `AGENTS.md` 只保留职责、跨文件/模块合同、流程、验证与必要入口；修改配置时先读其注释。
- 按 [write-agents-md](platform/container/workspace/rootfs/home/x/.codex/skills/write-agents-md/SKILL.md)
  维护项目指南；行为变化同步最近文档，共享用户规则正文同步对应平台与工具。
  按需使用 `DESIGN.md`，不新增 `README.md`。
- 测量/基线作为带日期和口径的数据产物，不代替当前验证。测试不能代替约束原因，
  注释只解释代码无法表达的约束或外部兼容原因。

### Validation

- 普通声明式配置、默认值、版本/软件清单、启动参数、文档和分发链接变更，默认直接
  review `git diff`，核对来源、消费者及跨平台同步；不为此新增或维护测试，也不机械运行
  全仓检查。语法或原生消费语义不确定时，做一次针对性的解析/命令验证。
- 测试只保留有实际回归价值的自有逻辑：状态转换、合并/解析算法、失败/取消、副作用
  边界、数据和凭据保护。新增测试须能说明具体会坏掉的行为；用最少代表场景覆盖分支，
  不穷举无差别组合。同一行为在合适层级测一次，不为覆盖率或每次改动补测试。
  保留测试按行为组织，重复准备使用局部 fixture/helper，同类场景用参数表整合；不引入
  通用测试框架，也不把无关行为塞进同一个用例。
- 禁止用源码字符串/AST 扫描、配置/文档快照、完整清单比对、mock 命令回放锁定实现；
  不重测第三方工具的默认值、文件发现和优先级。调用原生工具或套上“装配合同”名称
  不构成保留理由。已有低价值测试直接删除，不换一种写法补回。
- Shell 命令粘合、profile、s6 启动声明与镜像软件装配默认 review diff；不为薄入口复制
  脚本并改写路径搭建假环境，也不伪造下载器、校验和与包管理器重演安装流程。
  CI 原生 smoke 只确认实际 payload 可运行，不重复版本、PATH、工具清单或第三方内部行为。
- 自有代码变化按影响选择定向检查；广泛行为变化运行 `task check:full`，跨模块静态
  检查用 `task check`，范围以 Taskfile 为准。用户排除某模块时执行其余检查，不运行
  包含它的聚合任务。
- 文档变更 review 内容归属、链接与适用的分发一致性；`task check` 不检查 Markdown
  引用，文档检查不执行安装、部署或真实数据操作。
- artifact 行为变化追加所属文档的构建/export/平台验证，通用检查不能替代。在 Workspace
  内构建/运行容器用 `/opt/podman/bin/podman`，context 为 repository root；CI 入口由 workflow 拥有。

## Main Flows

[CLI](src/codespace/cli.py) 启动 Web，[ControlPlane](src/codespace/control.py) 编排 domain
与 runtime；Workspace/Service lifecycle 的细节由 Control Plane 文档拥有。

```mermaid
flowchart LR
    Request["create / apply / rebuild"] --> Check["占用 operation；校验最终 spec"]
    Check --> Prepare["准备 image/data"]
    Prepare --> Deploy["创建或替换 container"]
    Deploy --> Workspace["Workspace：Agent bootstrap/checkout"]
    Workspace --> Ready["ready 后发布 SSH route"]
    Deploy --> Service["Service：replace reconciliation"]
```

平台独立构建 artifact：Workspace 提供基础 filesystem/runtime/Agent/s6，Resource 提供
可选工具，Service/Framework 拥有自身环境，WSL 继承 filesystem 后叠加本地 boot 合同。

## Architecture

控制面管理部署与连接，container artifact 提供运行环境；macOS 维护本机 client，WSL
消费 Workspace filesystem。下层文档继承共享约定，按任务加载局部上下文。

| 路径 / 入口 | 职责与阅读时机 | 联动上下文 |
| --- | --- | --- |
| [config.example.yaml](config.example.yaml) / [config.py](src/codespace/config.py) | 控制面配置示例、覆盖语义与 schema | 字段变化联动最终 spec、runtime 映射与配置测试 |
| [src/codespace](src/codespace/AGENTS.md) | CLI、Web、domain、runtime 与 Host maintenance | Agent 协议变化读 [Workspace Agent](platform/container/workspace/agent/AGENTS.md) |
| [platform/container/workspace](platform/container/workspace/AGENTS.md) | Workspace/Resource image、rootfs、s6、Agent 与独立工具 | 共享 profile/home 联动 macOS；共享 filesystem/s6 联动 Service/WSL |
| [platform/container/services](platform/container/services/AGENTS.md) | Host singleton image、共享 s6 与各 leaf runtime | 共享 s6 变化同时读 Workspace 文档 |
| [ASR](platform/container/services/asr/AGENTS.md) | Scheduler、Models、Client 的独立语音处理链 | 部署与回归分别读该模块的下层指南 |
| [platform/container/frameworks](platform/container/frameworks/AGENTS.md) | 按 combo 构建 compute stack | 对应 framework 的 Dockerfile/build script |
| [platform/macos](platform/macos/AGENTS.md) | 本机软件、dotfiles、后台服务与 client SSH | 共享 profile/home 变化同时读 Workspace 文档 |
| [platform/wsl](platform/wsl/AGENTS.md) | flat rootfs build/export、WSL boot 与 Windows wiring | filesystem/s6 变化同时读 Workspace 文档 |
| [tests](tests/) / [Taskfile.yaml](Taskfile.yaml) | 控制面及 artifact 回归、统一检查入口 | Go、macOS 与 ASR 的局部验证由模块拥有 |
| [scripts](scripts/) / [.github/workflows](.github/workflows/) | 本机启动、CI 检查与 artifact 发布 | 发布输入及平台验证要求见所属模块 |
| [.agents/skills](.agents/skills/) | 本项目跨平台工具配置、macOS 维护与 ASR 实测工作流 | 通用用户 skills 的来源见 Workspace 文档 |

## External Interactions & Side Effects

- **Client/Host 管理**：控制面读本机配置、csecret 与 OpenSSH，写动态 SSH route；通过
  SSH/Podman 修改 Host container、secret、volume 与受管 data，访问 GitHub/GitLab
  注册或撤销 deploy key。普通 remove 保留 data；显式 purge/prune 的边界由控制面拥有。
- **macOS 维护**：从声明上游下载软件，安装或清理软件及 home 目标，按显式操作改变
  LaunchAgent/默认应用；替换可覆盖原目标内容，完整读写范围与失败状态见 macOS 文档。
- **Artifact 与运行期**：构建访问配方声明的 registry/软件源，写本地 image/cache；
  发布工作流写 registry。Workspace 启动读取 secret、初始化容器内配置与用户环境，
  Agent checkout 访问 repository；Service 的数据/网络边界由 leaf 拥有，support 的
  定时任务通过 Host socket 拉取和清理 Host 镜像。
- **ASR 与 WSL**：ASR 上传音频并发布结果，模型下载与语料回归有各自持久目录；WSL
  export 写本机归档，显式导入、boot 和 keep-alive 分别改变 distribution 与 Windows 状态。
  这些操作的临时清理、覆盖和部分失败语义由对应模块说明，不视为整套事务。

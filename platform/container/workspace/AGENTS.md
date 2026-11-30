# Workspace Image

## Scope

主 image 提供不依赖 Resource 即可启动的交互式环境、runtime/rootfs 与静态 s6 graph；
只读 Resource 提供可选工具，实例配置由控制面拥有。Go executable 在构建期编译，
运行期不安装依赖。

## Key Contracts

### Image & Payload

- 基础 runtime/默认 service 不依赖 Resource，缺 payload 时可选链接允许悬空。immutable
  内容与 s6 graph 构建期完成；恢复 [archive](rootfs/etc/s6/archive/) definition 时更新
  bundle 并重建，不在启动时重建 graph。
- 通用 AI rules/skills 随 home rootfs 分发，不在构建或启动时从外部仓库安装。共享 skills
  在 Codex source 维护，Trae 与 Antigravity 用逐项相对链接。
  无症状环境体检使用 [Workspace Doctor](rootfs/home/x/.codex/skills/doctor-workspace/SKILL.md)，
  分别检查基础系统与已部署镜像定制环境；快速入口有界并行采集并默认输出紧凑事实，
  只对必要异常深入，不隐式修复、
  提权或操作 Host。依赖按 helper lock 在运行时的临时 uv 环境准备，不预装到镜像；
  该容器专属 skill 不分发到 macOS。
- Resource Python 在固定 mount path 安装完整 payload；主 image 只链接 runtime 供 uv
  discovery，不移动 virtualenv 或改写 binding。主 image CLI 绑定默认 interpreter，
  Resource TensorBoard 保留独立 binding。
- 构建期调用 Node/Java installer 前显式设置 `HOME=/home/x`，确保安装目录与固定 runtime
  binding 对应运行用户；installer 位于 Node/Java 根，不混入 payload runtime。

### Ownership & Initialization

- root service 只用 root-owned 命令路径；用户 `x` 的挂载身份与 Host 一致，s6 用户服务
  显式设置 HOME。用户软件/cache 与系统内容分离。
- Workspace 的 [rc.init](rootfs/etc/s6/skel/rc.init) 在 `s6-rc-init` 完成后、启动
  bundle 前授权组 `5230` 读 supervision 状态，不开放 control/event。
  Service 拥有独立 `rc.init`；WSL 使用独立 boot，不应用 Workspace 的启动授权。
- Runtime 装配用 `COPY --chown` 设置 home/payload 归属，系统 rootfs 保持 root-owned；
  保留 `COPY --link` 的独立 payload 缓存。rootfs/standalone tools 到位后配置系统与生成
  s6，再复制 SDK；后续不能添加依赖完整 filesystem 的 `RUN`，避免热构建解包/合并所有
  大型层，不递归改写已复制的 SDK。
- Workspace、加密数据、Podman 与 T3 挂载根只初始化，不递归 chown、迁移或清理已有数据；
  home-init 的递归归属调整仅限声明的 IDE 目录。

### Runtime Environment

- Shell 保持原生启动规则；默认环境/PATH 的装配合同见共享 [app.sh](rootfs/etc/profile.d/app.sh)。
- 工具默认文件由 [home rootfs](rootfs/home/x/) 分发；s6 不自动加载 Shell profile，共享文件
  由消费者直接读取，启动专属设置留在 definition。WSL 继承文件/profile，不依赖控制面注入环境。
- GCC 由 Nix、LLVM 由 Resource 提供，不改变 Framework/CUDA 兼容组合；Go/LLVM 精确
  目录用 minor/major 相对链接保持入口稳定。rustup/SDK 与运行期 CARGO_HOME 分离，
  `~/.cargo` 保留用户 CLI/cache。
- 依赖 `/workspace` 的 service 必须依赖 gocryptfs-workspace；credential 从 runtime secret
  读取，缺失直接失败。添加依赖不隐式启用可选服务，service 默认监听 loopback；
  需要 Host publication 的服务在所属 definition 中显式声明非 loopback 监听。
- package metadata 留在所属 image/manager，不重复安装；binman launcher/store/profile
  作为完整 payload，调用稳定入口，不硬编码 content-addressed store 内部路径。
- Conda ToS 用系统 metadata 供 root/x 共用；条款变化显式接受并同步 rootfs，不自动接受
  未来版本。
- 内置 rootless Podman 只服务 Workspace 用户，不连接 Host、不共享持久 storage 或迁移
  driver。保留 subordinate IDs/setuid helper/必要权限/unlimited pids；GPU CDI 按运行期
  注入设备/driver 生成，内部 runtime 配置由 [containers.conf](rootfs/etc/containers/containers.conf) 拥有。

### Pitfalls

- Linux LLVM archive 不含 sysroot；Clang 项目须显式配置 Nix GCC headers、启动对象与
  runtime/linker，不能用 `clang --version` 或单个 `--gcc-install-dir` 证明可用，也不加 wrapper
  或重复 compiler 隐藏限制。
- 系统认证依赖发行版 setuid su 与静态 sudo 可校验的 SHA-512 hash，软件替换/密码初始化
  不能丢失这两个条件。root-password 以 `x` 从 csecret 读取 `codespace_root_password`，
  再由 root 调用 chpasswd；只接受非空单行密码，不挂载独立的 Podman password secret。
  WSL 显式跳过初始化。
- ORAS setup Action 使用内嵌 release 列表；升级 CLI 同时核对 Action 的版本/平台支持。

### Validation

artifact 行为变化构建 Dockerfile 的最终 `workspace` target，验证无 Resource 也能启动。
发布配方变化另运行 `docker buildx bake -f platform/container/workspace/docker-bake.hcl --print`，
核对 variants、tags、cache refs 和 output；`--print` 不构建或发布镜像。
定时 source 同步的本地 remote 回归见 [test_workspace_pull_sources.py](../../../tests/test_workspace_pull_sources.py)。
工具默认配置与 AI 正文/分发链接按根指南 review diff，共享 profile/home 同时核对
[macOS 装配](../../macos/AGENTS.md)。Shell 的 PATH、SSH 登录和自有补全逻辑回归见
[test_shell.py](../../../tests/test_shell.py)，SSH 补全需要 Zsh 的 `zsh/zpty` 模块；缺失时
记录未验证范围。fixture 不证明真实 GUI、服务或平台已生效。
Paseo 启动/认证逻辑变化运行 [tests](../../../tests/test_workspace_paseo.py)，追加主 image 的原生模块、
daemon/Web UI、s6 readiness 与 Codex 验证；fixture 不证明真实 LLMBox 模型权限。
T3 Code 启动/认证逻辑变化运行 [tests](../../../tests/test_workspace_t3code.py)，追加最终 image 的用户入口、
原生 policy/PTY、server/Web UI、s6 readiness、停止与持久状态验证；无 Resource 也须可用，
fixture 与 `--version` 不证明真实 LLMBox 模型权限。
[ai.bats](../../macos/tests/ai.bats) 保留 home 装配的数据保护和历史重写回归；历史重写
helper 依赖 GNU `date`，在 disposable repository 中验证，不改写本仓库历史。
Doctor helper 的 cgroup、软件入口与日志隐私回归见 [tests](../../../tests/test_workspace_doctor.py)；
fixture 不证明真实服务 readiness，原生检查仍受当前权限与可选 payload 限制。
Resource 可在仓库外临时配方裁剪无关工具，但保留受影响工具的真实 payload/binding/权限/
测试；接口变化同时检查主 image 的挂载、链接与调用。discovery 测试从真实 runtime 构造
链接，不借用 Homebrew/系统 Python 布局。完整矩阵由 CI 构建，交付说明裁剪与未验证范围；
共享 filesystem/s6 变化按根索引联动 Service/WSL。

## Main Flows

构建装配 rootfs/runtime/executable/graph，启动按 s6 声明初始化用户、挂载与依赖服务。
[custom-job](rootfs/etc/s6/s6-rc.d/custom-job/run.sh) 以 `x` 从 csecret 读取初始化输入，
发布 LLMBox profile/auth 后执行安装；安装任务只在服务启动时执行。

[crontab](rootfs/etc/supercronic/crontab) 调用 [pull-sources](rootfs/opt/codespace/bin/pull-sources)，
只处理容器环境 `CODESPACE_SOURCES` 声明的 checkout。仅在工作区干净且可 fast-forward
时更新；特殊 index 标记、sparse checkout、submodule 或 checkout filter 都保守跳过。
不 stash/reset/rebase、执行 hooks/自动维护或覆盖 ignored 文件；fetch 只更新当前 upstream
的 tracking ref，随后复查状态并同步固定 commit。仅网络 fetch 限时，避免超时中断本地写入。
不提供与人工编辑/Git 操作的隔离，也不保证新代码运行正确；失败或中断不回滚已完成的
Git 写入，单 source 失败继续处理其余项并以非零状态记录，日志由 supercronic 拥有。

macOS helper 从本仓库 GHCR/ORAS 获取，首次安装需先发布，不含 runtime/manager/Shell；
Linux image 从源码构建，不依赖 helper tag。构建/发布入口见
[publish-workspace-tools](../../../.github/workflows/publish-workspace-tools.yaml)。

Paseo 的配置与启动边界见下表；Host publication 由[控制面配置](../../../config.example.yaml) 拥有。
T3 Code 由 s6 常驻，依赖 workspace 挂载与 custom-job；原生 policy 固定受管 Codex 入口，
其余默认值可由用户覆盖。`~/.t3` 的持久化由控制面 bind 声明拥有，不依赖 workspace 链接；
Paseo 与 T3 共用 image 分发的 LLMBox Codex home，配置/rules/skills 链接及 Codex 会话/
运行状态共享，但不与默认 `~/.codex` 共享状态，也不随 `~/.t3` 挂载持久化；不迁移旧目录。
经 container port publication 直连 Host，不走 SSH tunnel；只在可信 LAN/VPN 暴露，公网须
额外配置 HTTPS 与防火墙。在容器终端运行 `t3 pair` 获取配对链接；直连时使用 Host 地址，
保留链接的配对 token，s6 日志不保存启动配对 token。管理进程用 s6，不运行
`t3 up/service/update`；policy 与启动边界见下表。

## Architecture

Go Agent/tools 共用 [go.mod](go.mod)；构建输入、默认值与业务入口分别由以下来源拥有。

| 路径 / 入口 | 职责与阅读时机 |
| --- | --- |
| [Dockerfile](Dockerfile) / [resource.Dockerfile](resource.Dockerfile) | 主 image 与可选 payload 的 runtime、CLI 声明和装配；[scripts](scripts/) 拥有构建期安装/系统配置 |
| [docker-bake.hcl](docker-bake.hcl) / [publish-workspace-images](../../../.github/workflows/publish-workspace-images.yaml) | 同一 BuildKit solver 共享 variants 的软件阶段；各 target 独占 cache manifest，workflow 拥有全量刷新与发布互斥 |
| [binman.yaml](config/binman.yaml) / [binman-resource.yaml](config/binman-resource.yaml) | 两个 image 的 standalone 工具与版本；其余 package 由配方所属 manager 声明 |
| [app.sh](rootfs/etc/profile.d/app.sh) / [home rootfs](rootfs/home/x/) | 共享工具环境、用户配置与 Shell 入口；变更联动 [macOS](../../macos/AGENTS.md)，[WSL](../../wsl/AGENTS.md) 继承 filesystem |
| [Config Surfaces](../../../.agents/skills/maintain-tool-config/references/config-surfaces.md) | 工具的文件/环境映射、优先级与原生例外；维护默认配置时阅读 |
| [Workspace Agent](agent/AGENTS.md) | bootstrap、checkout 授权与 Git-state 协议；变更时联动控制面 client |
| [node-tool](tools/node-tool/AGENTS.md) / [java-tool](tools/java-tool/AGENTS.md) | 隔离 CLI 安装、payload 布局与 runtime binding |
| [Codex LLMBox](tools/codex-llmbox/AGENTS.md) | OAuth、离线 token helper 与模型目录；初始化由本模块的 custom-job 拥有 |
| [LLMBox template](rootfs/home/x/.codex/llmbox.config.toml.template) / [use-secrets](rootfs/home/x/.codex/skills/use-secrets/SKILL.md) | profile 局部限制与密文维护入口；修改认证配置或重新登录时阅读 |
| [Paseo config](rootfs/home/x/.paseo/config.json) / [run.sh](rootfs/etc/s6/s6-rc.d/paseo/run.sh) | 原生开关与启动/认证、共享 LLMBox Codex home 的消费入口 |
| [T3 Code policy](rootfs/etc/t3code/policy.json) / [run.sh](rootfs/etc/s6/s6-rc.d/t3code/run.sh) | 原生默认值、非 loopback 启动与共享 LLMBox Codex home 的消费入口；Host publication 由控制面配置拥有，WSL bundle 不启服务 |
| [Csecret](tools/csecret/AGENTS.md) | secret CLI 与密文读写；消费者拥有认证和凭据分发 |
| [s6 definitions](rootfs/etc/s6/s6-rc.d/) / [default bundle](rootfs/etc/s6/s6-rc.d/default/contents.d/) / [archive](rootfs/etc/s6/archive/) | 依赖、默认启用项与归档定义；共享变化联动 Service/WSL |
| [Codex template](rootfs/home/x/.codex/AGENTS.md) / [skills](rootfs/home/x/.codex/skills/) | 分发的用户级规则与通用 skills；Antigravity 相对链接复用单文件规则，环境正文同步 [Trae rule](rootfs/home/x/.trae/user_rules/container-environment.md)，按消费用途组织 |

## External Interactions & Side Effects

- **Build**：读取 Dockerfile、manifests 与 rootfs，从声明的软件源/registry 下载到 image
  与构建 cache；配置容器 filesystem 和 s6 graph。构建期装配密文，不读取运行期 key。
- **Startup Reads**：s6 读取控制面注入的 environment、mount 与 runtime secret；用户任务
  经 csecret 读取认证/初始化输入，网络服务地址由配置或对应 definition 拥有。
- **Container Writes**：创建 deploy key、初始化受管挂载与 IDE 目录权限，写服务日志、
  用户 auth/profile 和工具安装结果。[root-password](rootfs/opt/codespace/bin/init-root-password)
  更新容器 root 密码；[hosts-blackhole](rootfs/opt/codespace/bin/init-hosts-blackhole)
  在运行期 `/etc/hosts` 追加受管条目。操作不修改 Host 账户或 Host 系统配置。
- **Network & Mounts**：Agent 访问 repository；GitHub/Atuin 登录访问各自服务，custom-job
  从 secret 指定地址下载并执行用户安装程序，其副作用由安装程序拥有。
  [mount-secret](rootfs/opt/codespace/bin/mount-secret) 通过 WebDAV/FUSE 挂载共享目录，
  gocryptfs 打开受管数据；内置 rootless Podman 使用容器内的用户存储。
- **Failure State**：初始化不是整套事务，失败可保留已完成的配置/安装步骤与日志。
  custom-job 准备失败保留旧 profile/auth；两份文件依次发布，发布或后续安装失败不回滚。
  checkout 与凭据失败的局部保障见 Agent/Csecret/LLMBox 指南。

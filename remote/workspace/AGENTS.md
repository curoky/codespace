# Workspace Platform

## Scope

Linux Host 上的主力交互式开发环境。主 image 提供工具链、默认配置和容器内服务，
只读 Toolpack 提供可选工具 payload，不是独立运行的容器。实例的 placement、挂载和
checkout 编排归 [Control Plane](../../control/AGENTS.md)。

[Bake](docker-bake.hcl) 统一拥有发布参数与主 image runtime base matrix；CI 分别选择
`workspace` / `toolpack` target。软件和固定 stage image tag 读 [Dockerfile](Dockerfile)、
[Toolpack 配方](toolpack/Dockerfile) 与 [config](config/)，固定 stage image 不锁 digest。

## Key Contracts

### Image & Toolpack

- 主 image 默认 runtime/service 不依赖 Toolpack；可选链接允许悬空。executable、依赖和
  s6 graph 在构建期完成，恢复 archive 服务须更新 bundle 并重建。
- Toolpack 在最终 mount path 安装完整 payload，不移动 virtualenv 或改写 binding。
  binman launcher/store/profile 整体分发，调用稳定入口；installer 显式使用目标用户 HOME。
- 大型 SDK 层保持独立 `COPY --link` 缓存；filesystem 配置与 graph 生成在复制 SDK 前完成，
  之后不增加全 filesystem 的 RUN 或递归改写 SDK，避免热构建解包所有大型层。
- Linux LLVM archive 不含 sysroot，项目必须配置兼容 headers/启动对象/runtime/linker；
  不用 wrapper 或重复 compiler 隐藏限制，版本输出不证明可编译。
- [Home rootfs](rootfs/home/x/) 为共享开发默认值的来源，不是运行中用户 Home 的备份；
  image 内调整默认值须改声明再重建，跨平台消费者按下文联动。

### Runtime & Persistence

- [s6 source](rootfs/etc/s6/s6-rc.d/) 按生命周期职责分组，编译调用方显式传入 source
  目录，不递归扫描或展平。服务名全局唯一，依赖按服务名声明，不靠目录顺序。
  单 job 脚本放在 job 目录，由 run/up/finish 调用；共享 CLI 保持独立入口。
- 系统 rootfs/root service 命令保持 root-owned，用户挂载身份与 Host 一致。s6 用户服务
  显式设置 HOME，不假定加载 Shell profile；依赖 workspace 的服务声明挂载依赖，缺凭据失败。
- 持久挂载根只初始化，不递归 chown、迁移或清理已有数据；home-init 递归调整限于 IDE 目录。
  Workspace 的 supervision 只读授权不得开放 control/event，也不推广到 Service。
- 内置 rootless Podman 与 Host rootful Podman 隔离，不共用持久 storage 或迁移 driver；
  保留 subordinate IDs、setuid helper、运行权限和无限 pids，GPU CDI 依据实际注入设备生成。
- 服务默认 loopback，需 Host publication 时显式声明；可选服务不因补依赖而启用。
  非 loopback UI 只面向可信 LAN/VPN，公网需 HTTPS/防火墙；常驻进程由 s6 管理。

### Bootstrap & User Services

- Workspace Agent 在凭据共享挂载成功后启动，避免 Kerberos checkout 抢先读取缓存；
  secret-mount 前台运行并由 s6 监督，远端 WebDAV 和 x 的 FUSE 目录读取成功后才通知 readiness；
  finish 有界清理残留挂载，不删除缓存或凭据。挂载失败不进入 bootstrap，不自动重试
  失败的 checkout。Paseo/T3 当前工作目录为 /workspace，须等待
  Workspace filesystem 就绪，不以 Agent 进程启动替代 checkout ready。
- LLMBox 初始化直接覆盖最终 profile/auth，不校验过期时间；失败可能留下部分写入结果。
  Trae CLI 独立安装，不作为 Paseo/T3 启动前置。Paseo/T3 共用服务
  Codex home，和默认 Codex 状态隔离；服务 Codex 会话与 SQLite 数据由子目录 bind
  持久化，不遮蔽 image 内的共享配置/rules/skills 链接，不迁移旧目录或清理状态。
- 自动 source 更新只允许干净 checkout 的 fast-forward，不 stash/reset/rebase、执行 hooks
  或覆盖用户文件；仅网络 fetch 限时，不以超时中断本地写入，不承诺与人工 Git 操作隔离。
- 认证保留发行版 setuid su 和静态 sudo 支持的密码 hash；root 密码由 csecret 提供，
  不增加独立 password secret。Conda 条款变化须显式接受，不自动接受未来版本。

## Change Entry Points

- Workspace Shell 默认环境读 [app.sh](rootfs/etc/profile.d/app.sh)。Home rootfs 的共享
  配置联动 [macOS](../../macos/AGENTS.md) 分发。
- 用户 rules/skills 随 rootfs 分发，不在构建/启动时从外部仓库安装；共享 skills 在 Codex
  来源维护。容器诊断用 [doctor-workspace](rootfs/home/x/.codex/skills/doctor-workspace/SKILL.md)，不隐式修复或操作 Host。
- 协议读 [Agent](agent/AGENTS.md)；CLI 安装与 binding 读 [node-tool](../../tools/node-tool/AGENTS.md)、
  [java-tool](../../tools/java-tool/AGENTS.md)；认证读 [Csecret](../../tools/csecret/AGENTS.md)、
  [Codex LLMBox](../../tools/codex-llmbox/AGENTS.md) 和 [profile template](rootfs/home/x/.codex/llmbox.config.toml.template)。
- [pull-sources](rootfs/opt/codespace/bin/pull-sources) 拥有自动更新边界；服务监听、policy、
  credential 与持久路径读所属 rootfs/definition。初始化失败可能保留部分结果，不修改 Host 账户。

## Validation

本地构建用 [build.sh](build.sh)；Toolpack 使用 `--toolpack`。仅 IPv6 的构建环境给
Coursier 传 `--build-arg PREFER_IPV6=true`。artifact 变化构建最终
`workspace` target，验证无 Toolpack 也能启动。Toolpack 定向构建可
裁剪无关工具，但保留实际 payload/binding/权限并说明未验证范围；挂载接口变化覆盖主 image。
共享 filesystem/s6 变化联动 [Service](../AGENTS.md)，普通声明按根指南 review。

服务行为变化验证认证、readiness、停止和持久状态；AI 入口实际验证模型权限，T3 追加
policy/PTY。Doctor 和 source 更新回归见 [tests](tests/)；Agent 协议修改也运行 [控制面测试](../../control/tests/workspaces/)。
发布变化核对 [docker-bake.hcl](docker-bake.hcl) 的 `--print` 结果与
[主 image workflow](../../.github/workflows/publish-workspace-images.yaml) 与
[Toolpack workflow](../../.github/workflows/publish-workspace-toolpack.yaml)；macOS helper 需先发布
[产物](../../.github/workflows/publish-tools.yaml)，Linux image 从源码构建。

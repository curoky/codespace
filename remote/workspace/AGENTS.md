# Workspace Platform

## Scope

交互式开发环境。[主镜像](Dockerfile) 可独立运行；[Toolpack](toolpack/Dockerfile) 是
可选的只读工具卷。[Home rootfs](rootfs/home/x/) 是共享配置基线，不是运行态备份；
修改默认值联动 [macOS 分发](../../macos/AGENTS.md)。实例编排归 [Control Plane](../../control/AGENTS.md)。

## Image & Runtime

- 工具、rules/skills 和 s6 graph 在构建期装配，不在启动时下载规则或补依赖。
  Toolpack 可选链接允许悬空；payload 在最终 mount path 安装，不搬迁 virtualenv
  或改绑 runtime。CLI installer 合同见 [Tools](../../tools/AGENTS.md)。
- 系统配置与 graph 在大型 SDK 的独立 `COPY --link` 层之前完成，避免热构建重新解包。
  LLVM archive 不含 sysroot，编译验证须使用兼容 sysroot/linker，版本输出不够。
- 持久挂载只初始化根目录，不递归改属主或清理数据；`home-init` 的递归调整限于 IDE 目录。
  Workspace 用户只能观察 supervision，不得访问 control/event。不与 Host rootful Podman
  共用 storage，保留 rootless 所需的 subordinate IDs、setuid helper 和 pids 设置。
- [s6](rootfs/etc/s6/s6-rc.d/) 管理常驻进程，监听默认 loopback。依赖挂载的进程须声明
  readiness 前置条件；Paseo/T3 等待 Workspace filesystem，不依赖 Trae 安装。
  两者共享专用 Codex Home，只挂载会话/数据库子目录，不遮蔽镜像配置和技能。
- LLMBox 初始化直接覆盖 profile/auth，失败可能留下部分写入；root 密码由 csecret 提供，
  保留发行版的 setuid su 和静态 sudo 可用的密码 hash。
- [pull-sources](rootfs/opt/codespace/bin/pull-sources) 只 fast-forward 干净 checkout，
  不执行 hooks 或覆盖用户文件。仅 fetch 限时，不中断本地写入。

## Workspace Agent

- [Agent](agent/) 在前台 WebDAV/FUSE 挂载以 `x` 验证可读后才启动，避免提前 checkout。
  挂载清理须有界且不删数据；不自动重试失败的 checkout。Agent 只消费注入输入，
  通过受限父目录下的 Unix socket 服务，不接 provider token 或管理 Host。
- Bootstrap 成功才 ready。Git-state 覆盖所有 checkout 的未提交与未推送状态，
  包括 detached HEAD，排除 checkpoint refs。Checkout 不覆盖非 Git 目标，也不是跨仓库事务。
- Deploy private key 留在容器。T3 短期配对和 Paseo 密码按请求返回、不缓存或记录，
  不接管 daemon、启用 relay 或改数据库；取消或关闭须终止并等待在途外部命令。

## Validation

- [build.sh](build.sh) 构建最终 `workspace`，验证无 Toolpack 启动；`--toolpack` 验证
  实际 payload/binding。仅 IPv6 构建给 Coursier 传 `--build-arg PREFER_IPV6=true`。
  共享 s6 变更联动 [其他镜像](../AGENTS.md)。
- 服务变更验证认证、readiness、停止与状态；AI 验证实际模型权限，T3 加查 policy/PTY。
  Agent 协议用真实 socket/executable 验证，联动 [控制面测试](../../control/tests/workspaces/)。
- 发布变更核对 [Bake](docker-bake.hcl) 的 `--print` 与
  [主镜像](../../.github/workflows/publish-workspace-container-images.yaml)、
  [Toolpack](../../.github/workflows/publish-workspace-toolpack-image.yaml) workflow。
  macOS 安装器依赖 [发布产物](../../.github/workflows/publish-macos-cli-artifacts.yaml)，Linux 从源码构建。

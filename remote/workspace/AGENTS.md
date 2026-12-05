# Workspace Platform

## Scope

交互式开发[主镜像](Dockerfile)，不依赖可选 [Toolpack](toolpack/AGENTS.md) 即可运行。
实例编排归 [Control Plane](../../control/AGENTS.md)，容器协议读 [Agent](agent/AGENTS.md)。
[Home rootfs](rootfs/home/x/) 是共享配置基线，不是运行态备份；修改默认值联动
[macOS 分发](../../macos/AGENTS.md)。Shell 默认环境读 [app.sh](rootfs/etc/profile.d/app.sh)。

## Image & Runtime

- 基础工具、rules/skills 和 s6 graph 在构建期装配。Toolpack 链接可悬空。
  系统配置和 graph 在大型 SDK 的独立 `COPY --link` 层之前完成，避免热构建重新解包。
- Go SDK、Go 辅助工具、版本化 `clang-format` 和 Protobuf 不依赖 Toolpack；LLVM C++ SDK
  仍由 Toolpack 提供。
- 浏览器由项目管理，不进基础镜像。Playwright 项目用锁定版本执行
  `pnpm exec playwright install --only-shell chromium`，保持默认 headless Chromium
  （不设 `channel`）；Linux 运行库由项目的测试环境提供。镜像的 `xvfb-run` 用于
  其他需要 X11 的测试，默认 headless 测试不用它。
- 系统 rootfs 和 root 服务命令保持 root-owned。持久挂载只初始化根目录，不递归改属主或清数据；
  `home-init` 的递归调整限于 IDE 目录。开发用户只能观察 supervision，不得访问 control/event。
- Rootless Podman 不与 Host rootful Podman 共用 storage；
  保留 subordinate IDs、setuid helper 和 pids 设置。
- [s6](rootfs/etc/s6/s6-rc.d/) 管理常驻进程，监听默认 loopback。依赖挂载的进程须声明
  readiness 前置条件；Paseo/T3 等待 Workspace filesystem，不依赖私有工具安装。
  两者共享专用 Codex Home，只挂载会话/数据库子目录，不遮蔽镜像配置和技能。
- sshd 使用共享 Ed25519 主机身份，须有 `codespace_workspace_key` 才能启动；能读取该口令的
  用户也能解密主机密钥。镜像不包含客户端密文或私钥明文。
- `codex-llmbox-init` 通过加密启动脚本的 `--llmbox` 入口发布 profile/auth，是 Paseo/T3 的
  就绪前置条件，与私有工具安装独立。root 密码由 csecret 提供，保留发行版的 setuid su 和
  静态 sudo 可用的密码 hash。
- 容器和 WSL 在 `home-init` 后以 `x` 执行 csecret 启动脚本，提供 hosts blackhole 名单并
  安装私有工具（含 Trae CLI）。root 只校验脚本输出的域名并更新 `/etc/hosts`；其他服务不依赖
  该任务就绪。维护入口见
  [use-secrets](rootfs/home/x/.codex/skills/use-secrets/SKILL.md)。
- [pull-sources](rootfs/opt/codespace/bin/pull-sources) 只 fast-forward 干净 checkout，
  不执行 hooks 或覆盖用户文件。仅 fetch 限时，不中断本地写入。

## WSL Runtime

同一镜像在容器中以 s6 为 PID 1 启动 `default` bundle；WSL 由 Microsoft `/init`
按 [wsl.conf](rootfs/etc/wsl.conf) 调用 boot helper，从同一份编译好的 graph 启动
[wsl bundle](rootfs/etc/s6/s6-rc.d/bundles/wsl/)。WSL 不经过控制面编排；核对 bundle
成员时须同时检查传递依赖，以及它们需要的 secret、mount 和 environment。
导出及导入流程见 [Windows](../../windows/AGENTS.md)。

## Validation

[build.sh](build.sh) 构建最终 `workspace`，验证无 Toolpack 启动。改共享 s6 联动
[runtime consumers](../runtime/s6/AGENTS.md)；服务行为变化验证认证、readiness、停止和状态，
AI 入口检查实际模型权限，T3 加查 policy/PTY。发布变动核对 [Bake](docker-bake.hcl) 的
`--print` 与 [主镜像 workflow](../../.github/workflows/publish-workspace-container-images.yaml)。
WSL 导入、启动与 SSH 必须在 [Windows](../../windows/AGENTS.md) 验证。

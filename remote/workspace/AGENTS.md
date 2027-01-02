# Workspace

## Scope

维护交互式开发镜像、共享 Home 基线及容器和 WSL 启动。实例部署归
[Control Plane](../../control/AGENTS.md)。

## Key Contracts

- **配置与数据**：[Home rootfs](rootfs/home/x/) 是配置基线，不是运行态备份；改共享默认值核对
  [macOS 分发](../../macos/AGENTS.md)。Host 的 `cache` 整体挂载到 `/data`。启动时 `data-init`
  以 root 准备 `/data` 根目录，再以 `x` 把 [run.sh](rootfs/etc/s6/s6-rc.d/init/data-init/run.sh)
  列出的应用目录整体链接到 `/data`；未挂载时数据留在容器内。
  每个新容器用镜像文件覆盖 `/data` 中的同名文件一次，重启不再覆盖。读写这些目录的 job 须依赖 `data-init`。
  同名路径类型不同时也以镜像为准；从 rootfs 删除的文件会残留在 `/data`，需手动清理。
  `/data` 下的应用目录须属于 `x`，否则 `data-init` 失败并阻塞 `sshd` 和 T3。
  `~/.codex` 不持久化，`/data/.codex` 链接回它，供应用目录内的相对链接解析。
  T3 使用专用 Codex Home，会话和数据库保存在 `/data`，镜像仍提供配置和技能。
- **权限**：系统 rootfs 和 root 服务命令保持 root-owned；容器内 `x` 可观察 s6 状态，不得访问
  control/event。Rootless Podman 不与 Host Podman 共用 storage，保留 subordinate IDs、setuid helper
  和 pids 设置。
- **本地日志**：s6 job 追加写入 `/var/log/s6.<job>.log`，重启或重跑不清空，不自动轮转。
  Sudo 命令与 I/O 记录可能含敏感数据，只保存在 root 可访问的 `/var/log/sudo`，
  不经 HTTP 或 WebDAV 提供。
  [osqueryd](rootfs/etc/osquery/osquery.conf) 以 `x` 运行，查询结果留在私有 Home 状态目录，
  不进入日志浏览服务。它只用于 Workspace 本地排障，不是防篡改或宿主机级审计。
- **凭据**：`csecret` 只读 `/run/secrets/codespace_workspace_key`。标准容器由 Podman 挂载，
  WSL 由本机配置。Workspace 镜像在构建时锁定 root 密码。加解密维护见
  [use-secrets](rootfs/home/x/.codex/skills/use-secrets/SKILL.md)。
  `claude-login` 以 `x` 将 Claude Code OAuth token 写入 `0600` 的用户设置，供 CLI 和 T3 读取；
  该文件随 `~/.claude` 保存在 Host 的 `cache`，删除容器后仍保留。
  `antigravity-login` 以 `x` 将整份 `agy` OAuth 文件解密到 `~/.gemini/antigravity-cli/`，
  每次启动以密文为准覆盖；过期的 access token 由 `agy` 用其中的 refresh token 换新。
  T3 的 Antigravity 登录独立保存在 `~/.t3`，不由该 job 管理。
- **SSH 身份**：`sshd` 首次启动生成 Ed25519 host key，私钥留在容器或 WSL 实例的本地文件系统。
  容器重启复用该密钥，重建生成新密钥。容器高内聚、不运行常驻管理服务，对外仅提供
  [/opt/codespace/bin/workspace](rootfs/opt/codespace/bin/workspace) 作为控制面 `podman exec -u x` 的唯一交互入口。

## Main Flows

- **启动**：容器由 s6 PID 1 启动 `default`；WSL 保留 Microsoft `/init`，由
  [boot helper](rootfs/opt/wsl/boot.sh) 从同一份构建期 graph 启动 `wsl`，不经控制面注入配置。
  改 bundle 时同时核对传递依赖及所需的 secret、挂载和环境输入。
- **凭据轮换**：用 `claude setup-token` 生成 Claude Code token，回存 csecret 的
  `claude_code_oauth_token`，由 `claude-login` 在启动时装配。
  Antigravity refresh token 失效时，用 `agy` 重新登录，再将 `antigravity-oauth-token` 加密为
  [antigravity-login](rootfs/etc/s6/s6-rc.d/auth/antigravity-login/) 下的同名密文。轮换 Workspace SSH 登录密钥时，在
  仓库外生成 Ed25519 密钥，将[加密私钥](rootfs/home/x/.ssh/workspace_login_key_ed25519.gpg)和
  [公钥](rootfs/etc/ssh/authorized_keys/x)一同更新。清理临时私钥，重建 Workspace，在 macOS 运行
  [workspace-ssh.sh](../../macos/maintenance/workspace-ssh.sh) 更新本机私钥。
- **服务就绪**：挂载就绪依赖写入 [s6 graph](rootfs/etc/s6/s6-rc.d/)。受管容器通过
  `CODESPACE_WORKSPACE_ENCRYPT` 选择 `/workspace` 的视图，明文链接到 `/workspace.plain`，
  加密通过 gocryptfs 从 `/workspace.enc` 挂载。无挂载的 WSL 和独立容器使用本地
  `/workspace`。T3 等待工作区就绪和 LLMBox profile/auth，与私有工具安装独立。
  T3 label 未设时使用容器 hostname。
  各 job 启动时解密自己目录下的密文，明文写在密文旁，s6 停止时不删除。
  [hosts-init](rootfs/etc/s6/s6-rc.d/init/hosts-init/) 将原 `/etc/hosts` 备份为
  `/etc/hosts.bk`，再原样追加解密后的条目，保留 Podman 或 WSL 生成的内容，不去重。
  `extra-init`、`hosts-init` 和 `codex-llmbox-init` 独立启动；两个脚本 job 各自把
  解密脚本设为 `root:root 0644`，再以 `x` 执行。
- **仓库更新**：[pull-sources](rootfs/opt/codespace/bin/pull-sources) 只 fast-forward 干净的 checkout，
  只处理已登记的 checkout 清单而不扫描 `/workspace`，
  不执行 hooks 或覆盖用户文件；只给 fetch 设超时。

## Architecture

[Dockerfile](Dockerfile) 装配主镜像及启动 graph；Shell 环境从 [app.sh](rootfs/etc/profile.d/app.sh)
定位。发布矩阵由 [Bake](docker-bake.hcl) 定义。

[Service s6 基础镜像](../runtime/s6/Dockerfile) 复用 [安装脚本](scripts/install-s6.sh)
和 [Workspace rootfs 中的 s6 文件](rootfs/etc/s6/)，使用自己的启动 graph。
Control 复用安装脚本和部分 skel。

### Toolpack

[Toolpack](toolpack/Dockerfile) 独立构建，按需只读挂载到 `/opt/toolpack`，不运行服务。
主镜像必须能在无此挂载时启动。构建时直接按最终路径安装，不搬迁 virtualenv、不改绑 runtime，
也不带入构建工具。Binman launcher 和 store 一起分发，Java CLI 复用主镜像 JDK。
LLVM 不带完整 SDK 或 sysroot；LLDB 自带 CPython，升级 LLVM 时核对 ABI。

## Validation

- **主镜像与服务**：按 [test-workspace](../../.agents/skills/test-workspace/SKILL.md) 本地完整构建、
  启动并验证无 Toolpack 的容器。改服务行为时检查实际启停、认证、readiness 和状态；
  AI 入口加查模型权限，T3 加查 policy/PTY。改供 Service 复用的 s6 文件时，
  也构建受影响的 [Service 镜像](../../.github/workflows/publish-service-container-images.yaml)，验证 graph 和启停。
- **浏览器调试**：改 Chromium、Xvfb、`CHROME_PATH` 或字体配置时，在离线容器中验证
  浏览器启动、DevTools 和字体解析，见 [Chromium and Xvfb](../../.agents/skills/test-workspace/references/validation.md#chromium-and-xvfb)。
- **Toolpack**：按 [Toolpack 验证](../../.agents/skills/test-workspace/references/integration.md#toolpack)
  本地构建并实际只读挂载，检查权限与 runtime 绑定。
- **WSL**：在 [Windows](../../windows/AGENTS.md) 验证导入、启动与 SSH。
- **发布**：核对 Bake `--print` 和受影响的
  [主镜像](../../.github/workflows/publish-workspace-container-images.yaml) 或
  [Toolpack](../../.github/workflows/publish-workspace-toolpack-image.yaml) workflow。

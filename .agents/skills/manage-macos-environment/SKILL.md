---
name: manage-macos-environment
description: 按仓库声明在 macOS 本机安装、升级、修复或检查工具、Home 配置和后台服务，默认增量维护；不用于把本机配置改动收回仓库（用 `import-macos-config`）或 Workspace 镜像。
---

# Maintain macOS Environment

先读 [macOS 约定](../../../macos/AGENTS.md)，配置变化遵循根 [AGENTS.md](../../../AGENTS.md#key-contracts)
的“配置优先”。版本、软件归属、布局和依赖直接读 manifests、
[maintenance](../../../macos/maintenance/) 与 App 自有 Taskfile，不另存清单。

## 执行

作为全局缺失工具约定的例外，用户要求安装或更新本项目的 macOS 环境时，可按本流程直接补装
本次范围内已声明的缺失工具。

1. 应用前在仓库根一次确认 `[[ "$PWD" -ef "$HOME/workspace/codespace" ]]` 与所需源可读。
2. 默认按 actual state 选择目标操作及缺失依赖。声明先改后应用，不为配置修改执行全量
   维护；已声明 Homebrew 单项可定向 `brew install/upgrade`，完整收敛才运行会清理未声明
   软件的 `homebrew.sh`。
3. 其余安装使用所属 maintenance 操作或 App 自有 Taskfile，不用全局 npm/pnpm 或手工
   复制替代。脚本不互相调用，执行前核对依赖与覆盖/清理范围；runtime binding 变化须
   重装相应 CLI。`home-links.sh` 和 `app-preferences.sh` 会覆盖本机改动，执行前先以 `--check`
   只读检查。除 `MISSING` 外列出的目标都会被替换：需要保留的偏好先用
   [import-macos-config](../import-macos-config/SKILL.md) 收回仓库；登录、信任等不能写回的本机状态
   会丢失，先告知用户并确认再执行。
4. 失败立即停止，修复后从失败操作继续。默认用 Apple compiler；LLVM 仅按明确请求
   安装，缺少所需官方 artifact 时保留锁定版本，不更换来源。登录和可选服务单独处理。

明确请求首次/全量安装或完整收敛时，依次执行以下默认操作；Shell 脚本位于
`macos/maintenance/`：

1. `homebrew.sh` → `binman.sh`
2. `uv.sh` → `python-tools.sh`
3. `node-runtime.sh` → `node-tools.sh`
4. `go.sh` → `rust.sh` → `java-runtime.sh` → `java-tools.sh`
5. `home-links.sh` → `app-preferences.sh` → `default-apps.sh` → `atuin-daemon.sh`
6. Screen Task 安装并启动：`task screen-task:install` → `task screen-task:enable`

增量只补前置依赖，不重跑整条链；Atuin daemon/login 均先确认共享配置已装配，
登录脚本直接调用 checkout 中的 [csecret.sh](../../../tools/csecret/csecret.sh)，不依赖 Home 装配凭据入口。
[Screen Task](../../../macos/apps/screen-task/AGENTS.md) 的默认维护目标是
executable 已安装且用户 LaunchAgent 已启动。executable 缺失或源码变化时先执行
`task screen-task:install`，随后 `task screen-task:enable` 装配并启动；仅服务未运行或
配置变化时直接执行 enable。enable 会校验 ownership，停止并等待旧监听进程后重载，
最后确认新进程存在；未达到运行状态不算维护成功。
目标命令不属于安装/启动前置依赖，缺失或执行失败只跳过本次事件；不识别命令文件
类型或判断业务结果，不为验证执行业务命令或模拟系统事件。后续真实事件可能产生
配置命令自身的外部副作用。
全量不包含 LLVM、首次认证或可选 Atuin Server。单独启用 Atuin Server 前，先在本机
`~/.config/atuin/server.toml`（权限 `0600`）设置 `db_uri`，不把部署值写入 checkout。
私有 SSH Host 定义放在本机 `~/.ssh/config.d/*.conf`。

## 可选 Apple Container 初始化

默认维护只按 Brewfile 安装或升级 `container`。明确要求初始化时，执行
`brew services start container` 启用登录时启动，再用
`"$(brew --prefix container)/bin/container" system status` 等待 API 服务显示 `running`。
Homebrew 的登录服务不会自动安装 Linux 内核，服务就绪后用同一个 CLI 执行
`system kernel set --recommended`，再运行一个短生命周期的 Linux 容器验证内核。

## 可选 Lima 配置

默认维护按 Brewfile 安装或升级 `lima`，创建实例和启动 VM 由用户按需启用。
明确要求配置 Control 的 Lima 实例时，在仓库根执行一次：

```bash
install -d -m 0700 "$HOME/.ssh/codespace"
limactl create --tty=false --name=codespace-control control/lima.yaml
```

[实例模板](../../../control/lima.yaml) 由 Lima 保存为
`~/.lima/codespace-control/lima.yaml`。已有实例按需停止后通过
`limactl edit codespace-control` 更新原生配置。需要运行 Control 时执行
`task control:rebuild`，在 Mac 验证 Dashboard 和远端 SSH，具体见
[Control Plane](../../../control/AGENTS.md#main-flows)。

## 认证与验证

所有项目凭据统一从 checkout 中的 [csecret.sh](../../../tools/csecret/csecret.sh) 读取，
认证方式对齐 Workspace（文件存储，任何情况下不得触发或读写 macOS 钥匙串）。

- **Workspace SSH 私钥**：首次连接 Workspace、登录私钥缺失或轮换后，确认 csecret 可解密，
  再在 Home 装配后运行 [`workspace-ssh.sh`](../../../macos/maintenance/workspace-ssh.sh)。
- **Atuin 登录**：在 Home 装配（`~/.atuin/config.toml`）完成后运行
  [`atuin-login.sh`](../../../macos/maintenance/atuin-login.sh)，读取 csecret 中的
  `atuin_username`、`atuin_password`、`atuin_encryption_key`。
- **GitHub CLI 登录**：在 `binman.sh` 安装 `gh` 后运行
  [`gh-login.sh`](../../../macos/maintenance/gh-login.sh)，从 csecret 读取
  `github_token_public_read`，以 `--insecure-storage` 写入 `~/.config/gh/hosts.yml`（不写入钥匙串）。
- **Google Colab CLI 登录**：确认 `python-tools.sh` 已带 `keyrings.alt` 安装
  `google-colab-cli` 且 `home-links.sh` 已装配 `~/.config/python_keyring/keyringrc.cfg` 后，
  运行 [`colab-login.sh`](../../../macos/maintenance/colab-login.sh)，从 csecret 读取
  `colab_refresh_token` 写入 `~/.local/share/python_keyring/keyring_pass.cfg`（`0600`，复用
  Workspace 的 `seed.py`，禁止访问 macOS 钥匙串）。刷新或首次登录完成后，可用 `colab whoami`
  或 `colab sessions` 联网验证，并检查 `keyring_pass.cfg` 权限为 `0600`。
- **Codex LLMBox**：安装/升级 Codex 后，若已有 LLMBox 配置或 csecret 输入齐全，以
  `codex -p llmbox` 做最小推理验证；只在 helper/profile/auth 缺失且输入齐全时运行
  [`codex-llmbox.sh`](../../../macos/maintenance/codex-llmbox.sh) 恢复。
  不重写正常配置或隐式首次登录；恢复会覆盖本机凭据，需要保留的刷新结果先按
  [Codex LLMBox 轮换流程](../../../tools/codex-llmbox/AGENTS.md#rotation) 回存密文。

只验证受影响入口：工具用实际 payload，compiler/runtime 做最小编译/执行，Home 检查
引用和权限，GUI 从原生入口确认加载，LaunchAgent 检查服务状态、socket 与日志。
配置已装配不等于运行期生效；无法原生验证的范围明确说明，不为 macOS 维护构建 Workspace。
默认安装顺序变化时同步更新 [macOS CI smoke test](../../../.github/workflows/validate-macos-environment.yaml)；
产物发布后的 smoke test 使用该次发布提交对应的 Node/Java 安装器，而不是可移动的默认 tag。

---
name: manage-macos-environment
description: 增量或全量安装并持续维护本项目的 macOS 开发环境。用户要求新增、升级、修复、同步或检查本机开发工具和后台服务时调用；不用于 Workspace 镜像。
---

# Maintain macOS Environment

从仓库根目录执行，先读 `platform/macos/AGENTS.md`。
工具配置或环境默认值变化时，同时按
[maintain-tool-config](../maintain-tool-config/SKILL.md) 核对配置来源与跨平台消费方式；
本 Skill 负责安装和应用，不为配置修改执行无关的全量维护。

执行 macOS 应用操作前，在仓库根目录一次性检查
`[[ "$PWD" -ef "$HOME/workspace/codespace" ]]`，并确认本次操作所需的仓库配置源可读。
该前提检查由本 Skill 负责，同一次维护不在各脚本或后续验证中重复执行。

## Incremental Install

默认执行增量安装。先检查 actual state，只运行目标操作及其缺失依赖。脚本之间不互相调用，
依赖顺序由本 Skill 负责。

| 状态 | 操作 |
| --- | --- |
| Homebrew 或 Brewfile state 缺失 | `platform/macos/maintenance/homebrew.sh` |
| standalone tools 缺失或 manifest 变化 | `platform/macos/maintenance/binman.sh` |
| uv 默认 Python 缺失或声明变化 | `platform/macos/maintenance/uv.sh` |
| Python CLI 缺失或声明变化 | `platform/macos/maintenance/python-tools.sh` |
| Node.js runtime 缺失或声明变化 | `platform/macos/maintenance/node-runtime.sh` |
| Node CLI 缺失或版本变化 | `platform/macos/maintenance/node-tools.sh` |
| 安装或升级 Codex，或需要恢复 LLMBox | 按下方规则检查 LLMBox |
| T3 Code 需要接入已有的 Codex LLMBox profile | `platform/macos/maintenance/home-links.sh` 仅装配 T3 配置；T3 原生使用 `~/workspace/codespace/platform/macos/rootfs/Users/x/.codex-profile-llmbox`，运行状态由该子目录 `.gitignore` 排除。依赖本机 Codex 与 LLMBox profile/auth/helper，不在 home 额外装配 profile，不重新认证或迁移旧 Codex home |
| Go 缺失或版本变化 | `platform/macos/maintenance/go.sh` |
| Rust toolchain 缺失或需要更新 | `platform/macos/maintenance/rust.sh` |
| GNU GCC 或其用户命令链接缺失 | `platform/macos/maintenance/homebrew.sh` |
| 用户明确要求安装或更新 LLVM SDK | `platform/macos/maintenance/llvm.sh` |
| Java 缺失或版本变化 | `platform/macos/maintenance/java-runtime.sh` |
| java-tool 缺失或发布产物变化 | `platform/macos/maintenance/java-tools.sh` |
| home 配置需要同步或恢复声明状态 | `platform/macos/maintenance/home-links.sh` |
| 默认应用关联需要重置 | `platform/macos/maintenance/default-apps.sh` |
| 需要登录 Atuin 账户 | `platform/macos/maintenance/atuin-login.sh` |
| Atuin daemon 缺失或需要重载 | `platform/macos/maintenance/atuin-daemon.sh` |

新增软件时先确定 ownership：

- standalone CLI：修改 `platform/macos/binman.yaml`，运行 `binman.sh`。
- macOS formula 或 cask：先修改 `platform/macos/Brewfile`，新增单项用
  `brew install --formula/--cask <已声明项>` 定向安装；完整收敛运行 `homebrew.sh`。
- Workspace 由 Nixpkgs 安装的软件，macOS 使用 Homebrew 对应 formula/cask；Node
  安装只用于 Node.js CLI package，不通过 npm 分发包安装原生二进制。
- Antigravity CLI 由 Homebrew 管理，使用 `brew upgrade --cask antigravity-cli` 更新；
  首次登录单独运行 `agy`，不作为安装操作的一部分。
- 可移植 Python CLI：修改 `platform/macos/maintenance/python-tools.sh` 与 Workspace
  `Dockerfile`，运行 `python-tools.sh`。
- Python runtime 及其他语言的 runtime 与 CLI：修改对应 maintenance 脚本，运行该脚本。
- GNU GCC：由 `Brewfile` 声明，运行 `homebrew.sh`；其无后缀命令由该操作链接到用户 bin。
- LLVM：默认不安装，使用 Xcode 提供的 Apple Clang。用户明确要求时使用 `llvm.sh` 中
  锁定的官方 macOS arm64 archive，按项目选择 PATH；最新 release 缺少对应 artifact 时
  保留已锁定版本，不切换安装来源。
- 配置来源：先按 maintain-tool-config 选择原生直读或必要 Home 分发。直读 source 更新
  不需要重新装配，已加载进程按所属入口重读；保留的 Home 目标运行 `home-links.sh`，
  LaunchAgent 运行所属操作，GUI 配置通过应用的原生入口读取，不以 Shell 环境替代。

增量依赖：

- `uv.sh` 依赖 `binman.sh` 提供 uv。
- `python-tools.sh` 依赖 `binman.sh` 与 `uv.sh`。
- `node-tools.sh` 依赖 `binman.sh` 提供 ORAS、pnpm，以及 `node-runtime.sh`。
- `java-tools.sh` 依赖 `binman.sh` 提供 ORAS；不默认安装 Java CLI package。
- `atuin-daemon.sh` 依赖 `binman.sh` 提供 Atuin。
- Atuin daemon/login 共用 `home-links.sh` 装配的 `~/.config/atuin/config.toml` 链接。
- `atuin-login.sh` 依赖 `binman.sh` 提供 Atuin、GPG/jq/yq，以及 Codespace config 中的
  csecret key；显式执行账户登录，不属于默认全量维护，不输出凭据或落地明文。

不要安装未声明的 Homebrew package，也不要用全局 `npm install`、全局 `pnpm add`
或手工复制文件替代这些脚本。
软件声明变化时先修改对应 manifest 或脚本，再运行该操作。

`node-tools.sh` 整体重建受管 helper 与 CLI 目录。Node CLI 的 runtime binding 变化时重新
运行该操作；仅改变 Shell PATH 不会更新已有 launcher 的 binding。

安装或升级 Codex 后，若已有本机 LLMBox 配置或 csecret 已提供 LLMBox 配置和凭据，
验证 `codex -p llmbox` 能发出一次最小推理请求。缺少 helper/profile/auth 且 csecret
输入齐全时，运行 `platform/macos/maintenance/codex-llmbox.sh` 恢复。脚本依赖 Go、
GPG/jq/yq 和本机 csecret key，会覆盖本机 profile/auth；例行更新不重写正常配置，
也不发起首次登录。重建前若需保留本机 login 刷新的凭据，先按 use-secrets 回存密文。

## Full Install

用户明确要求首次安装、全量安装或完整收敛时，无条件按以下顺序运行默认操作；
LLVM 仍需单独明确请求：

1. `platform/macos/maintenance/homebrew.sh`
2. `platform/macos/maintenance/binman.sh`
3. `platform/macos/maintenance/uv.sh`
4. `platform/macos/maintenance/python-tools.sh`
5. `platform/macos/maintenance/node-runtime.sh`
6. `platform/macos/maintenance/node-tools.sh`
7. `platform/macos/maintenance/go.sh`
8. `platform/macos/maintenance/rust.sh`
9. `platform/macos/maintenance/java-runtime.sh`
10. `platform/macos/maintenance/java-tools.sh`
11. `platform/macos/maintenance/home-links.sh`
12. `platform/macos/maintenance/default-apps.sh`
13. `platform/macos/maintenance/atuin-daemon.sh`

某一步失败时停止，不运行依赖它的后续步骤。修复后从失败的原子操作继续，不重复执行无关操作。

## Verification

只验证本次操作和其依赖。目标版本、安装布局与 executable 以所属 manifest/maintenance
脚本为准，不维护第二份清单：检查 marker/链接和权限，再用实际命令做 version/help smoke
check；compiler/runtime 变化还需最小编译或执行，不能只检查版本输出。

home 操作验证原生引用、必要链接、权限
与 SSH include；撤销分发的旧目标按 maintain-tool-config 定向核对，不批量删除用户文件。
IINA 检查其自定义配置目录已启用并指向 `~/.config/mpv`，从 Finder/Dock 新启动后确认
配置生效；文件链接存在不证明 GUI 已读取。
LaunchAgent 操作验证 launchctl、daemon status、socket 与日志；Atuin 各入口均通过
`~/.config/atuin/config.toml` 链接读取共享配置。不要启用可选的 `sh.atuin.server`。
隔离 HOME 和原生平台验证遵循 `platform/macos/AGENTS.md`；macOS-only 操作不构建 Workspace。

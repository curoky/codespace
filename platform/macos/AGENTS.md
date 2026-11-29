# macOS Platform

## Scope

维护当前用户的软件、runtime/CLI、home source、LaunchAgent、默认应用与 client SSH。
[维护 Skill](../../.agents/skills/manage-macos-environment/SKILL.md) 根据 actual state
选择独立脚本，不使用统一 installer，不创建 Podman machine 或构建 Workspace image。

## Key Contracts

- [maintenance](maintenance/) 脚本各自完成一个可重复操作，不调用/source 同目录其他脚本
  或扫描未声明路径，依赖缺失直接失败；顺序由维护 Skill 拥有。
- [Brewfile](Brewfile)/[binman.yaml](binman.yaml) 拥有软件声明；runtime/CLI 独立维护，
  用 manager 原生能力或重建受管目录。PATH 切换不改变 CLI binding，变更后重装对应 CLI。
- [Python tools](maintenance/python-tools.sh) 每次执行都通过 uv 检查声明包及其依赖的更新，
  保持显式 Python binding，不升级未声明的用户工具。
- [Antigravity CLI](maintenance/antigravity.sh) 直接安装锁定版本的官方 macOS arm64
  binary；校验 SHA-512、archive layout 和 executable 后发布并链接 `agy`。不执行上游
  installer 或 `agy install`，不修改 Shell 配置；账户登录独立于安装。
- Node/Java helper 从 GHCR/ORAS 获取，不要求本地 compiler/容器；Java helper 不安装
  distribution，也不要求预装 JDK。Java runtime 不注册系统 JDK；Go 保留精确版本与稳定
  相对链接，uv metadata/cache/virtualenv 保持原生布局。
- [home-links](maintenance/home-links.sh) 将 [macOS source](rootfs/Users/x/) 与共享
  Workspace source 装配到 Home；source 文件默认 `0600`、可执行内容 `0755`，仅需独立
  inode/权限/运行期修改时 copy。静态 SSH material 来自声明，动态 route 属于控制面。
- AI 规则与容器保持一致结构并同步使用约定，不额外安装软件管理 Skill；LaunchAgent/
  默认应用是显式独立操作，不隐式启用可选 service。GNU GCC 用 Homebrew，用户 bin 提供
  无后缀链接，不替换 Apple compiler。
- 默认使用 Xcode 提供的 Apple Clang 与 SDK；LLVM 仅按用户明确要求安装，保留精确版本
  与稳定相对链接，由项目选择 PATH，默认 Shell/编辑器配置不绑定该 SDK。
- AI 装配只替换声明的单个 rule 或 skill；工具父目录及其它来源内容不受管。
- [csecret](../container/workspace/tools/csecret/AGENTS.md) 直接使用仓库来源；
  依赖由 binman 声明。[Atuin login](maintenance/atuin-login.sh) 从 csecret 读取凭据，
  密码与 key 仅通过 Atuin 原生环境变量传入；登录独立于 daemon 安装，不在默认全量维护中执行。

### Shell & User Configuration

- [.zshrc](rootfs/Users/x/.zshrc) 加载 `.config/codespace/app.sh` 的共享默认值；环境/PATH
  合同由 [Workspace](../container/workspace/AGENTS.md) 拥有。本机 XDG/TMPDIR、目录创建
  与 Homebrew/Nix 初始化由 `.zshrc` 完成；共享 profile 须保留 Workspace 普通用户读取权限。
- GUI/LaunchAgent 不保证继承 Shell 环境，按原生方式发现文件；Atuin daemon 直接读共享配置。
  不强制 Go proxy 或接管用户 env 文件，保留 `go env -w`。
- `.npmrc` 与 Antigravity CLI settings/shared config 仅缺失时安装独立私有副本；保留已有文件，
  symlink/非文件直接失败，避免登录 token 或本机信任目录写回仓库。
  其余工具映射与例外见 [Config Surfaces](../../.agents/skills/maintain-tool-config/references/config-surfaces.md)。

### Platform Constraints

LLVM 最新官方 release 缺 arm64 artifact 时保留锁定版本，不换来源/自行构建；Snipaste
`last_save_folder` 缺原生 tilde 支持证明，launchd 不展开变量，均保留绝对路径，不加 wrapper。
Kerberos 使用 Apple Heimdal 的 `Library/Preferences/edu.mit.Kerberos`，不套用 Linux 路径/key。
Bundle cask list 只给短名，第三方 cask 声明 tap，跳过安装时也须应用 tap 的 `trusted.casks`。
binman macOS GnuPG 的 locale/libiconv 构建缺陷导致 UTF-8/US-ASCII 启动警告，
可能错误编码非 ASCII 文件名；secret 原始字节不变。由上游 artifact 修复，应用不
过滤 stderr；更新后重跑 `task csecret:test`。

### Validation

[bats tests](tests/) 隔离 HOME 检查操作/权限/SSH，不代替原生 macOS 验证；plist 用
`plutil -lint`，Swift 变化验证对应脚本。原生安装入口见
[check-macos](../../.github/workflows/check-macos.yaml)：PR 跳过完整 runtime/CLI 安装和
原生配置检查，其他触发才执行这些步骤；先发布 helper 避免旧产物，CI 不装 GUI cask/改默认应用。
工具文件/profile 变化运行 [test_tool_config.py](../../tests/test_tool_config.py)，装配变化运行
[maintenance.bats](tests/maintenance.bats)；原生工具缺失会 skip，须记录并在所属环境补验证。
隔离 HOME 验证须显式设置工具 PATH 并检查 binding；macOS-only 变化不构建 Workspace，
共享输入按根索引联动。
AI 检查同时验证共享正文、引用完整性及未受管目录保留；历史重写 helper 的 smoke test
需 GNU `date`，原生完整安装后使用 binman 提供的命令再次验证。

## Main Flows

维护 Skill 对照声明与 actual state 选择独立操作，maintenance 脚本准备软件或 home
输入，再发布到当前用户环境。LaunchAgent、默认应用和账户登录分别显式执行；工具安装
成功不自动代表 daemon 已启用或认证完成。

## Architecture

| 路径 / 入口 | 职责与阅读时机 |
| --- | --- |
| [Brewfile](Brewfile) / [binman.yaml](binman.yaml) | 原生 package manager 与 standalone 软件声明 |
| [maintenance](maintenance/) | runtime/CLI、home、daemon 与默认应用的独立操作，顺序由维护 Skill 拥有 |
| [home-links.sh](maintenance/home-links.sh) / [app.sh](../container/workspace/rootfs/etc/profile.d/app.sh) | 本机装配声明与跨平台工具环境来源；默认值不在两端 Shell 重复维护 |
| [rootfs/Users/x](rootfs/Users/x/) | macOS 专属 home source、编辑器配置和用户规则；与 Workspace 共享 source 共同装配 |
| [scripts](scripts/) / [tests](tests/) | 平台辅助程序与隔离 HOME 的行为验证 |
| [gemini-quota.swift](scripts/gemini-quota.swift) | 单文件透明条状置顶显示 Gemini 每周与 5h 已用额度及重置倒计时，采用英文短格式和系统字体，默认位于屏幕右上角；查询依赖已登录的 Antigravity CLI，启动方式见文件头 |

共享 CLI helper 的安装/binding 变化同时读 [node-tool](../container/workspace/tools/node-tool/AGENTS.md)
和 [java-tool](../container/workspace/tools/java-tool/AGENTS.md)；
[Workspace](../container/workspace/AGENTS.md) 拥有共享 profile/home，控制面拥有动态 SSH route。

## External Interactions & Side Effects

- **Reads**：读取 manifests、脚本参数、macOS/shared rootfs 与已安装状态；source 从
  仓库定位，目标从当前 `$HOME` 派生。
- **Writes**：Homebrew 维护 `/opt/homebrew`/声明应用，standalone tools 写 `~/.local`，
  SDK/helper/CLI 写 `~/.local/opt`。Node tools 重建前删旧 root，自管 runtime 替换受管
  版本目录；home-links 递归删除声明目标后 link/copy，调整 source 权限、准备 SSH 目录，
  清理脚本声明的旧管理 skill 目录；`.npmrc` 与 Antigravity CLI settings/shared config 只初始化缺失
  文件，其余受管目标不保留用户改动。
- **Network**：Homebrew/binman 从声明上游下载；bootstrap 用 GitHub raw source，SDK 用
  GitHub Releases/nodejs.org/go.dev/sh.rustup.rs，helper 用 ghcr.io/curoky/codespace，
  Python/Node CLI 用原生 PyPI/npm registry，Antigravity binary 用 storage.googleapis.com；
  完整目标以声明为准，不上传业务文件。
- **System Changes**：[Homebrew](maintenance/homebrew.sh) force-cleanup 删除
  manifest 外 formula/cask/cache，bootstrap/应用安装可能需系统授权；
  [Atuin](maintenance/atuin-daemon.sh)
  替换用户 LaunchAgent 并 reload，[默认应用](scripts/set-default-apps.swift) 修改用户关联。
- **Results & Failure**：无整套事务/自动 rollback；archive 准备失败保留旧安装，发布或
  manager/home 配置失败可留下部分新状态。临时清理由对应脚本拥有，下载/link 成功不代表
  runtime/service 可用。维护只改变声明状态，不扩展到无关用户或 home 路径。

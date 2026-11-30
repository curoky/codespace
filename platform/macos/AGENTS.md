# macOS Platform

## Scope

维护当前用户的软件、runtime/CLI、home source、LaunchAgent、默认应用与 client SSH。
[维护 Skill](../../.agents/skills/manage-macos-environment/SKILL.md) 根据 actual state
选择独立操作；本模块不管理 Host，也不构建 Workspace image。

## Key Contracts

- [maintenance](maintenance/) 脚本各自完成一个可重复操作，不调用/source 同目录其他脚本
  或扫描未声明路径，依赖缺失直接失败；顺序由维护 Skill 拥有。
- 软件清单与具体配置以 manifests、rootfs 和脚本为准。Workspace 的 Nixpkgs 软件在
  macOS 使用 Homebrew 对应包；Node tools 只安装 Node.js CLI package。
- PATH 切换不改变已有 CLI binding，变更后重装对应 CLI；默认使用 Apple compiler，
  LLVM 仅按明确请求安装，不替换系统 compiler。
- 仓库固定在 `~/workspace/codespace`，位置与所需配置源由维护 Skill 在应用前统一检查一次。
  原生路径字段、include/source 直接读取最终来源；
  [home-links](maintenance/home-links.sh) 只维护必要的发现入口与独立可写副本，强制覆盖
  声明条目；例外见 [Config Surfaces](../../.agents/skills/maintain-tool-config/references/config-surfaces.md)。
  工具父目录与其他来源内容不受管；撤销的旧分发不自动迁移或清理。
- SSH 静态策略由仓库文件拥有，默认入口与控制面的 `-F` 必须指向同一最终来源；
  动态 route 留在 Home 并由控制面拥有，key 的 0600 权限由 home 维护操作保证。
- Shell 加载共享 profile；GUI/LaunchAgent 不保证继承 Shell 环境，须原生读取配置。
  文件 selector 不承载凭据、cache 或会话；
  LaunchAgent 保留登录发现入口，plist 中的路径不用 Shell 展开。
  平台配置映射见 Config Surfaces，环境/PATH 合同由 [Workspace](../container/workspace/AGENTS.md) 拥有。
- 服务启用、默认应用和账户登录是独立操作，不随安装隐式执行。

### Validation

[tests](tests/) 隔离 HOME 检查安装失败、覆盖收敛、权限和用户数据保护；声明与分发清单
按根指南 review diff。Shell 逻辑变化运行 [test_shell.py](../../tests/test_shell.py)，
动态 SSH route 的生成与原生消费由 [控制面测试](../../tests/workspaces/test_ssh.py) 覆盖。
检查必须使用目标工具 PATH/binding；fixture 与 skip 不证明原生入口已生效。
原生安装与检查范围由 [check-macos](../../.github/workflows/check-macos.yaml) 拥有；
plist/Swift 变化追加原生验证，共享输入按根索引联动。

## Main Flows

维护 Skill 对照声明与 actual state 选择操作，准备软件或 home 输入，再发布到当前用户环境。
安装与配置同步不代表已认证、服务已启用或已有进程已加载。

## Architecture

| 路径 / 入口 | 职责与阅读时机 |
| --- | --- |
| [Brewfile](Brewfile) / [binman.yaml](binman.yaml) | 原生 package manager 与 standalone 软件声明 |
| [maintenance](maintenance/) | runtime/CLI、home、daemon 与默认应用的独立操作 |
| [home-links.sh](maintenance/home-links.sh) / [app.sh](../container/workspace/rootfs/etc/profile.d/app.sh) | 本机装配声明与跨平台工具环境来源；默认值不在两端 Shell 重复维护 |
| [rootfs/Users/x](rootfs/Users/x/) | macOS 专属 home source、编辑器配置和用户规则；与 Workspace 共享 source 共同装配 |
| [Codex LLMBox](maintenance/codex-llmbox.sh) / [Atuin login](maintenance/atuin-login.sh) | 显式凭据装配；secret 合同见 [csecret](../container/workspace/tools/csecret/AGENTS.md) |
| [Atuin daemon](maintenance/atuin-daemon.sh) | 后台服务装配与登录发现入口 |
| [scripts](scripts/) / [tests](tests/) | 平台辅助程序与隔离 HOME 的行为验证 |
| [Gemini Quota](apps/gemini-quota/AGENTS.md) | Gemini 额度浮窗；修改应用或打包配置时阅读 |

共享 CLI helper 的安装/binding 变化同时读 [node-tool](../container/workspace/tools/node-tool/AGENTS.md)
和 [java-tool](../container/workspace/tools/java-tool/AGENTS.md)；
[Workspace](../container/workspace/AGENTS.md) 拥有共享 profile/home，控制面拥有动态 SSH route。

## External Interactions & Side Effects

- 操作读取仓库声明与本机状态，从声明上游下载，写软件安装目录及当前用户 Home；
  配置装配会覆盖目标，runtime/CLI 维护可能重建受管目录。
  直读/链接的可写配置会回写仓库；独立副本的本机状态不回存来源，重新装配会覆盖副本。
- [Homebrew 全量维护](maintenance/homebrew.sh) 会清理 manifest 外的软件与 cache；
  daemon/default-app 操作会改变系统状态。
- 操作无整套事务或自动 rollback，失败可能留下部分已完成状态；临时清理由所属脚本拥有。

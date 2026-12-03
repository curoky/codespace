# macOS Platform

## Scope

让各台 Mac 能独立恢复日常开发所需的工具、Home 配置、LaunchAgent 与 SSH client。
这部分只维护本机环境；运行于 Mac 的远端管理服务属于
[Control Plane](../../src/codespace/AGENTS.md)，不在本模块编排 Host 容器。
安装、升级和应用配置按 [manage-macos-environment](../../.agents/skills/manage-macos-environment/SKILL.md)。

## Configuration Sources

[Workspace home](../container/workspace/rootfs/home/x/) 保存跨平台默认值；
[macOS rootfs](rootfs/Users/x/) 保存本机平台专属默认值。每台 Mac 从自己的 checkout
装配 Home，无需连接 Workspace，不同步整套 Home 或凭据。[home-links.sh](maintenance/home-links.sh)
拥有需要显式装配的路径，其他工具使用原生发现、selector、include 或 source。

## Key Contracts

- [maintenance](maintenance/) 每个脚本是独立操作，不互相调用/source，不扫描未声明路径；
  缺依赖直接失败，顺序由 Skill 编排。安装与配置、登录、服务启用和默认应用是独立操作。
- 仓库固定在 `~/workspace/codespace`。原生 selector/include/source 直读最终来源；必要
  Home 发现入口直接 link，混写凭据/本机状态才 copy，例外原因见分发声明。装配会覆盖
  对应目标，不清理工具父目录。
- 分发默认逐项目单行声明；同类 rules/skills/editor 可用循环。撤销条目不自动迁移旧目标；
  可写链接会回写仓库，copy 隔离回写但重新装配仍覆盖副本。
- SSH 默认入口与控制面 `-F` 指向同一静态来源；动态 route 归控制面，private key 保持
  0600。GUI/LaunchAgent 不假设继承 Shell 环境，plist 不作 Shell 路径展开。
- Workspace Nixpkgs 软件在本机由 Homebrew 对应包维护；Node tools 只安装 Node CLI。
  runtime binding 变化须重装 CLI，PATH 切换不能替代。默认用 Apple compiler，LLVM 仅按明确请求安装。
- Homebrew 完整收敛会清理未声明软件；应用操作无整套事务或自动 rollback，失败保留现场。

## Entry Points & Validation

[Brewfile](Brewfile)、[binman.yaml](binman.yaml) 与 [maintenance](maintenance/) 拥有软件
声明和应用入口；共享开发环境读 [Workspace](../container/workspace/AGENTS.md)。
Binding 变化联动 [node-tool](../container/workspace/tools/node-tool/AGENTS.md)/[java-tool](../container/workspace/tools/java-tool/AGENTS.md)，
凭据读 [Csecret](../container/workspace/tools/csecret/AGENTS.md)，浮窗读 [Gemini Quota](apps/gemini-quota/AGENTS.md)。
亮屏/解锁任务与用户后台启动入口见 [Screen Task](apps/screen-task/AGENTS.md)。

普通声明按根指南 review diff；[tests](tests/) 只验证自有写入、解析与数据保护，不伪造安装器。
原生验证以 [check-macos](../../.github/workflows/check-macos.yaml) 为入口，受影响 payload
实际执行/编译；GUI、plist、Swift 与 CLI binding 在 macOS 验证，fixture 不证明已生效。

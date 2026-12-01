# macOS Platform

## Scope

维护本机工具、Home 配置、LaunchAgent 与 client SSH；不管理 Host 或构建 Workspace。
操作流程由 [manage-macos-environment](../../.agents/skills/manage-macos-environment/SKILL.md) 拥有。

## Key Contracts

- [maintenance](maintenance/) 每个脚本是独立操作，不互相调用/source，不扫描未声明路径；
  缺依赖直接失败，顺序由 Skill 编排。安装与配置、登录、服务启用和默认应用是独立操作。
- 仓库固定在 `~/workspace/codespace`。原生 selector/include/source 直读最终来源；必要
  Home 发现入口直接 link，混写凭据/本机状态才 copy，原因注释在
  [home-links.sh](maintenance/home-links.sh) 声明旁。两者强制覆盖目标，不清理其他来源或工具父目录。
- 分发默认逐项目单行声明；同类 rules/skills/editor 可用循环。撤销条目不自动迁移旧目标；
  可写链接会回写仓库，copy 隔离回写但重新装配仍覆盖副本。
- SSH 默认入口与控制面 `-F` 指向同一静态来源；动态 route 归控制面，private key 保持
  0600。GUI/LaunchAgent 不假设继承 Shell 环境，plist 不作 Shell 路径展开。
- Workspace Nixpkgs 软件在本机由 Homebrew 对应包维护；Node tools 只安装 Node CLI。
  runtime binding 变化须重装 CLI，PATH 切换不能替代。默认用 Apple compiler，LLVM 仅按明确请求安装。
- Homebrew 完整收敛会清理未声明软件；应用操作无整套事务或自动 rollback，失败保留现场。

## Entry Points & Validation

[Brewfile](Brewfile)、[binman.yaml](binman.yaml)、maintenance 和 [rootfs](rootfs/Users/x/)
拥有软件与配置现状；共享环境读 [Workspace](../container/workspace/AGENTS.md)。binding
变化联动 [node-tool](../container/workspace/tools/node-tool/AGENTS.md)/[java-tool](../container/workspace/tools/java-tool/AGENTS.md)，
凭据读 [Csecret](../container/workspace/tools/csecret/AGENTS.md)，浮窗读 [Gemini Quota](apps/gemini-quota/AGENTS.md)。
亮屏/解锁任务与用户后台启动入口见 [Screen Task](apps/screen-task/AGENTS.md)。

普通声明按根指南 review diff；[tests](tests/) 只验证自有写入、解析与数据保护，不伪造安装器。
原生验证以 [check-macos](../../.github/workflows/check-macos.yaml) 为入口，受影响 payload
实际执行/编译；GUI、plist、Swift 与 CLI binding 在 macOS 验证，fixture 不证明已生效。

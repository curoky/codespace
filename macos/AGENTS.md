# macOS Platform

## Scope

从本机 checkout 维护开发工具、Home、SSH client 与用户服务，不编排远端容器。
安装与应用按 [manage-macos-environment](../.agents/skills/manage-macos-environment/SKILL.md)。

## Key Contracts

- checkout 固定为 `~/workspace/codespace`。[Workspace Home](../remote/workspace/rootfs/home/x/)
  是共享基线，[Home](home/) 只放 macOS 专属声明。优先原生读取；仅需要发现入口时由
  [home-links.sh](maintenance/home-links.sh) 链接，会混写凭据或状态的文件才复制。
  装配覆盖声明目标，不清理父目录，也不迁移撤销的目标。
- Home 装配提供 SSH client 配置、登录 key 和 csecret，private key 保持 0600；
  动态 SSH route 归 [Control Plane](../control/AGENTS.md)。GUI/LaunchAgent 不继承交互
  Shell 的工具环境，plist 不展开 Shell 路径。
- [Maintenance](maintenance/) 单项脚本不互调，安装、装配、登录和启用各自显式执行。
  完整 Homebrew 收敛会清理未声明软件；失败保留现场，不做整套回滚。CLI binding 变化
  须重装，不能用 PATH 切换替代；安装器合同见 [Tools](../tools/AGENTS.md)。

## Apps

- [Gemini Quota](apps/gemini-quota/) 使用 Antigravity CLI 认证；缺数据不当作零。
  隐藏仍刷新，失败保留上次成功值并标记；退出取消并等待查询，不发布取消结果。
  用 `task gemini-quota:build` 验证原生构建，发布前验证签名。
- [Screen Task](apps/screen-task/) 只响应用户会话的亮屏/解锁，不在启动时运行任务。
  直接执行绝对路径和参数，不经 Shell；忽略执行中的事件，停止时终止并等待直接子进程。
  LaunchAgent 只管理自有链接和进程；目标命令的副作用不由监听器回滚。
  解锁依赖未文档化通知，系统升级后原生验证，不模拟解锁或执行用户任务。

## Validation

[Tests](tests/) 检查装配与数据保护，不伪造安装器。
原生验证以 [Validate macOS Environment](../.github/workflows/validate-macos-environment.yaml)
为入口：PR 检查脚本、plist、行为和 Swift 构建；发布 macOS helper 后、定时或手动运行无凭据
安装与 LaunchAgent smoke test。个人 GUI cask、登录和真实亮屏/解锁事件仍需在本机验证。

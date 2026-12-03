# Screen Task

## Scope

[Swift 监听器](screen-task.swift) 只响应 macOS 用户会话的亮屏/解锁；后台入口由 [Taskfile](Taskfile.yaml)
与 [LaunchAgent](LaunchAgent.plist) 管理。

## Key Contracts

- 启动不运行任务；事件直接执行绝对路径和参数，不经 Shell，不要求目标预先存在。
  运行中的事件丢弃，`both` 只做短时去重。任务失败仅记录、不重试；停止须终止并等待直接子进程。
- Enable/disable 只管理自有链接和服务。任务的凭据与外部副作用由任务自身管理，不由监听器回滚。

运行 `task screen-task:build`。解锁依赖未文档化通知，系统升级后原生验证；不模拟解锁或执行用户任务做检查。

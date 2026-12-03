# Screen Task

## Scope

macOS 用户会话中的亮屏/解锁事件监听器；只执行指定命令，不提供 GUI、轮询或任务队列。
沿用本模块原生 Swift 单文件构建，不为事件监听引入 package dependencies。

## Key Contracts

- [screen-task.swift](screen-task.swift) 接收事件类型与 executable/arguments；启动只校验
  参数与绝对路径格式，不要求目标已存在。命令直接交给操作系统，不识别文件类型、
  解析输出或隐式调用 Shell；也不继承交互式 Shell 工具环境。缺失、启动失败或非零
  退出只记录错误，继续监听后续事件，不判断业务成功。
- 启动仅监听，不执行任务。运行中事件丢弃；`both` 在成功启动后去重两秒，不保证整个
  亮屏到解锁过程只执行一次。解锁使用未文档化系统通知，macOS 升级后必须原生验证。
- 停止时先拒绝新事件，再终止并等待直接子进程；五秒后仍未退出则强制终止，任务不得
  自行 daemonize。
  启动失败和非零退出记录错误，不自动重试任务。

## Usage & Validation

从仓库根运行 `task screen-task:build`；前台示例：
`task screen-task:run -- unlock /usr/bin/shortcuts run "Task Name"`。

后台先运行 `task screen-task:install`，在 [LaunchAgent.plist](LaunchAgent.plist) 设置任务，
再运行 `task screen-task:enable`；更新 executable 或配置后再次 enable 会重载自有服务。
检查 `launchctl print gui/$(id -u)/local.codespace.screen-task`；监听器日志通过
`log show --last 5m --predicate 'subsystem == "local.codespace.screen-task"'` 查看，命令输出
写入 plist 声明的日志文件。目标任务的凭据与首次授权由该任务自行管理。

原生构建与 CLI 校验不证明通知已送达；手动验证亮屏、解锁、运行中重复事件和停止边界。
不为验证模拟系统解锁广播，也不自动锁屏、熄屏或执行用户任务。

## Side Effects

[Taskfile](Taskfile.yaml) 的 build 只写本目录 dist；install 更新用户 executable；enable
校验链接与已加载服务的来源，停止并等待旧进程，再装配并启动本模块 LaunchAgent，
不覆盖无关资源。disable 停止并仅删除自己的链接，不删除 executable 或日志。
配置来自 checkout，未重载的服务不会自动应用修改；命令副作用由用户指定。
目标命令拥有自身业务逻辑、凭据与外部状态；监听器不管理或回滚这些状态，退出码为零
只表示进程正常退出，不保证命令的业务目标已达成。

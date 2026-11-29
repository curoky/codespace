# Workspace Agent

## Scope

通过 Unix socket 提供 bootstrap/Git 状态协议；只消费控制面注入的输入，不读项目配置、
接收 provider token 或管理 Podman/Host。

## Key Contracts

- private deploy key 留在 Workspace，协议只暴露 public key；bootstrap failed 时 server
  仍可查询，错误有界且不泄露 secret。
- bootstrap/server 同进程，状态经锁保护，授权等待/外部命令响应 shutdown cancellation；
  外部命令用 argv，不拼 Shell。运行期不依赖 Python，不负责数据清理/迁移/恢复。
- 只监听 bind-mounted Unix socket；Host-side OpenSSH 权限由受限父目录保障，不依赖
  container/Host UID 相同。默认路径与测试覆盖参数以 [main.go](main.go) 为准。
- [git.go](git.go) 汇总全部 checkout 的未提交/未被 remote 包含的工作，含 detached HEAD，
  排除 Agent checkpoint refs，不能漏报或将 checkpoint 误报为用户提交。

### Validation

[agent_test.go](agent_test.go) 检查行为；协议变化同步控制面
[client](../../../../src/codespace/workspaces/agent.py) 与双方真实 executable/Unix socket
测试，artifact 行为变化按 Workspace 约定验证主 image。

## Main Flows

[main.go](main.go) 校验注入输入并启动 Unix socket server；[agent.go](agent.go) 检查
provider source 可访问性，必要时等待控制面授权，再调用 checkout helper 并准备 open
path。bootstrap 成功进入 ready，之后允许 Git-state；失败保留可查询的 failed 状态。

## External Interactions & Side Effects

- **Reads**：读取注入的 source/open path、用户 home 下的 deploy public key 及 checkout
  的 Git 状态；Git 复用 Workspace 的 SSH 配置和 private key，协议不传递 private key。
- **Writes**：server 替换指定路径的 Unix socket 并设置访问权限；bootstrap 调用
  [checkout](../rootfs/opt/codespace/bin/checkout) 创建 repository 与 open path。
  helper 复用有效 checkout，新 clone 先写同级临时目录再发布，不覆盖已有非 checkout 目标。
- **Network**：Git 按注入的 clone URL 执行可访问性检查/clone；provider API 授权由控制面
  拥有，Agent 的 HTTP 协议只通过 Unix socket 提供。
- **Failure State**：多 repository bootstrap 不构成事务，后续失败不回滚已经完成的
  checkout。helper 在普通 clone 失败时清理临时目录，中断仍可能遗留临时目录；server
  shutdown 取消并等待 bootstrap，关闭 socket，保留用户数据。

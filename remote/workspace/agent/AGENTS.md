# Workspace Agent

## Scope

通过 Unix socket 提供 bootstrap/Git-state、T3 配对与 Paseo 密码读取协议；只消费控制面注入输入，
不读项目配置、接收 provider token 或管理 Podman/Host。入口与协议见 [main.go](main.go)、[agent.go](agent.go)。

## Key Contracts

- private deploy key 留在 Workspace，只暴露 public key。provider 授权由控制面完成，
  bootstrap 成功才 ready；失败仍可查询，错误有界且不泄露凭据。
- 状态受锁保护，授权等待和外部命令响应 shutdown；外部命令用 argv，不拼 Shell。
  shutdown 取消并等待 bootstrap，保留用户数据，不在运行期依赖 Python。
- 只监听 bind-mounted Unix socket，Host 访问由受限父目录保障，不依赖跨容器 UID 一致。
- Git-state 汇总全部 checkout 的未提交和未被 remote 包含的工作，包括 detached HEAD，
  排除 Agent checkpoint refs。checkout 不覆盖非 repository 目标，多 repository 不构成事务。
- T3 配对仅按请求调用原生 CLI，签发短期凭据；不启动或接管 server，不读写 T3 数据库。
  凭据只返回给请求方，命令输出不进入日志/错误；取消请求或 shutdown 时终止并等待命令。
- Paseo 密码仅在 ready 后按请求调用 csecret 读取，去除首尾空白并拒绝空值；不读取 daemon
  配置中的 password hash，不启动/reload daemon 或启用 relay，明文仅返回给请求方且禁止缓存。

## Validation

行为回归见 [agent_test.go](agent_test.go)；协议变化同步
[控制面 client](../../../control/src/control/workspaces/agent.py) 与双方真实 executable/socket
验证。artifact 变化按 Workspace 指南验证最终 image。

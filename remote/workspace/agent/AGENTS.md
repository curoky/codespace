# Workspace Agent

## Scope

[Agent](main.go) 通过 HTTP 提供 bootstrap 状态、provider 授权、Git-state 和 T3 配对。
只消费注入输入，不读取部署配置、接收 provider token 或管理 Host。

## Key Contracts

- Agent 监听 TCP 8089，控制面经 Host SSH 转发到容器 IP 访问。容器网络内能访问该端口的
  进程可直接调用接口。
  控制面完成授权、bootstrap 成功后才 ready，失败仍可查询。
- WebDAV/FUSE 凭据挂载由 s6 监督，`x` 验证可读后才启动 Agent；清理有界且不删数据。
  不自动重试失败的 checkout，不覆盖非 Git 目标，不承诺跨仓库事务。
- Git-state 汇总所有 checkout 的未提交和未推送工作，包含 detached HEAD，排除 checkpoint refs。
- T3 短期配对凭据只按请求签发，不缓存或记录；不接管 daemon 或直接修改数据库。
  取消或关闭时终止并等待在途命令，保留用户数据。

运行 `go -C remote/workspace/agent test -race ./...`。协议变更联动
[控制面 client](../../../control/src/control/workspaces/agent.py) 与双方真实 HTTP/executable 测试。

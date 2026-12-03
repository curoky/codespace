# Workspace Agent

## Scope

[Agent](agent.go) 通过 Unix socket 提供 bootstrap、Git-state、T3 配对和 Paseo 密码。
只消费注入输入，不读取部署配置、接收 provider token 或管理 Host。

## Key Contracts

- Socket 的访问边界是受限父目录，不依赖跨容器 UID 一致。Deploy private key 留在容器，
  只暴露公钥；控制面完成授权、bootstrap 成功后才 ready，失败仍可查询。
- WebDAV/FUSE 凭据挂载由 s6 监督，`x` 验证可读后才启动 Agent；清理有界且不删数据。
  不自动重试失败的 checkout，不覆盖非 Git 目标，不承诺跨仓库事务。
- Git-state 汇总所有 checkout 的未提交和未推送工作，包含 detached HEAD，排除 checkpoint refs。
- T3 短期配对和 Paseo 密码只按请求返回，不缓存或记录；不接管 daemon、启用 relay 或改数据库。
  取消或关闭时终止并等待在途命令，保留用户数据。

运行 `go -C remote/workspace/agent test -race ./...`。协议变更联动
[控制面 client](../../../control/src/control/workspaces/agent.py) 与双方真实 socket/executable 测试。

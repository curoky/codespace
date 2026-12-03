# node-tool

## Scope

隔离 Node CLI 安装器。[install.go](install.go) 负责布局和 launcher；pnpm 负责解析、下载与 store。

## Key Contracts

- 保留 scoped 包布局，从安装结果的 `package.json#bin` 发现命令。payload 可搬迁，固定 Node
  路径必须可用；不跟随项目 PATH 切换 runtime，不装 runtime 或改 profile。
- Lifecycle scripts 按包授权，其副作用不限于安装根。包或公开命令冲突即失败，不支持覆盖或并发写入；
  准备失败保留旧安装，发布后 launcher 失败可能留下不完整安装。

运行 `go -C tools test -race ./node-tool`；binding 和搬迁用原生 pnpm 与真实 payload 验证，
覆盖受影响的 macOS 或 Workspace 安装入口。

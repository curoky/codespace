# java-tool

## Scope

隔离 Java CLI 安装器。[install.go](install.go) 负责布局和 launcher；Coursier 负责解析、下载与 cache。

## Key Contracts

- payload 可搬迁，固定 JDK 路径必须可用；固定 JDK 与 inherit-java 互斥，不注册系统 JDK 或修改 profile。
- 保留 resolver 排序的完整 classpath，不依赖运行期 cache。显式 URL 校验 SHA-256；解包拒绝路径逃逸、链接和特殊 entry。
- 包或公开命令冲突即失败，不支持覆盖或并发写入；准备失败保留旧安装，发布后 launcher 失败可能留下不完整安装。

运行 `go -C tools test -race ./java-tool`；binding 和搬迁用原生 Coursier 与真实 payload 验证，
覆盖受影响的 macOS、Workspace 或 [Toolpack](../../remote/workspace/toolpack/AGENTS.md) 入口。

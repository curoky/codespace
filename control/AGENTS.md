# Control Plane

## Scope

从 Mac 的 Podman Machine 管理 Linux Host 上的 Workspace、Service 和 SSH 转发。Web 提供本机
HTTP API，独立的隧道进程监听远端容器事件并管理 OpenSSH。开发或评审前先读 [DESIGN.md](DESIGN.md)。

## Key Contracts

- **业务入口与所有权。** 目标为本机 HTTP API 和 Dashboard，部署及维护操作统一由 Web 执行。
  隧道进程独占每台 Host 的两个 OpenSSH master。管理连接承载 Host 命令与 Podman API，数据连接
  承载 Workspace 和 Service 的 TCP 转发，两者分别重连。Web 读取实际状态或限时等待，Mac SSH 别名
  由隧道进程维护。改动 socket 命名或转发前，先读 [Socket layout](DESIGN.md#socket-layout) 和
  [Connection recovery](DESIGN.md#connection-recovery)。
- **配置与私有镜像。** 每个 `(project/service, host)` 至多一个实例。[示例](config.example.yaml) 与
  [schema](src/control/shared/config.py) 定义部署配置，`container` 按 Compose 语义透传 Podman。
  GHCR 发布 Web、Tunnel 和 s6 的通用镜像。`control/config.yaml` 与 `tools/csecret/secrets.json`
  仅由 Mac 的 [Dockerfile.private](Dockerfile.private) 写入本地私有镜像。
  Mac 端只有 `~/.ssh/codespace/` 用于持久写回。远端 Host 认证输入按实际来源独立只读挂载，
  Workspace 登录私钥归 Mac 客户端。改动前先读 [Mounts and file access](DESIGN.md#mounts-and-file-access)。
- **实例与信任。** Web 的变更和配对按 Host 互斥，按完整容器 ID 执行。Web 登记经受信 Host 取得的
  Workspace host 公钥，隧道进程只发布登记匹配的别名，按实例和端点回收转发，并带断线退避。
  T3 配对要求本机同源请求并禁止缓存。Workspace deploy 私钥由 Workspace 持有。
- **远端影响。** Workspace 镜像拥有容器内约定，Control 通过 `podman exec -u x` 调用
  [workspace](../remote/workspace/rootfs/opt/codespace/bin/workspace)，专用环境和路径由镜像管理。
  远端 rootful Podman API 经 SSH 访问。受管容器中，远端 Host socket 的挂载仅授予 Image Maintenance。
  删除默认保留数据，维护默认 dry-run，prune 只清理可证实受管且已闲置的对象，跨 Host 按项报告结果。

## Source layout

| Python 包 | 进程与职责 |
| --- | --- |
| [control.web](src/control/web/) | 公共 HTTP、部署、维护、T3 配对和 Workspace 公钥登记。[HostAccess](src/control/web/host_access.py) 通过私有 HTTP 获取转发状态，通过管理 socket 执行 Host 命令和 Podman 操作。 |
| [control.tunnel](src/control/tunnel/) | [私有 HTTP 服务](src/control/tunnel/app.py) 启动每台 Host 的 [worker](src/control/tunnel/worker.py)，负责建立和恢复两条 SSH 连接、按事件更新转发、发布 Mac SSH 别名。 |
| [control.shared](src/control/shared/) | 两端共用的配置、[HTTP 消息结构](src/control/shared/protocol.py)、[socket 路径](src/control/shared/sockets.py)、只读容器清单与 SSH 文件格式。 |

进程专属代码放入其所属包。两个进程包只依赖自己的实现和 `control.shared`，共享包独立于两端。

## Development and validation

[发布工作流](../.github/workflows/publish-control-container-image.yaml) 从 `control/` 构建
[通用镜像](Dockerfile)。Mac 运行 `task control:rebuild` 更新私有镜像并替换容器。
已有镜像可通过[启动器](start-container.py) 离线重建。只读认证挂载在 Mac 一次性声明，
公钥登记留在唯一的可写挂载，socket 和路由由 Tunnel 重建。见 [Deployment](DESIGN.md#deployment)。

运行 `task check` 与 `uv run --project control --locked pytest control/tests`。变更 Workspace
交互合同时同步运行 [Workspace CLI 测试](../remote/workspace/tests/test_workspace_cli.py)。
T3、SSH 认证与 loopback 端口发布从目标 Mac 验收。

# Control Plane

## Scope

在 Mac 的 rootful Podman Machine 中运行一个本地 HTTP 服务，管理远端 Linux Host 上的 Workspace、
Service 和访问它们的 SSH 转发。整个 Control 容器一起替换。镜像、挂载和现场验收见 [DESIGN.md](DESIGN.md)。

## Key Contracts

- 每个 `(project/service, host)` 至多一个实例。[部署配置](config.example.yaml) 及其
  [schema](src/control/shared/config.py) 定义 placement 与 Compose 风格的容器选项。
- 每台 Host 共用一条 OpenSSH master。Tunnel 串行更新该 Host 的监听和别名，Web 读取已发布的快照。
  部署、删除和配对按 Host 互斥，获取实例后按完整容器 ID 操作。
- Web 从受信 Host 的 `workspace ready` 登记实例及其公钥。只有登记匹配且端口已绑定时才发布
  Workspace SSH 别名。T3 配对要求本机同源请求，返回的凭据禁止缓存。
- 日常删除保留远端数据。维护默认 dry-run，prune 只清理可确认归属且已闲置的资源。受管容器中只有
  Image Maintenance 可挂载远端 Host 的 Podman socket。Workspace 内的操作通过
  [workspace CLI](../remote/workspace/rootfs/opt/codespace/bin/workspace) 以用户 `x` 执行。

## Main Flows

1. 在 Mac 运行 `task control:rebuild` 拉取通用镜像，构建含本机配置与凭据的私有镜像，替换容器并检查首页。
   Machine 运行且私有镜像就绪时可直接运行 [Bash 启动器](start-container.sh)。
2. Control 启动后读取配置、清理生成的旧别名并为每台 Host 启动扫描。断线后的重连、端口选择和 SSH
   路由写回见 [Tunnel lifecycle](DESIGN.md#tunnel-lifecycle)。
3. 运行 `task check` 和 `uv run --project control --locked pytest control/tests`。修改 Workspace CLI 合同时
   同步运行 [Workspace CLI 测试](../remote/workspace/tests/test_workspace_cli.py)。端口发布、跳板与配对在目标 Mac 验收。

## Architecture

| 入口 | 职责 |
| --- | --- |
| [Web](src/control/web/app.py) · [Runtime](src/control/web/runtime.py) | 公共 HTTP、Dashboard、每台 Host 的后台循环与业务操作锁。 |
| [Lifecycle](src/control/web/lifecycle.py) · [Maintenance](src/control/web/maintenance.py) | 部署、删除、配对与远端维护。需要转发时直接调用该 Host 的 Tunnel。 |
| [HostConnection](src/control/host.py) · [Host commands](src/control/host_commands.py) | 管理 SSH master，提供 Podman client、SSH 命令与转发原语。 |
| [Tunnel](src/control/tunnel/manager.py) | 根据运行实例选择端点，增删实际监听、发布别名和快照。 |
| [Shared](src/control/shared/) | 配置、只读 Podman 清单与持久的 SSH 登记格式。 |

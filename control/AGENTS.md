# Control Plane

## Scope

在 Mac 的 rootful Podman Machine 中运行一个本地 HTTP 服务，管理远端 Linux Host 上的 Workspace、
Service 和访问它们的 SSH 转发。整个 Control 容器一起替换。镜像、挂载和现场验收见 [DESIGN.md](DESIGN.md)。

## Key Contracts

- 每个 `(project/service, host)` 至多一个实例。[部署配置](deployment.example.yaml) 及其
  [schema](src/control/config/schema.py) 定义 placement 和固定端口。`container` 使用 podman-py 字段名，
  各层 `mounts` 拼接，目标路径不得重复。Workspace 的 `encrypt` 继承项目默认值，由容器选择
  `/workspace` 的视图。
- Control 容器名为 `codespace-control`。远端容器和 Mac SSH 别名由 `Target` 生成，命名见
  [Resource identity](DESIGN.md#resource-identity)。部署、清单和运维共用这一身份规则。
- 独立隧道进程为每台 Host 维护管理和数据两条 OpenSSH master。Server 通过管理 master 和 Podman
  原生 socket 操作 Host，并用数据 master 判断固定 TCP 入口的状态。部署、删除和配对按 Host
  互斥。实例操作使用完整容器 ID。
- Server 从受信 Host 的 `workspace ready` 登记实例及其公钥。配置决定 Workspace SSH 别名。Mac 严格校验登记公钥，登记文件按别名、公钥和完整容器 ID 读取。Dashboard 按实例 ID 和实际发布端口显示 SSH 入口。T3 配对要求本机同源请求，返回的凭据禁止缓存。
- 日常删除保留远端数据。运维命令与 Server 共用每台 Host 的操作锁，默认 dry-run，prune 只清理可确认归属且已闲置的资源。受管容器中只有
  Image Maintenance 可挂载远端 Host 的 Podman socket。Workspace 内的操作通过
  [workspace CLI](../remote/workspace/rootfs/opt/codespace/bin/workspace) 以用户 `x` 执行。

## Main Flows

1. 在 Mac 运行 `task control:rebuild`，拉取镜像、从 csecret 注册 Podman secret、替换容器并在
   VM 内检查首页。Machine 运行且镜像和 secret 就绪时可直接运行 [Bash 启动器](start-container.sh)。
2. 容器使用与 Workspace 共用的 s6 构建流程。默认 s6-rc bundle 先解密配置和凭据到 tmpfs，
   再分别启动 Server 和隧道进程。Server 生成 SSH 别名，
   隧道进程建立固定转发。进程和端口约定见
   [SSH connections](DESIGN.md#ssh-connections)和 [Fixed endpoints](DESIGN.md#fixed-endpoints)。
3. 从 Mac 运行 `task control:maintenance -- <command>` 管理 Podman secret、Toolpack 和闲置资源。
   命令及参数见 [Host maintenance](DESIGN.md#host-maintenance)。
4. 运行 `task check` 和 `uv run --project control --locked pytest control/tests`。修改 Workspace CLI 合同时
   同步运行 [Workspace CLI 测试](../remote/workspace/tests/test_workspace_cli.py)。端口发布、跳板与配对在目标 Mac 验收。

## Architecture

| 入口 | 职责 |
| --- | --- |
| [Config](src/control/config/) | 读取配置和凭据，校验部署位置，将端口和容器选项解析为运行参数。 |
| [Web](src/control/web/) | Dashboard 静态页面、样式和浏览器代码。 |
| [Server](src/control/server.py) · [Deploy](src/control/deploy.py) | HTTP API、实例生命周期、配对和 Dashboard 状态。 |
| [Tunnel](src/control/tunnel.py) | 独立进程，维护 SSH master 和固定转发。 |
| [Maintenance](src/control/maintenance.py) | 独立 CLI，通过管理 socket 执行 Host 运维。 |
| [Host](src/control/host.py) · [Containers](src/control/containers.py) | 共享的 SSH、操作锁和 Podman 访问。 |

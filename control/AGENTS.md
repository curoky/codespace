# Control Plane

## Scope

在 Mac 的 rootful Podman Machine 中运行一个本地 HTTP 服务，管理远端 Linux Host 上的 Workspace、
Service 和访问它们的 SSH 转发。整个 Control 容器一起替换。镜像、挂载和现场验收见 [DESIGN.md](DESIGN.md)。

## Key Contracts

- 每个 `(project/service, host)` 至多一个实例。[部署配置](config.example.yaml) 及其
  [schema](src/control/shared/config.py) 定义 placement 与 Compose 风格的容器选项。
- 每台 Host 共用一条 OpenSSH master。它一次性绑定配置中的所有固定 TCP 入口。Web 按请求读取该 Host 的 Podman 清单。
  部署、删除和配对按 Host 互斥，获取实例后按完整容器 ID 操作。
- Web 从受信 Host 的 `workspace ready` 登记实例及其公钥。配置决定 Workspace SSH 别名。Mac 严格校验登记公钥，登记文件按别名、公钥和完整容器 ID 读取。Dashboard 按实例 ID 和实际发布端口显示 SSH 入口。T3 配对要求本机同源请求，返回的凭据禁止缓存。
- 日常删除保留远端数据。维护默认 dry-run，prune 只清理可确认归属且已闲置的资源。受管容器中只有
  Image Maintenance 可挂载远端 Host 的 Podman socket。Workspace 内的操作通过
  [workspace CLI](../remote/workspace/rootfs/opt/codespace/bin/workspace) 以用户 `x` 执行。

## Main Flows

1. 在 Mac 运行 `task control:rebuild` 拉取通用镜像，构建含本机配置与凭据的私有镜像，替换容器并检查首页。
   Machine 运行且私有镜像就绪时可直接运行 [Bash 启动器](start-container.sh)。
2. Control 启动时生成 SSH 别名，并为每台 Host 建立固定转发。端口声明和生效时机见
   [Fixed endpoints](DESIGN.md#fixed-endpoints)。
3. 运行 `task check` 和 `uv run --project control --locked pytest control/tests`。修改 Workspace CLI 合同时
   同步运行 [Workspace CLI 测试](../remote/workspace/tests/test_workspace_cli.py)。端口发布、跳板与配对在目标 Mac 验收。

## Architecture

| 入口 | 职责 |
| --- | --- |
| [Web](src/control/web/app.py) · [Runtime](src/control/web/runtime.py) | 公共 HTTP、Dashboard、每台 Host 的后台循环与业务操作锁。 |
| [Lifecycle](src/control/web/lifecycle.py) · [Maintenance](src/control/web/maintenance.py) | 部署、删除、配对与远端维护。部署使用同一份固定端口计划，T3 配对核对实际绑定。 |
| [HostConnection](src/control/host.py) · [Host commands](src/control/host_commands.py) | 管理 SSH master，提供 Podman client、SSH 命令与转发原语。 |
| [Port plan](src/control/shared/config.py) · [Port bindings](src/control/shared/ports.py) | 从部署位置、端口偏移和显式覆盖生成 SSH、Podman 和 Mac 使用的同一套端口。 |
| [Shared](src/control/shared/) | 配置、只读 Podman 清单与持久的 SSH 登记格式。 |

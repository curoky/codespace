# Control Plane

## Scope

从 Mac 管理 Linux Host 上的 Workspace 与 Service（入口见 [cli.py](src/control/cli.py) 与
`task serve`）。Web 仅监听 loopback，operation、inventory 与常驻隧道均为单进程内存态，不持久恢复。

## Key Contracts

- **单一事实源与配置透传**：每个 `(project/service, host)` 至多一个实例，部署配置以
  [config.example.yaml](config.example.yaml) 与 [config.py](src/control/config.py) 为准。
  `container` 对齐 Compose 语法并透传至 Podman，不在控制面维护参数白名单；部署配置不体现
  T3 等应用专属概念。
- **高内聚容器边界**：控制面不向 Workspace 注入专用环境变量，也不直接触碰容器内部路径或服务；
  所有容器内生命周期交互统一经 `podman exec -u x` 调用镜像的
  [/opt/codespace/bin/workspace](../remote/workspace/rootfs/opt/codespace/bin/workspace)。
- **安全与凭据边界**：明文 `control/config.yaml` 与 `tools/csecret/secrets.json` 不入 Git，
  凭据不进 Web 或日志；Workspace deploy 私钥不离开容器；T3 配对仅接受本机同源请求且禁止缓存；
  Host Podman socket 仅授予
  [Image Maintenance](../remote/support/image-maintenance/rootfs/etc/supercronic/crontab)。
- **隧道与 SSH 路由**：每台 Host 复用单层 OpenSSH ControlMaster 承载 Podman API 与全部常驻
  端口转发，按 `(container_id, endpoint)` 归属回收并带断线指数退避；终端/编辑器 SSH 路由独立于
  Web 运行，经零依赖的 [ssh_proxy.py](src/control/ssh_proxy.py) 复用持久化 master 后 `exec` 交棒给原生 `ssh`。
- **副作用与运维边界**：默认删除保留数据，仅显式 `purge` 清理数据；[maintenance.py](src/control/maintenance.py)
  默认 dry-run，跨 Host 不构成事务，prune 仅删可证实受管且不再活跃的对象。

## Validation

运行 `task check` 与 `uv run --project control --locked pytest control/tests`；改动容器接口契约时
同步运行 [test_workspace_cli.py](../remote/workspace/tests/test_workspace_cli.py)。

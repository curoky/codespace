# Control Plane

## Scope

Control 在 Mac 的 Lima VM 中管理远端 Linux Host 上的 Workspace、Service 和 SSH 转发。
本地 Control 容器整体替换，远端实例按部署位置独立管理。

## Key Contracts

- 每个 `(kind, name, host)` 至多一个实例。部署、清单和运维共用 `Target`，实例操作使用完整
  容器 ID。配置见 [示例](deployment.example.yaml) 和 [schema](src/control/config/schema.py)。
  `container` 使用 podman-py 字段名，各层 `mounts` 拼接且目标不得重复。Workspace 的 `encrypt`
  继承项目默认值，由容器选择 `/workspace` 的视图。
- 每台 Host 的管理 SSH master 执行 Host 命令并转发 Podman socket。
  [部署端口](src/control/config/ports.py)可从 Mac 直连、经 SSH 跳板访问，或由数据 master 转发。
  使用单跳访问时，Workspace SSH 直接经跳板，T3 等 TCP 端口由 Control 连到跳板转发。
  跳板来自 OpenSSH 配置，必须能直接访问发布地址与端口。使用固定转发时，远端实例停机后监听仍在。
  `published` 在远端 Host 监听，`local` 在 Mac 全局唯一，8003 留给 Dashboard。
  共享 SSH 配置只声明连接和认证，Control 管理转发。
- Workspace 必须提供 SSH 22 和 T3 8040。Dashboard 要求实例运行且实际发布匹配，
  经固定转发的端口还要求对应数据 master 在线，SSH 还要求该实例已登记公钥。
  T3 配对要求本机同源请求，签发前后核对实例与
  发布端口，凭据响应禁止缓存。其他 HTTP 约束和路由见 [server.py](src/control/server.py)。
- 部署、删除、配对和运维 CLI 共用每台 Host 的操作锁。受管容器中只有 Image Maintenance
  可挂载 Host Podman socket。Workspace 内的操作以 `x` 运行，入口是
  [workspace CLI](../remote/workspace/rootfs/opt/codespace/bin/workspace)。

## Main Flows

### Startup and credentials

按 [macOS skill](../.agents/skills/manage-macos-environment/SKILL.md#可选-lima-配置) 创建 Lima 实例
并装配 Home。启动前在 checkout 中准备明文 `control/deployment.yaml` 和
`tools/csecret/secrets.json`，需要解密时单独使用 [csecret](../tools/csecret/AGENTS.md)。
`task control:rebuild` 启动 VM、拉取镜像并创建 Control，明文以只读方式挂载到 `/etc/control/`。
`sync-secrets` 从该目录的 `secrets.json` 读取 Workspace key。

本地验证从仓库根运行
`limactl shell codespace-control sudo nerdctl build -f control/Dockerfile -t codespace-control:dev .`，
再运行 `control/start-container.sh codespace-control:dev`。替换挂载源文件后重建 Control。
修改远端发布端口时，还需重建对应的远端实例。

### Workspace lifecycle

Server 发布固定 SSH 别名。部署时通过受信 Host 的 `workspace ready` 取得公钥，登记别名、
公钥和完整容器 ID，再注册 Git deploy key 并检出源码。deploy key 标题使用跨重建稳定的
`workspace:<project>@<host>`。普通删除撤销 deploy key 和实例公钥登记，保留远端持久数据。

### Host maintenance

`task control:maintenance -- <command>` 默认预览所有配置的 Host，`--host` 选单台，
`--apply` 才应用。参数见 `task control:maintenance -- --help`。清理数据前先删除对应实例，
再确认预览显示 `in_use: no`。Toolpack 预览可能创建临时只读检查容器。

### Validation

运行 `task check` 和 `uv run --project control --locked pytest control/tests`。修改 Workspace CLI
合同还需运行 [Workspace CLI 测试](../remote/workspace/tests/test_workspace_cli.py)。替换 Control
后，在目标 Mac 验证 Dashboard `http://127.0.0.1:8003/`、实际跳板连接、Workspace SSH 和 T3 配对。

## Architecture

- [Lima 模板](lima.yaml)、[启动器](start-container.sh) 和 [Dockerfile](Dockerfile) 定义本地运行与
  镜像边界。[发布 workflow](../.github/workflows/publish-control-container-image.yaml) 从仓库根构建，
  [s6](rootfs/etc/s6/) 分别运行 Server 和 Tunnel。
- [server.py](src/control/server.py) 提供 Dashboard 和 API，[operations.py](src/control/operations.py)
  与 [deploy.py](src/control/deploy.py) 负责实例编排。[tunnel.py](src/control/tunnel.py) 与
  [host.py](src/control/host.py) 管理 SSH 和 Podman 连接，[maintenance.py](src/control/maintenance.py)
  提供运维入口。

## External Interactions & Side Effects

### macOS mounts and network

Control 使用 Lima VM 的 host 网络。Lima 将 Dashboard 和固定转发自动发布到 Mac loopback，
通过 `user-v2` 使用 Mac VPN 路由。

Mac 与 Control 共用 `FILE:/tmp/krb5_ccache`，共享父目录可在 Mac 原子替换缓存后读到新票据。
[Mac SSH 配置](../macos/home/.ssh/config) 读取 `~/.ssh/codespace/` 下的 Workspace 别名，
直连和单跳别名读取 Control 登记的实例公钥。其他连接使用共享 `known_hosts`，首次连接记录公钥，
后续公钥变化时拒绝连接。Control 的实例公钥登记包含容器 ID，供 Dashboard 判断 SSH 就绪及
删除实例时判断是否应移除登记。
登录私钥由 Mac 管理。

### Control container files

[启动器](start-container.sh) 在创建容器时准备以下路径。容器以用户 `x` 运行，根文件系统只读。

| 容器路径 | 来源及用途 |
| --- | --- |
| `/etc/control/deployment.yaml`、`/etc/control/secrets.json` | 从 checkout 只读挂载的部署配置与凭据。 |
| `/home/x/.ssh/config` | 由镜像提供的 Control SSH 主配置，直接加载 Host 与跳板定义。 |
| `/home/x/.ssh/config.d/devbox2.conf` | 从 devbox2 checkout 只读挂载的 Host 与跳板定义。 |
| `/home/x/.ssh/codespace/` | Mac 可写共享目录。Server 发布 `workspace-<project>.<host>.conf`，在 `known_hosts.d/` 按 SSH 别名登记实例公钥。Mac 和 Control 的 OpenSSH 将 Workspace、Host 和跳板公钥保存在 `known_hosts`，Control 容器重建后继续使用。 |
| `/etc/krb5.conf` | 从 Mac `/private/etc/krb5.conf` 只读挂载。 |
| `/run/`、`/tmp/` | 可写 tmpfs。s6 初始化 `/run/control/`，并将 `/tmp/krb5_ccache` 链接到 `/mnt/macos-tmp/krb5_ccache`。 |

### Tunnel runtime files

以下运行文件位于 `/run/control/`。隧道进程在连接断开后清理对应 socket 并重连。
该目录随容器重建清空。[Control SSH 配置](rootfs/home/x/.ssh/config) 在共享目录登记首次
连接的 Host 和跳板公钥，后续连接拒绝公钥变化。

| `/run/control/` 下的路径 | 用途 |
| --- | --- |
| `<host>.manage.sock` | 管理 SSH master，用于执行远端命令。 |
| `<host>.podman.sock` | 管理 SSH master 转发的远端 `/run/podman/podman.sock`，供 Server 和运维 CLI 使用。 |
| `<host>.host-forward.sock` | 连接到 Host 的数据 SSH master，提供固定 TCP 转发。 |
| `<host>.jump-forward.sock` | 直接连接该 Host 的跳板，为需要本地监听的单跳 TCP 端口提供转发。 |
| `tunnels.txt` | 隧道进程启动时生成的各 Host 管理和数据连接命令，包含完整转发参数。 |
| `jump-%C.sock` | `ProxyJump` 复用的 SSH 控制 socket，`%C` 由 OpenSSH 展开。 |
| `<host>.lock` | Server 和运维 CLI 共用的每 Host 操作锁，关闭文件时释放。 |

### Remote Host storage

Control 通过管理 SSH 连接解析远端登录用户的 `$HOME/codespace`。`${RESOURCE_DATA}` 展开为
当前部署位置目录，部署时创建该目录和配置引用的下级 bind mount 源。下列 Workspace 子目录
来自[部署示例](deployment.example.yaml)。

```text
$HOME/codespace/
├── workspaces/<project>/
│   ├── workspace.plain/   # 挂载到 /workspace.plain，存放明文工作区
│   ├── workspace.enc/     # 挂载到 /workspace.enc，存放工作区密文
│   ├── podman/            # 挂载到 /opt/podman/data，保存内部 rootless Podman 数据
│   └── cache/             # 整体挂载到 /data，存放 T3、Codex、Claude 和 IDE 的 Home 目录，含 Claude token
└── services/<service>/    # 服务数据子目录由部署配置声明
```

Web 删除实例时保留部署位置目录。数据目录由运维 CLI 的 `prune-data --apply` 清理，限于已配置且
无容器引用的目录。默认扫描 Workspace，清理单个 Service 时指定 `--host <host> --target service:<name>`。

远端 rootful Podman 管理镜像、容器、secret 和命名卷。`sync-toolpack` 填充
`project_defaults.toolpack_volume` 指定的卷（默认 `codespace-toolpack`），并在卷根写入
`.codespace-toolpack-digest`。部署示例将该卷只读挂载到 Workspace 的 `/opt/toolpack`。

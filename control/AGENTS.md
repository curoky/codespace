# Control Plane

## Core Intent

在 Mac 的 rootful Podman Machine 中运行一个本地 HTTP 服务，管理远端 Linux Host 上的 Workspace、
Service 和访问它们的 SSH 转发。Control 容器整体替换，远端实例按部署位置独立管理。

## Key Contracts

- 每个 `(kind, name, host)` 至多一个实例。[部署配置](deployment.example.yaml) 及其
  [schema](src/control/config/schema.py) 定义部署位置。`container` 使用 podman-py 字段名，各层
  `mounts` 拼接，目标路径不得重复。Workspace 的 `encrypt` 继承项目默认值，由容器选择 `/workspace` 的视图。
- 部署、清单和运维共用 `Target`。Host 上的容器名为 `codespace-<kind>-<name>`，Workspace 的
  Mac SSH 别名和默认 T3 标签为 `codespace-workspace-<project>.<host>`。Git deploy key 标题使用
  跨重建稳定的部署位置 ID `workspace:<project>@<host>`。实例操作使用完整容器 ID。
- [固定端口](src/control/config/ports.py) 在各部署位置声明。`published` 是专用于该位置的 Host
  发布端口，TCP 记录带 `local` 才转发到 Mac。Workspace 必须转发 SSH 22 和 T3 8040。
  Dashboard 以数据 master 在线、实例运行且 Podman 实际发布匹配为入口就绪条件，SSH 还要求该实例已登记。
  T3 配对要求本机同源请求，签发前后核对实例和实际发布端口，凭据响应禁止缓存。
- 隧道进程为每台 Host 独立维持管理和数据两条 OpenSSH master。Server 和运维 CLI 通过管理连接运行
  Host 命令并访问转发到本地的原生 Podman socket。数据连接在建连时注册该 Host 的固定 TCP 转发，
  容器停机期间监听仍在。Control 使用的 SSH 配置片段只声明连接和认证，所有转发由 Control 管理。
- 部署、删除、配对与运维 CLI 共用每台 Host 的操作锁。受管容器中只有 Image Maintenance 可挂载
  Host Podman socket。Workspace 内的操作以用户 `x` 执行，入口是
  [workspace CLI](../remote/workspace/rootfs/opt/codespace/bin/workspace)。

## Main Flows

### Startup and credentials

在 Mac 运行 [`task control:rebuild`](../Taskfile.yaml)，启动 rootful Machine、
拉取发布镜像、从 csecret 经 stdin 注册 Podman secret、替换 `codespace-control`
并在 VM 内检查首页。Machine 中镜像和 secret 就绪时可直接运行 [启动器](start-container.sh)。
新容器启动失败时，旧容器可能已被移除。

s6 的 [解密 oneshot](rootfs/etc/s6/s6-rc.d/init/decrypt/run.sh) 从只读挂载的
`/run/secrets/codespace_workspace_key` 读取口令，将镜像中的密文解密为
`/run/control/deployment.yaml` 和 `/run/control/secrets.json`。目录在 tmpfs 上，权限为
`0700`，明文文件权限为 `0600`。解密成功后 s6 分别启动 Server 和隧道进程。
`sync-secrets` 向需要 Workspace key 的 Host 分发同一口令。修改部署或凭据密文后，等包含新密文的
镜像发布再替换 Control。改固定端口后还需重建对应的远端实例，Podman 在创建容器时应用发布规则。

### Workspace lifecycle

Server 启动时按配置生成 SSH 别名。部署时从受信 Host 上的 `workspace ready` 取得公钥，
登记别名、公钥和完整容器 ID，再注册所需的 Git deploy key、检出源码并准备打开路径。
Dashboard 先取部署布局，再按 Host 读取 Server 组装的部署位置、实例和操作进度。
普通删除撤销 Workspace deploy key 并清理由该实例登记的 SSH 公钥，保留远端持久数据。

### Host maintenance

通过 `task control:maintenance -- <command>` 同步 Podman secret、填充 Toolpack 或清理闲置资源。
默认预览所有配置的 Host，`--host` 选单台，`--apply` 才应用变更。输出按 Host 分组，任一 Host
忙或失败时返回非零状态。命令参数见 `task control:maintenance -- --help`。

- `sync-toolpack --force --apply` 可重填已有卷。预览也可能在 Host 创建临时容器来只读检查卷。
- `prune-data` 默认检查 Workspace 目录。使用 `--host HOST` 配合 `--target workspace:NAME`
  或 `--target service:NAME` 选择单个位置。先删除实例，再预览并确认 `in_use` 为 `no` 后应用。
  仍有容器或 bind mount 引用、或无法确认归属的目录会保留。
- `prune-deploy-keys` 只清理能对应到配置中的部署位置、且已无实例使用的 provider deploy key。

### Validation

运行 `task check` 和 `uv run --project control --locked pytest control/tests`。
修改 Workspace CLI 合同时同步运行
[Workspace CLI 测试](../remote/workspace/tests/test_workspace_cli.py)。
在目标 Mac 配好运行时转发后，访问 `http://127.0.0.1:8003/`，通过实际跳板验证
`ssh codespace-workspace-<project>.<host>` 和 Dashboard 的 T3 配对。替换 Control 后确认
固定端口及 SSH 别名恢复，并重新配对一次。

## Architecture

| 路径 | 职责 |
| --- | --- |
| [`Dockerfile`](Dockerfile) · [`start-container.sh`](start-container.sh) | 从仓库根构建 Control 镜像，在 Mac 的 rootful Podman Machine 中替换容器。镜像由 [发布 workflow](../.github/workflows/publish-control-container-image.yaml) 构建。 |
| [`rootfs/etc/s6/`](rootfs/etc/s6/) | 镜像内同路径放置的启动脚本和 s6-rc graph。解密完成后独立运行 `control.server` 和 `control.tunnel`，与 Workspace 共用 [s6 安装](../remote/runtime/s6/install-s6.sh)。 |
| [`src/control/`](src/control/) | Python 包，构建时复制到 `/opt/control/src/control/`，运行环境在 `/opt/control/.venv/`。 |
| [`config/`](src/control/config/) | 部署配置 schema、端口映射、容器选项与凭据加载。 |
| [`server.py`](src/control/server.py) · [`web/`](src/control/web/) | HTTP 路由及 Dashboard 的 HTML、CSS 和浏览器代码。 |
| [`deploy.py`](src/control/deploy.py) · [`operations.py`](src/control/operations.py) · [`ssh_files.py`](src/control/ssh_files.py) | 实例生命周期、配对、操作进度、SSH 别名和公钥登记。 |
| [`tunnel.py`](src/control/tunnel.py) · [`host.py`](src/control/host.py) · [`containers.py`](src/control/containers.py) | SSH master 与固定转发，以及 Server 和运维 CLI 共用的 Host 连接、锁和 Podman 操作。 |
| [`maintenance.py`](src/control/maintenance.py) | 独立 CLI，通过管理连接同步 secret、填充 Toolpack 和清理闲置资源。 |
| [`tests/`](tests/) | 配置、HTTP、生命周期、SSH 路由及隧道行为的回归测试。 |

### HTTP API

[`server.py`](src/control/server.py) 提供 `GET /` 首页和 `/static/` 资源。
HTTP 请求的主机名须为 `localhost`、`127.0.0.1` 或 `::1`。写请求拒绝跨站请求，
若携带 `Origin`，须与请求同源。T3 配对必须携带 `Origin`。
返回 `202` 的操作在后台执行，进度通过 `GET /api/hosts/{host}` 读取。

| Method | Path | 行为 |
| --- | --- | --- |
| GET | `/api/dashboard` | 返回配置中的 Host、Project 和 Service 布局。 |
| GET | `/api/hosts/{host}` | Host 连通性与各部署位置的实例、端口和操作状态。 |
| POST | `/api/workspaces/{project}/{host}/create` | 创建，返回 `202`。 |
| POST | `/api/workspaces/{project}/{host}/rebuild` | 重建，返回 `202`。 |
| DELETE | `/api/workspaces/{project}/{host}` | 删除实例，返回 `removed`。 |
| GET | `/api/workspaces/{project}/{host}/logs` | 读取 Workspace 容器日志。 |
| POST | `/api/workspaces/{project}/{host}/pair-t3` | 签发 T3 配对凭据。 |
| DELETE | `/api/workspaces/{project}/{host}/operation` | 清除失败操作记录。 |
| POST | `/api/services/{service}/{host}/apply` | 创建或替换，返回 `202`。 |
| DELETE | `/api/services/{service}/{host}` | 删除实例，返回 `removed`。 |
| GET | `/api/services/{service}/{host}/logs` | 读取 Service 容器日志。 |
| DELETE | `/api/services/{service}/{host}/operation` | 清除失败操作记录。 |

## External Interactions & Side Effects

### macOS mounts and network

Control 使用 `--network=host`，所以容器内的监听与 Podman VM 共用网络。

| 位置 | 监听 | 用途 |
| --- | --- | --- |
| Podman VM | `0.0.0.0:8003` | Server 的 Dashboard 和 HTTP API。 |
| Podman VM | `0.0.0.0:<local>` | Tunnel 的 SSH TCP 转发。 |
| Mac | `127.0.0.1:8003`、`127.0.0.1:<local>` | 容器运行时的同号端口转发。 |
| 远端 Host | `<host_ip>:<published>` | Podman 发布到实例端口 `target`。 |

远端 `host_ip` 默认是 `127.0.0.1`。`local` 在所有 Host 之间唯一，`8003` 留给 Server。
Workspace 的 `target` 为 `22/tcp` 时用于 SSH，为 `8040/tcp` 时用于 T3。两者各自的
`published` 和 `local` 由部署位置决定。数据 master 转发至远端 Host 的发布端口，通配发布
地址 `0.0.0.0` 或 `::` 使用对应的 loopback 作为转发目标。

[启动器](start-container.sh) 按 Machine 所见的 SSH 目录 UID/GID 运行 `x`，根文件系统
只读。挂载源及符号链接目标都须对 Machine 可见。以下 SSH 路径在 Mac 用户 Home 和
容器的 `/home/x/` 下使用相同的相对路径。

| Home 下的相对路径 | 访问 |
| --- | --- |
| `.ssh/config` | 只读，SSH 主配置。 |
| `.ssh/config.d/*.conf` | 只读，逐个挂载现有片段。 |
| `workspace/devbox2/macos/home/.ssh/big.ssh_config` | 只读，跳板配置。 |
| `.ssh/codespace/workspaces/` | 可写，Server 原子替换别名文件 `config`。 |
| `.ssh/codespace/known_hosts.d/` | 可写，Server 按别名登记 Workspace 公钥。 |

其余挂载如下。源路径中的 `~` 指 Mac 用户 Home。

| Mac 路径或来源 | Control 容器路径 | 访问 |
| --- | --- | --- |
| `~/Library/Preferences/edu.mit.Kerberos` | `/etc/krb5.conf` | 只读。 |
| `~/.local/state/krb5/` | `/var/lib/codespace/krb5-source/` | 只读。 |
| Podman secret | `/run/secrets/codespace_workspace_key` | 只读，`0400`。 |
| tmpfs | `/run`、`/run/secrets`、`/tmp` | 可写，运行状态和临时文件。 |

新增 Host 登录用的 `IdentityFile` 时补相应的只读挂载。
[Mac SSH 配置](../macos/home/.ssh/config) 读取别名并严格校验登记的公钥，登录私钥来自 Mac
上的 `~/.ssh/codespace-client/`。镜像的 Kerberos cache 指向
`/var/lib/codespace/krb5-source/krb5_ccache`。Mac 在已挂载目录续票并替换 cache 文件后，
下一次 SSH 握手会读取新票据。cache 在 Mac 的配置见 [Home 装配](../macos/maintenance/home-links.sh)。

### Tunnel runtime files

每个配置的 Host 在 Control 的 `/run/control/` tmpfs 下有以下 socket。
隧道进程在连接退出时清理对应 socket，并重新建立连接。
Server 和运维 CLI 通过转发的 socket 访问远端 `/run/podman/podman.sock`。

[容器 SSH 配置](rootfs/etc/ssh/codespace-control.conf) 为远端 Host 和 `ProxyJump` 使用
`accept-new`。首次连接将公钥写入 `/run/control/known_hosts`，后续连接拒绝变化的公钥。
该文件在容器重新启动时重新建立。

| 路径 | 用途 |
| --- | --- |
| `/run/control/<host>.manage.sock` | 管理 master 的控制 socket，执行远端命令。 |
| `/run/control/<host>.podman.sock` | 经管理 master 转发的 Podman API socket。 |
| `/run/control/<host>.forward.sock` | 数据 master 的控制 socket，检查连接。 |

同目录的 `/run/control/<host>.lock` 由 Server 和运维 CLI 共用，文件关闭时释放锁。

### Remote Host storage

Control 通过管理 SSH 连接解析远端登录用户的 `$HOME/codespace`。在每个部署位置，
`${RESOURCE_DATA}` 展开为该位置的目录。部署会在 Host 上创建位置目录和其下的 bind mount
源目录。以下 Workspace 子目录来自 [示例部署配置](deployment.example.yaml)。

```text
$HOME/codespace/
├── workspaces/<project>/
│   ├── workspace.plain/   # Workspace /workspace.plain
│   ├── workspace.enc/     # Workspace /workspace.enc，保存密文
│   ├── podman/            # Workspace /opt/podman/data，内部 rootless Podman
│   └── cache/             # T3、Codex 会话和 IDE 等选定的持久目录
└── services/<service>/    # Service 部署目录，子目录由各 Service 的挂载声明决定
```

远端 rootful Podman 另行管理镜像、容器、secret 和命名卷。每台 Host 的 Toolpack 命名卷
由 `project_defaults.toolpack_volume` 指定，默认 `codespace-toolpack`。维护命令在卷根写入
`.codespace-toolpack-digest`，示例中 Workspace 将该卷只读挂载到 `/opt/toolpack`。

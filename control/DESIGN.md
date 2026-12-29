# Control Plane Design

Control 的[通用 Linux 镜像](Dockerfile) 由 GitHub Actions 发布到 GHCR，Mac 通过
[Dockerfile.private](Dockerfile.private) 加入本站配置和凭据。
macOS 上的 Podman Machine 运行一个容器，s6 分别监督 Web 和隧道进程。Web 提供唯一的业务入口 HTTP，
隧道进程自主维护远端连接。当前 checkout 的实现与验证入口见 [AGENTS.md](AGENTS.md)。

```mermaid
flowchart LR
    api["Mac 浏览器 / HTTP 客户端"]
    app["Mac SSH / VS Code / T3"]
    subgraph machine["Podman Machine · Linux VM"]
        subgraph control["Control 容器 · s6"]
            web["Web"]
            tunnels["隧道进程"]
            mgmt["管理 SSH master"]
            fwd["端口转发 SSH master"]
            web -->|"tunnel-api.sock · 状态 / 按需端口"| tunnels
            tunnels -->|"启动和重连 · 通过 cpu1.podman.sock 观察事件"| mgmt
            tunnels -->|"cpu1.fwd.sock · 增删 TCP 监听"| fwd
            web -->|"cpu1.mgmt.sock 执行命令 / cpu1.podman.sock 访问 API"| mgmt
        end
    end
    api -->|"Mac loopback :8003"| web
    app -->|"Mac loopback 固定端口 / 动态池"| fwd
    mgmt -->|"管理连接 · Host 命令与 Podman API"| host["远端 Linux Host · cpu1"]
    fwd -->|"数据连接 · Workspace / Service TCP 流量"| host
```

## Image and network

[发布工作流](../.github/workflows/publish-control-container-image.yaml) 维护
`ghcr.io/curoky/codespace:control` 的 `linux/arm64` 和 `linux/amd64` 镜像。通用构建以
`control/` 为 context，[输入清单](.dockerignore) 只放行应用源码、静态资源、依赖声明和 s6 入口。
公共 CI 在两种原生架构上用合成配置验证私有层和服务启动，发布和 registry cache 只使用通用构建。

Mac 在 rootful Podman Machine 中拉取通用镜像，再以 checkout 根目录为私有构建的 context。
[私有输入清单](Dockerfile.private.dockerignore) 只放行构建定义和两个明文输入。
`COPY` 将 `control/config.yaml` 和 `tools/csecret/secrets.json` 完整写为 root 和业务用户的主组所有、
权限 `0440`。轮换任一文件后重新构建私有镜像并替换容器。私有镜像和本地层缓存均按凭据保管。

**网络选择专用 bridge。** macOS 的 Podman 引擎运行在 Linux VM 内，`--network=host` 共享的是该 VM
的网络命名空间。VM 的 loopback 和 Mac 客户端的 loopback 是两个入口。复用现有
[Podman Machine](../macos/maintenance/start-podman.sh)，由 Podman 把端口同号发布到 Mac 的
`127.0.0.1`，例如 `-p 127.0.0.1:8003:8003/tcp`。Web 和 OpenSSH 的 TCP 监听以及端口占用检查
使用容器可达的 IPv4 接口。Unix socket 留在容器内部。

私有构建验证配置与凭据。替换前，启动器按镜像 ID 以用户 `x` 在隔离网络读取同一份配置，
取得 Dashboard 的 `8003`、固定端口及动态池。Podman 按清单发布到 Mac loopback。
隧道分配器采用相同规则。保留 `8003`，拒绝固定端口冲突，位于池内的固定端口只发布一次并从
动态候选中扣除。Mac 上的端口占用或池耗尽须指出具体端口或范围。容器内的 `ready` 表示
SSH 已成功绑定监听，Mac 到应用的连通性另行验收。

## Mounts and file access

Mac 路径中的 `~/` 表示运行 Podman 的 Mac 用户 Home。启动脚本展开实际源路径，解析装配用的符号链接，
由候选镜像检查认证文件可读、输出目录可写。**Control 写回 Mac 的文件共用一个目录挂载。**

| Mac 挂载源 | Control 容器内的挂载点 | 模式 |
| --- | --- | --- |
| `~/.ssh/codespace/` | `/home/x/.ssh/codespace/` | `rw`，Workspace 公钥登记和 SSH 路由共用 |

| Mac 上持久保存的文件 | 同一文件在 Control 容器内的路径 | 读写者及用途 |
| --- | --- | --- |
| `~/.ssh/codespace/known_hosts.d/<alias>` | `/home/x/.ssh/codespace/known_hosts.d/<alias>` | Web 原子写入受信 Host 返回的 Workspace 公钥和完整容器 ID，按实例归属删除。隧道进程读登记，Mac SSH 读公钥 |
| `~/.ssh/codespace/workspaces/<alias>` | `/home/x/.ssh/codespace/workspaces/<alias>` | 隧道进程为登记匹配的实例原子更新或删除路由。Mac SSH 通过 `Include` 读取 `HostName 127.0.0.1`、实际端口及 `HostKeyAlias` |

**只读输入逐项挂载。** 两条 SSH 主连接均读取 `/home/x/.ssh/config`。按所配置的远端 Host 和跳板
实际使用的 `Include`、`UserKnownHostsFile`、`IdentityFile` 和认证方式选择下表各项。
每个源直接挂到 Linux 客户端会读取的完整路径。首次配置或修改跳板后，可在两端用 `ssh -G` 核对有效配置。

| Mac 原始源路径 | Control 容器内的只读挂载点 | 适用条件 |
| --- | --- | --- |
| `~/.ssh/config` | `/home/x/.ssh/config` | SSH 主配置。仓库的 Home 装配将源链接到 `~/workspace/codespace/macos/home/.ssh/config` |
| `~/.ssh/config.d/<file>.conf` | `/home/x/.ssh/config.d/<file>.conf` | 按需逐个挂载提供 Host、跳板及共用策略的片段，保留 `Include` 的匹配顺序 |
| `~/workspace/devbox2/macos/home/.ssh/big.ssh_config` | `/home/x/workspace/devbox2/macos/home/.ssh/big.ssh_config` | 目标 Host 或跳板使用仓库 SSH 配置中这条外部 `Include` 时挂载 |
| `~/.ssh/known_hosts` | `/home/x/.ssh/known_hosts` | 远端 Host 或跳板以此文件为 `UserKnownHostsFile` 时挂载。使用自定义信任文件时挂其实际路径 |
| `~/.ssh/id_ed25519` | `/home/x/.ssh/id_ed25519` | 私钥认证示例。仅挂管理 Host 或跳板实际使用的 identity 文件，私钥权限 `0600` |
| `~/Library/Preferences/edu.mit.Kerberos` | `/etc/krb5.conf` | GSSAPI 使用这份配置时挂载。Mac 装配源为 `~/workspace/codespace/macos/home/Library/Preferences/edu.mit.Kerberos` |
| `/tmp/krb5_ccache` | `/var/lib/codespace/krb5-source/krb5_ccache` | 当前 Mac Kerberos 配置指定的 FILE cache，仅 GSSAPI 需要。Machine 端须确认读到的是该 Mac 文件 |

**续票和文件替换。** 每次新的串行 GSSAPI 握手前，隧道进程将上表只读 cache 复制为
`/run/codespace/krb5_ccache`（`0600`），通过 `KRB5CCNAME=FILE:/run/codespace/krb5_ccache`
读写工作副本。Mac 与 VM 分别拥有自己的 `/tmp/`。单文件 bind 遇到源文件原子替换时可能仍持有旧 inode，
此时需要重新挂载该输入。若续票器采用原子替换且需热更新，可让它直接在 Machine 可见的专用目录签发票据，
例如直接写 `~/.local/state/krb5/krb5_ccache`，并单独将 `~/.local/state/krb5/` 以 `ro` 挂到
`/var/lib/codespace/krb5-source/`，替代表中的 cache 文件挂载。
[~/workspace/codespace/macos/home/Library/Preferences/edu.mit.Kerberos](../macos/home/Library/Preferences/edu.mit.Kerberos)

**首次切换。** 若此前将 Workspace 登录私钥放在 `~/.ssh/codespace/workspace_login_key_ed25519`，
或将 Git 主机信任链接放在 `~/.ssh/codespace/known_hosts`，先将两项放在仅供 Mac 本机使用的
`~/.ssh/codespace-client/workspace_login_key_ed25519` 和 `~/.ssh/codespace-client/known_hosts`。
核对新位置的身份与原公钥一致，应用 Mac 原生 SSH 配置及 Home 链接，停止占用 Mac 端口的旧 Control，
停用旧代理后清理
`~/.ssh/codespace/mux/`，再开放共享目录。启动器预建两个输出子目录（`0700`），按 Machine
可见的 UID/GID 对齐容器用户 `x` 的访问权限。两种输出都使用同目录 `0600` 临时文件原子替换。
[~/workspace/codespace/macos/home/.ssh/config](../macos/home/.ssh/config) ·
[~/workspace/codespace/macos/maintenance/workspace-ssh.sh](../macos/maintenance/workspace-ssh.sh) ·
[~/workspace/codespace/macos/maintenance/home-links.sh](../macos/maintenance/home-links.sh)

| Mac bind 挂载之外的位置 | 谁读、谁写 |
| --- | --- |
| 镜像 `/etc/codespace/config.yaml` | 构建时从 Mac 的 `~/workspace/codespace/control/config.yaml` 写入。运行时 Web 读部署配置，隧道进程读 Host 和端口规则。配置变更通过替换镜像生效 |
| 镜像 `/etc/codespace/secrets.json` | 构建时从 Mac 的 `~/workspace/codespace/tools/csecret/secrets.json` 写入。运行时 Web 读取所需 provider token 和同步远端 secret 的值。两份镜像文件在运行时均只读 |
| 容器内 `/run/` tmpfs | `--tmpfs /run:rw,exec,nosuid,nodev,mode=0755` 供 s6 写状态、执行服务脚本。s6 为 `x` 建立 `0700` 的 `/run/codespace/`，存放运行时 socket、临时文件和 GSSAPI 工作副本，容器停止后清空 |
| 进程内存及容器日志 | Web 的操作进度和按 Host 加的锁随进程退出释放；隧道进程从远端 Podman 重读运行实例，重建转发。日志写 stdout/stderr，由 Podman 收集 |
| 远端 Linux Host | SSH 登录用户的 `~/codespace/workspaces/<project>/`、`~/codespace/services/<service>/` 由 Web 经管理连接准备。远端 Podman 按部署配置把数据目录挂给 Workspace 或 Service，普通删除保留数据，显式 `purge` 清理 |

`container.volumes`、`mounts` 和 `${RESOURCE_DATA}` 描述**远端**容器的文件系统。
[~/workspace/codespace/control/config.example.yaml](config.example.yaml)

Web 通过容器内的 `/run/codespace/tunnel-api.sock` 查询转发状态。每台远端 Host 对应
`/run/codespace/<host>.mgmt.sock` 和 `/run/codespace/<host>.fwd.sock` 两个 SSH 控制入口。
容器内的 `/run/codespace/<host>.podman.sock` 经管理连接转到远端的 `/run/podman/podman.sock`。
各 socket 的创建方与连接方见 [Socket layout](#socket-layout)。

## Ownership

单 worker Web 按 Host 串行执行部署、维护变更和 T3 配对，查询可并发。部署时通过受信 Host
调用 `workspace ready` 取得公钥。隧道进程拥有连接和端口转发，负责将当前就绪的 SSH 路由写回 Mac。

### Socket layout

以下名称都位于 Control 容器的私有目录 `/run/codespace/`。每个 Host 用两个独立的 OpenSSH
主进程登录同一目标，分别指定自己的 `ControlPath`。例如为 `cpu1` 创建 `cpu1.mgmt.sock` 和
`cpu1.fwd.sock`。Host ID 直接用于文件名，短后缀为 OpenSSH 创建复用 socket 时的临时路径留出空间。

| 文件名 | 监听方与粒度 | 调用方和流量 |
| --- | --- | --- |
| `tunnel-api.sock` | 隧道进程，全容器一份 | Web 发送私有 HTTP 请求，读取端口状态或申请单个按需端口 |
| `<host>.mgmt.sock` | 管理 SSH master，每 Host 一份 | Web 调用 `ssh -S` 执行 Host 命令，如读取环境、准备目录。隧道进程独占该 master 的生命周期 |
| `<host>.podman.sock` | 同一个管理 SSH master，每 Host 一份 | Web 和隧道进程各自用 PodmanClient 访问。管理连接把 HTTP 字节转至远端 `/run/podman/podman.sock`，包括 inspect、事件、日志和 exec |
| `<host>.fwd.sock` | 端口转发 SSH master，每 Host 一份 | 隧道进程用 `ssh -S … -O forward/cancel` 增删 TCP 监听。Mac 客户端连接已发布的 TCP 端口，应用数据沿该 master 的 SSH 连接传输 |

隧道进程按配置主动启动这两条连接，包括尚无应用端口的 Host。两条连接分别记录状态、保活和退避。
新 SSH 握手沿用现有的认证串行约束，防止同时使用 GSSAPI 跳板时争用凭据缓存。Web 重启只关闭
自己的客户端。管理连接不可用时，Web 的 Host 命令返回不可用，避免 OpenSSH 自行建立额外连接。
同一角色的旧 SSH 子进程及监听须回收后才可重用其路径。隧道进程整体退出时一并回收两组子进程。

## HTTP surface

以下接口由 [Web 路由](src/control/web/app.py) 与 [维护实现](src/control/web/maintenance.py) 提供。HTTP 客户端只传资源名和操作选项，凭据由服务端读取。

| 公共入口 | 行为及结果 |
| --- | --- |
| `GET /api/dashboard`、`GET /api/status` | 前者返回 Dashboard 快照，后者列出各 Host 的实际受管实例、端口、离线状态，覆盖原 status 的机器可读结果 |
| `/api/workspaces/{project}/{host}` | 创建、重建、删除、日志、T3 配对、SSH 登记及清理失败 operation。创建及重建返回 `202` 和 operation。`POST …/enroll` 用远端 ready 返回的公钥核对已有信任，再登记完整实例 ID |
| `/api/services/{service}/{host}` | 保留 apply、删除、日志和清理失败 operation。Workspace 和 Service 删除均仅在显式 `purge=true` 时清理远端数据 |
| `POST /api/maintenance/secrets/sync`、`POST /api/maintenance/toolpack/sync` | JSON 请求默认 `apply=false`，Toolpack 接受 `force`。返回按 Host 的计划、结果与错误。全局声明的 secret 同步到配置的 Host；Workspace key 只同步到有 Workspace 引用它的 Host。响应只含名称与动作 |
| `POST /api/maintenance/prune/workspaces`、`POST /api/maintenance/prune/deploy-keys` | 默认 dry-run，显式 `apply=true` 执行。目录清理仅针对当前 Host 上仍有配置的 Project，保留同名容器及任何运行或停止的容器通过 bind 使用的数据。配置外的目录记作 `unmanaged`。Deploy key 按当前配置的仓库和受管标题匹配 |

同一 Host 上争用变更或配对锁时返回 `409`，并释放已完成或失败的操作所持的锁。跨 Host 维护
按 Host 分段执行。operation 保存在 Web 进程内存中，Web 重启后先核对远端状态，再由用户重试中断的变更。
浏览器写请求限定本机来源，T3 配对要求本机同源请求，响应使用 `no-store`。
公开响应和日志中清除凭据，配对码只交给发起配对的客户端。

容器的两个内部服务由 s6 启动。镜像构建、
Podman Machine 启动和容器替换属于部署操作，远端 Workspace 自有的
[workspace 命令](../remote/workspace/rootfs/opt/codespace/bin/workspace) 仍是容器内生命周期的唯一入口。

## Tunnel lifecycle

1. 管理连接首次就绪即全量扫描，同时订阅远端 Podman 事件。订阅成功、事件到达或等待释放旧实例时
   唤醒扫描；周期扫描独立于订阅。核对期间到达的事件触发下一轮，临时读取失败保留上次记录并标记状态未知。
2. 对受管且运行的实例，转发 Podman 实际发布的 TCP 端口，补上配置中的 `tunnel_remote_ports`。
   已发布目标使用远端 Host 的实际绑定，其余使用当前容器 IP。为已登记的 Workspace 建 SSH 转发。
   `tunnel_local_ports` 选择固定的 Mac 端口，其余从已发布池中分配。按完整容器 ID 和端点记录归属。
3. Web 通过 `GET /hosts/{host}/forwards` 立即读取管理连接状态、数据连接状态和各端点的实际绑定。
   创建并连接或配对时，可按完整容器 ID 和目标端口做一次限时等待。隧道进程在同一同步操作中
   检查状态并登记等待者，等待期间释放锁。
   `ready` 返回 `local_port`，超时返回 `pending`，绑定失败、Host 离线或实例消失唤醒等待者。
   Web 按需读取，静置的 Dashboard 显示上一次快照。
4. 仅对声明外的按需端口提供幂等 `PUT /hosts/{host}/instances/{id}/forwards/{port}`。
   隧道进程验证实例、解析实际目标、分配端口，并在同一次请求中限时等候。
   常规转发的发现、创建和回收全由隧道进程触发。

### Connection recovery

| 触发事件 | 对仍在线的一侧和客户端的影响 | 隧道进程的动作 |
| --- | --- | --- |
| 管理 SSH 断开，数据 SSH 在线 | 已发布的监听和已接通的会话继续工作。Host 命令、Podman 操作及新配对暂不可用 | 保留数据 master 和上次核验的转发，将目标归属标记为待核对。新增或变更转发等待管理连接恢复。重新订阅事件并扫描后，只撤销或更新已经变化的绑定 |
| 数据 SSH 断开，管理 SSH 在线 | Host 命令、Podman 查询和事件继续工作。该数据连接上的客户端会话中断，对应端口撤销 `ready` 状态 | 只重连数据侧，经在线的 Podman API 核对当前端点，在新的数据 master 上重新绑定。固定端口按配置恢复，动态端口优先沿用旧值，改号时更新 SSH 别名。客户端重新连接 |
| 两条 SSH 均断开，或隧道进程自身重启 | 两侧分别报告不可用 | 各自重连，管理侧完成实例核对且数据侧绑定监听后才发布 `ready`。隧道进程重启时从配置与远端状态恢复声明内转发，临时申请可再次发起 |

## Replacement and pairing

同名重建采用**停旧再建，接受中断**。一个 Web worker 的 Host 操作锁覆盖重建和配对全过程。
读写实例时使用从可信 Podman inspect 取得的完整容器 ID，名字只参与最初的目标选择。

1. 拉取镜像、检查依赖后，按旧 ID 停止容器，保留数据和停止的容器。
2. 使用已有的私有 GET 按旧 ID 限时等待 `released`。隧道进程完成有效扫描、撤销该 ID 的监听和别名后
   才能确认。管理状态未知、无法确认旧监听已释放或等待超时，均停止本次重建，保留停止的旧实例供重试。
3. 得到确认后按旧 ID 删除容器并清理归属它的公钥登记，创建新实例，按新 ID 执行 `workspace ready`
   并登记返回的 host 公钥。隧道进程按事件重新发布可用入口。若创建失败，Web 报告已经完成的阶段，
   用户可以对缺失实例重新发起创建。普通删除采用同样的停止和释放顺序。删除后的 deploy key 撤销
   或数据清理失败会返回错误；再次提交删除可以在容器已不存在的情况下完成余下清理。
4. 配对时在同一 Host 锁内取得当前实例的就绪端口，并对**同一个 ID**执行 `workspace pair-t3`。
   实例已变或端口归属已失效时结束本次配对并返回冲突，用户重新发起。已有 SSH 和 T3 会话允许中断。

以上顺序约束通过 Control 发起的变更。在远端另行执行的 Podman 操作由事件和扫描发现。管理连接
离线时，若远端另行重建实例并复用地址，已发布的裸 TCP 转发可能继续指向该地址，直到重新核对。
Workspace SSH 仍由 Mac 按已登记的 host key 校验。

## Deployment

[发布工作流](../.github/workflows/publish-control-container-image.yaml) 在 `master` 上的镜像输入变更、
每日定时任务或默认分支手动触发时推送通用镜像。PR 运行构建和冒烟测试。
在开发机从源码构建通用镜像的命令是 `podman build -t localhost/control-runtime:dev control`。

首次在 Mac 准备好 `~/workspace/codespace/control/config.yaml` 和
`~/workspace/codespace/tools/csecret/secrets.json`，完成上文的 SSH 私钥迁出。
`~/.ssh/config` 自动只读挂载。其他认证文件按这台 Mac 的实际情况一次性声明在
`~/.config/codespace/control-mounts.json`，键是 Mac 源路径，值是容器内的绝对路径。
只需主配置时可省略此文件。例如某台 Mac 使用专属 Host 片段与独立的信任文件。

```json
{
  "~/.ssh/config.d/cpu1.conf": "/home/x/.ssh/config.d/cpu1.conf",
  "~/.ssh/known_hosts": "/home/x/.ssh/known_hosts"
}
```

首次部署、更新程序或轮换镜像内的配置与凭据，都从 checkout 根目录执行同一条命令。

```sh
cd ~/workspace/codespace
task control:rebuild
```

[重建任务](../Taskfile.yaml) 启动 rootful Machine，拉取通用镜像，按 Machine 所见的 SSH
目录 UID/GID 构建私有镜像，再调用[启动器](start-container.py)。已有私有镜像且 Machine 已运行时，
直接执行 `control/start-container.py` 可离线重建容器，增减只读挂载也只需这一步。

启动器先用候选镜像和最终挂载检查服务用户的文件访问，再用 Podman 的 `--replace` 替换受管容器。
Web 就绪检查只访问 Mac loopback 的首页。远端 Host 离线时，隧道进程继续独立重连。
容器根文件系统只读，`/run` 用 tmpfs。重建保留 Mac 上的公钥登记；隧道进程清理旧别名，
按当前容器实例重建配置内的转发与路由。已有 SSH 会话会中断，临时按需端口可重新申请。
挂载检查失败时原容器继续运行。Podman 替换完成后如端口发布或服务启动失败，排除故障后可重跑同一命令。
首次迁入的 Workspace 已有可信 pin 时，对对应的 `/api/workspaces/{project}/{host}/enroll`
发送 POST，SSH 路由随后由隧道进程发布。

## Implementation and acceptance

1. **HTTP 业务闭环。** 验证维护函数的结构化结果、dry-run、force、purge 和按 Host 报告失败的语义。
   检查 Web 写操作与配对互斥、同名重建及失败重试。
2. **固定 socket 与进程拆分。** 从 [隧道传输](src/control/tunnel/transport.py) 核对两条 SSH 主连接的所有权，
   对照 [私有 HTTP 服务](src/control/tunnel/app.py) 与 [Web 客户端](src/control/web/host_access.py) 验证状态查询、按需转发和释放等待。
   按 [Host worker](src/control/tunnel/worker.py) 的事件与重连流程验证声明内转发与 SSH 路由。
   存量实例须从受信 Host 核对既有登记公钥，再补齐完整 ID。公钥不符时保持该别名停用，等待重新登记。
3. **私有镜像和 Mac 入口。** 使用合成输入测试两个文件随镜像可读，修改任一输入会更新镜像。核对
   [挂载清单](#mounts-and-file-access) 中只有一个 Mac 可写源，各认证输入分别为只读，Mac 客户端私钥位于挂载树外。
   用 Mac 的 `ssh -G` 检查 Workspace 登录身份及外部 Git 信任路径，用容器内的 `ssh -G` 检查远端 Host 和跳板。
   用业务用户在两个输出子目录测试创建、原子替换和删除，检查 Mac 同步可见，并验证重新创建容器后登记仍在、
   运行时 socket 由新进程创建。
   同时校验端口计划、动态池耗尽和固定端口冲突。
   测试和类型检查以真实项目入口运行。
4. **在目标 Mac 验收。** 用实际 SSH 跳板和需要的 Kerberos 身份访问一台远端 rootful Podman，
   验证票据续期后的下一次 SSH 握手能使用更新的 cache。
   从 Mac 验证 Dashboard、固定及动态转发、原生 SSH 和 T3 配对。只断管理 SSH，验证已有连接及监听可用，
   恢复后只更新发生变化的绑定。只断数据 SSH，验证 Podman 事件与查询继续、客户端能重新连接。
   分别重启 Web、终止隧道进程和替换整个 Control 容器，核对监听归属、残留子进程、私钥位置和 Host 数据保留。

# Control Plane Design

## Image and network

[发布 workflow](../.github/workflows/publish-control-container-image.yaml) 在默认分支的镜像输入变化、
定时或手动触发时构建 `ghcr.io/curoky/codespace:control` 的 amd64 和 arm64 镜像。
[镜像构建](Dockerfile) 使用 Debian 和仓库根 context。[Dockerfile.dockerignore](Dockerfile.dockerignore)
放行 Control 运行时输入和 [csecret](../tools/csecret/AGENTS.md) 的脚本及凭据密文。
`control/` 的构建输入复制到 `/opt/control/`，uv 按 `.python-version` 安装 Python，并按 `uv.lock`
同步运行时依赖。[rootfs](rootfs/) 按镜像内的路径组织 s6 服务定义。
Control 与 Workspace 通过同一份 [s6 安装脚本](../remote/runtime/s6/install-s6.sh) 编译服务数据库、
生成镜像入口，并复用 [关机和 runlevel hooks](../remote/runtime/s6/shared/skel/)。
启动时 s6-rc 拉起默认 bundle。Server 和隧道都依赖 [解密 oneshot](rootfs/etc/s6/s6-rc.d/init/decrypt/)。
Podman 将口令以 `0400` 挂载到 `/run/secrets/codespace_workspace_key`，文件归 Control 运行用户所有。
解密 oneshot 调用 csecret，直接读取该文件。
解密后的 `deployment.yaml` 和 `secrets.json` 位于 tmpfs 的 `/run/control/`，
目录权限为 `0700`，文件为 `0600`。

[启动器](start-container.sh) 在 Mac 的 rootful Podman Machine 中使用已安装的镜像直接替换容器。
Podman 报告镜像和挂载错误，解密失败时容器退出，Server 和隧道进程在读取配置和凭据时报告错误。
启动失败时，旧容器可能已被移除。
Podman 根据 Machine 所见 SSH 目录的 UID/GID 运行用户 `x`，Control 共享 Linux VM 的网络。
Dashboard 和 SSH 固定入口在 VM 中监听，Mac 本机访问依赖容器运行时同号转发到 localhost。
容器根文件系统只读。`/run` 使用 tmpfs，存放 s6 状态、解密文件、SSH socket 和运维锁。
`/tmp` 使用独立的 tmpfs 供临时文件使用。

## Resource identity

Mac 上的 Control 容器名为 `codespace-control`。每台远端 Host 上，Workspace 容器名为
`codespace-workspace-<project>`，Service 容器名为 `codespace-service-<service>`。Workspace
默认使用容器名作为 hostname，Mac SSH 别名及默认 T3 环境标签使用
`codespace-workspace-<project>.<host>`。Git deploy key 标题使用部署位置 ID
`workspace:<project>@<host>`，与容器重建前后的完整容器 ID 独立。

## Mounts and file access

Control 只写回 Mac 上的 `~/.ssh/codespace/known_hosts.d/` 和 `~/.ssh/codespace/workspaces/`，
两者分别作为目录挂载。Server 在前者持久登记 Workspace host 公钥与完整容器 ID，启动时在后者
原子替换统一的别名文件 `config`。Mac 的 [SSH 配置](../macos/home/.ssh/config) 通过 Include 读取别名并校验公钥。
Mac 客户端从 `~/.ssh/codespace-client/` 读取登录私钥和 Git 信任文件。

启动器只读挂载 SSH 主配置、`~/.ssh/config.d/*.conf` 中已有的片段、Host 信任文件、Devbox2 的跳板配置
及 Kerberos profile。按 Mac 与跳板实际使用的 `IdentityFile` 在脚本中
补充对应的只读挂载。挂载源和符号链接的目标都需要对 Machine 可见。

[Home 装配](../macos/maintenance/home-links.sh) 将 Apple Heimdal 和 MIT Kerberos 的默认 FILE cache
设为当前 Mac 用户的 `~/.local/state/krb5/krb5_ccache`。启动器只读挂载整个目录，镜像用
`KRB5CCNAME` 指向其中的 FILE cache。Mac 签发或续票替换文件后，下一次 SSH 握手会直接读取新票据。

## SSH connections

[隧道进程](src/control/tunnel.py) 从配置为每台 Host 建立两条 SSH 连接，分别负责管理和固定 TCP 转发。
启动 master 时以 `-L` 一次性传入固定转发，OpenSSH 完成监听后在固定路径发布控制 socket。
Control 使用的 SSH Include 只声明连接和认证设置。`LocalForward`、`RemoteForward` 和
`DynamicForward` 不适用于这些 Host，固定转发统一在 Control 配置声明。
连接断开时按同一配置重连，s6 分别监督 Server 和隧道进程。
Server 和运维 CLI 直接使用 `/run/control/` 下的原生管理 socket。

| Socket | 用途 |
| --- | --- |
| `<host>.manage.sock` | 管理 SSH master 的控制入口，供 Server 和运维 CLI 执行远端命令。 |
| `<host>.podman.sock` | 管理连接转发的 Unix socket，目标为远端 `/run/podman/podman.sock`。 |
| `<host>.forward.sock` | 数据 SSH master 的控制入口。Server 通过 OpenSSH 检查它，Mac 客户端连接已发布的 TCP 端口。 |

## Fixed endpoints

在每个 Project 或 Service 的 `hosts.<host>.ports` 声明端口。每条记录都写明容器端口
`target` 和固定的 Host 发布端口 `published`，监听地址 `host_ip` 默认为 `127.0.0.1`。
TCP 记录写明 `local` 时转发到该 Mac 端口，省略时仅在 Host 上发布。每个 Workspace
都要将容器的 SSH 22 和 T3 8040 转发到 Mac。配置校验 Mac 端口全局唯一，Host 发布端口
按 Host、协议和监听地址检查冲突。

例如 Mac 的 50010 可经 Control 中的 OpenSSH 到达 cpu1 的 50010，再由 Podman
转到容器的 8040。每台 Host 的数据 master 一次性注册全部 TCP
转发。远端容器停止时监听仍存在，重建后只要 Podman 发布
相同地址，后续连接就会到达新实例。请为该部署位置专用这些 Host 端口。
每个容器 TCP 端口最多声明一条 Mac 转发。

Dashboard 先读取 `GET /api/dashboard` 的分组布局，再独立请求每台 Host 的 `GET /api/hosts/{host}`。
Host 响应按部署位置返回配置、当前实例及操作进度。管理连接未就绪时标记为离线。固定入口可用要求数据 master
在线且容器的实际发布匹配。读取清单或登记失败时返回错误。
长操作按 Host 更新进度，创建、删除和配对使用完整容器 ID。T3 签发凭据前后核对实例与真实的 Host 端口。普通删除保留持久数据。
Mac SSH 别名在 Control 启动时按配置写出，原生 SSH 严格检查受信 Host 登记的公钥。
Dashboard 额外核对登记的容器 ID 和已发布的 SSH 端口。

调整端口后替换 Control 并重建相应的 Workspace 或 Service，Podman 在创建容器时应用发布配置。

## Host maintenance

[运维 CLI](src/control/maintenance.py) 在 Control 容器内独立执行，读取解密后的配置并使用隧道进程的原生管理
socket。每台 Host 的锁覆盖 Server 部署、删除和配对，以及 CLI 运维。锁随调用进程关闭文件而释放。
同步 Workspace key 使用 Control 启动解密时读取的同一个 `/run/secrets/codespace_workspace_key`。

```bash
task control:maintenance -- sync-secrets
task control:maintenance -- sync-toolpack --host cpu1 --apply
task control:maintenance -- prune-data
task control:maintenance -- prune-data --host h100 --target service:vllm
task control:maintenance -- prune-deploy-keys
```

命令默认预览所有配置的 Host，加 `--host` 可选一台。加 `--apply` 才写入或清理。
`prune-data` 默认检查 Workspace 数据目录。使用 `--host` 和 `--target workspace:NAME`
或 `--target service:NAME` 可以检查单一部署位置。先在 Dashboard 删除实例，再预览并确认该目录
的 `in_use` 为 `no`，最后用 `--apply` 清理。仍有容器或 bind mount 引用的目录会保留。
`sync-toolpack --force --apply` 可重填已有卷。输出为按 Host 分组的 JSON，任一 Host 忙或失败时返回非零状态。

## Deployment

Mac 从 `~/workspace/codespace` 运行 `task control:rebuild`。该任务创建或启动 rootful Machine、
拉取镜像，从本机 csecret 经 stdin 注册 Podman secret，调用启动器并在 VM 内等待 Dashboard 首页响应。

```bash
task control:rebuild
```

配置和凭据密文更新后，等新镜像发布再执行该任务。Machine 中已有镜像和 secret 时，可直接运行
`control/start-container.sh`。首次单独运行启动器前，可手动注册 secret。

```bash
tools/csecret/csecret.sh get codespace_workspace_key |
  podman --connection podman-machine-default-root secret create --replace codespace_workspace_key -
```

可在仓库根本地构建镜像。

```bash
podman build -f control/Dockerfile --ignorefile control/Dockerfile.dockerignore -t localhost/codespace-control:dev .
```

使用 Kerberos 的 Mac 先执行 `macos/maintenance/home-links.sh` 装配配置，再用
`kinit` 签发票据。单独运行的续票程序若显式指定路径，也使用同一 FILE cache。


在容器运行时为 Mac 配好 localhost 转发后，从 Mac 访问 `http://127.0.0.1:8003/`。用一台运行的
Workspace 验证 `ssh codespace-workspace-<project>.<host>` 和 Dashboard 的 T3 配对。替换 Control 容器后检查固定端口、
SSH 别名是否恢复，并重新配对一次。

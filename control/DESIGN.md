# Control Plane Design

## Image and network

[发布 workflow](../.github/workflows/publish-control-container-image.yaml) 在默认分支的镜像输入变化、
定时或手动触发时构建 `ghcr.io/curoky/codespace:control` 的 amd64 和 arm64 镜像。
[镜像构建](Dockerfile) 使用 Debian 和仓库根 context。[Dockerfile.dockerignore](Dockerfile.dockerignore)
放行 Control 运行时输入和 [csecret](../tools/csecret/AGENTS.md) 的脚本及凭据密文。
`control/` 的构建输入复制到 `/opt/control/`，uv 按 `.python-version` 安装 Python，并按 `uv.lock`
同步运行时依赖。[rootfs](rootfs/) 按镜像内的路径组织入口及 s6 服务文件。
[入口脚本](rootfs/opt/control/init.sh) 从 `CODESPACE_WORKSPACE_KEY` 读取解密口令，清除传给后续进程的环境变量，
再通过 stdin 交给 csecret。明文位于 tmpfs 的 `/tmp/codespace/`，目录权限为 `0700`，文件为 `0600`。
Podman 的容器配置保存启动环境，Machine 管理员可以查看。

[启动器](start-container.sh) 在 Mac 的 rootful Podman Machine 中使用同一个镜像 ID 预检和启动。
预检在隔离网络中使用同一组只读认证挂载，运行解密入口的 `validate` 模式。Podman 验证挂载源可用，
入口脚本校验配置及必需的 Git provider 凭据。预检通过后才替换运行容器。
Podman 根据 Machine 所见 SSH 目录的 UID/GID 运行用户 `x`，Control 共享 Linux VM 的网络。
Dashboard 和 SSH 固定入口在 VM 中监听，Mac 本机访问依赖容器运行时同号转发到 localhost。
s6 分别启动 Web 和隧道进程。容器根文件系统只读，SSH socket 位于 tmpfs。

## Mounts and file access

Control 只写回 Mac 上的 `~/.ssh/codespace/known_hosts.d/` 和 `~/.ssh/codespace/workspaces/`，
两者分别作为目录挂载。Web 在前者持久登记 Workspace host 公钥与完整容器 ID，Control 启动时在后者原子更新
别名。Mac 的 [SSH 配置](../macos/home/.ssh/config) 通过 Include 读取别名并校验公钥。
Mac 客户端从 `~/.ssh/codespace-client/` 读取登录私钥和 Git 信任文件。

启动器只读挂载 SSH 主配置、至少一份 `~/.ssh/config.d/*.conf`、Host 信任文件、Devbox2 的跳板配置
及 Kerberos profile。缺少这些输入时启动器会报错。按 Mac 与跳板实际使用的 `IdentityFile` 在脚本中
补充对应的只读挂载。挂载源和符号链接的目标都需要对 Machine 可见。

[Home 装配](../macos/maintenance/home-links.sh) 将 Apple Heimdal 和 MIT Kerberos 的默认 FILE cache
设为当前 Mac 用户的 `~/.local/state/krb5/krb5_ccache`。启动器只读挂载整个目录，镜像用
`KRB5CCNAME` 指向其中的 FILE cache。Mac 签发或续票替换文件后，下一次 SSH 握手会直接读取新票据。

## SSH connections

隧道进程从配置为每台 Host 建立两条 SSH 连接，分别负责管理和固定 TCP 转发。注册完每条连接的
监听后才发布其控制 socket。连接断开时按同一配置重连，s6 分别监督 Web 和隧道进程。
Web 直接使用 `/tmp/codespace/` 下的原生 socket。

| Socket | 用途 |
| --- | --- |
| `<host>.mgmt.sock` | 管理 SSH master 的控制入口。Web 复用它执行远端命令。 |
| `<host>.podman.sock` | 管理连接转发的 Unix socket，目标为远端 `/run/podman/podman.sock`。 |
| `<host>.fwd.sock` | 数据 SSH master 的控制入口。Web 通过 OpenSSH 检查它，Mac 客户端连接已发布的 TCP 端口。 |

## Fixed endpoints

在每个 Project 或 Service 的 `hosts.<host>.ports` 声明端口。每条记录都写明容器端口
`target` 和固定的 Host 发布端口 `published`，监听地址 `host_ip` 默认为 `127.0.0.1`。
TCP 记录写明 `local` 时转发到该 Mac 端口，省略时仅在 Host 上发布。每个 Workspace
都要将容器的 SSH 22 和 T3 8040 转发到 Mac。配置校验 Mac 端口全局唯一，Host 发布端口
按 Host、协议和监听地址检查冲突。

例如 Mac 的 50010 可经 Control 中的 OpenSSH 到达 cpu1 的 127.0.0.1:31040，再由 Podman
转到容器的 8040。每台 Host 的数据 master 一次性注册全部 TCP
转发。远端容器停止时监听仍存在，重建后只要 Podman 发布
相同地址，后续连接就会到达新实例。请为该部署位置专用这些 Host 端口。
每个容器 TCP 端口最多声明一条 Mac 转发。

Dashboard 先读取 `GET /api/dashboard` 的配置布局，再分别请求 `GET /api/hosts/{host}`。
每次 Host 请求都读取当前的 Podman 清单。管理连接未就绪时返回离线。固定入口可用要求数据 master
在线且容器的实际发布匹配。读取清单或登记失败时返回错误。
长操作按 Host 更新进度，创建、删除和配对使用完整容器 ID。T3 签发凭据前后核对实例与真实的 Host 端口。普通删除保留持久数据。
Mac SSH 别名在 Control 启动时按配置写出，原生 SSH 严格检查受信 Host 登记的公钥。
Dashboard 额外核对登记的容器 ID 和已发布的 SSH 端口。

调整端口后替换 Control 并重建相应的 Workspace 或 Service，Podman 在创建容器时应用发布配置。

## Deployment

Mac 从 `~/workspace/codespace` 向 `task control:rebuild` 提供 `CODESPACE_WORKSPACE_KEY`。
该任务创建或启动 rootful Machine、拉取镜像，调用启动器并在 VM 内等待 Dashboard 首页响应。
仓库内已装配 csecret 时，可以在命令执行期间传入口令。

```bash
CODESPACE_WORKSPACE_KEY="$(tools/csecret/csecret.sh get codespace_workspace_key)" task control:rebuild
```

配置和凭据密文更新后，等新镜像发布再执行该任务。只调整认证挂载或复用已安装的镜像时，
向 `control/start-container.sh` 提供同一变量。可在仓库根本地构建镜像。

```bash
podman build -f control/Dockerfile --ignorefile control/Dockerfile.dockerignore -t localhost/control-runtime:dev .
```

使用 Kerberos 的 Mac 先执行 `macos/maintenance/home-links.sh` 装配配置，再用
`kinit` 签发票据。单独运行的续票程序若显式指定路径，也使用同一 FILE cache。


在容器运行时为 Mac 配好 localhost 转发后，从 Mac 访问 `http://127.0.0.1:8003/`。用一台运行的
Workspace 验证 `ssh space-…` 和 Dashboard 的 T3 配对。替换 Control 容器后检查固定端口、
SSH 别名是否恢复，并重新配对一次。

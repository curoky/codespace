# Control Plane Design

## Image and network

[发布 workflow](../.github/workflows/publish-control-container-image.yaml) 在默认分支的镜像输入变化、
定时或手动触发时构建 `ghcr.io/curoky/codespace:control` 的 amd64 和 arm64 镜像。
[公共构建](Dockerfile) 以 `control/` 为 context，由 [.dockerignore](.dockerignore) 放行程序输入。
Mac 在本地用 [Dockerfile.private](Dockerfile.private) 加入 `control/config.yaml` 和
`tools/csecret/secrets.json`。构建末尾以用户 `x` 创建 Web 应用，校验配置和已声明 Git provider 的必需凭据。
失败时重建任务在替换运行容器前结束。这两个文件以明文保存在私有镜像及其本地构建缓存中，私有镜像只在本机使用。

[启动器](start-container.sh) 在 Mac 的 rootful Podman Machine 中运行一个容器。Web 以用户 `x` 启动，
通过专用 bridge 在 Mac 的 IPv4 loopback 同号发布 Dashboard 和声明的固定入口。
[镜像内的端口清单](image/ports.py) 和远端部署读取同一份配置，每个 Mac 端口只发布一次。
容器根文件系统只读，SSH socket 和票据工作副本位于 tmpfs 的 `/tmp/codespace/`。

## Mounts and file access

Control 只写回 Mac 上的 `~/.ssh/codespace/known_hosts.d/` 和 `~/.ssh/codespace/workspaces/`，
两者分别作为目录挂载。Web 在前者持久登记 Workspace host 公钥与完整容器 ID，Control 启动时在后者原子更新
别名。Mac 的 [SSH 配置](../macos/home/.ssh/config) 通过 Include 读取别名并校验公钥。
Mac 客户端从 `~/.ssh/codespace-client/` 读取登录私钥和 Git 信任文件。

远端 Host 的认证输入由启动器显式只读挂载，包括 SSH 主配置、实际存在的 Include 片段与 Host 信任文件。
按 Mac 与跳板上实际使用的 `IdentityFile` 在脚本中补充对应的只读挂载。所有源路径都需要对 Machine 可见。

[Home 装配](../macos/maintenance/home-links.sh) 将 Apple Heimdal 和 MIT Kerberos 的默认 FILE cache
设为当前 Mac 用户的 `~/.local/state/krb5/krb5_ccache`。启动器创建并只读挂载这个专用目录。首次
签发或续票替换文件后，Control 在下一次 SSH 握手时读取新票据，各 Host 用自己的工作副本完成 GSSAPI 认证。

## Fixed endpoints

每个部署位置的 `hosts` 声明稳定的起始端口。模板 `endpoints` 将容器 TCP 端口映射到偏移。
Workspace 默认使用 `project_defaults.endpoints`，逐项目替换模板时也要列出 SSH 22 和 T3 8040。
Mac 默认使用起始端口加偏移，`local_ports` 可逐个 Host 覆盖。新入口默认在远端 Host 的
`127.0.0.1` 同号发布。`container.ports` 已声明的监听范围和固定 Host 端口优先，省略 `published` 时使用该入口的固定端口。其他独立发布（包括 UDP）保留其部署语义。
新增位置使用新端口段，已分配的起始端口和偏移保持稳定。配置校验 Mac 端口全局唯一，
远端固定发布端口按 Host、协议和监听地址检查冲突。

例如 Mac 的 50010 可经 Control 中的 OpenSSH 到达 cpu1 的 127.0.0.1:31040，再由 Podman
转到容器的 8040。每台 Host 一条 SSH master，同一批次注册 Podman Unix socket 和全部 TCP
转发。Host 断线后重连并重用同一计划。远端容器停止时监听仍存在，重建后只要 Podman 发布
相同地址，后续连接就会到达新实例。请为该部署位置专用这些 Host 端口。
每个固定入口对应一条 Host 发布，多条候选发布在加载配置时报错。

Dashboard 先读取 `GET /api/dashboard` 的配置布局，再分别请求 `GET /api/hosts/{host}`。
每次 Host 请求都读取当前的 Podman 清单。SSH 未连通时返回连接状态，读取清单或登记失败时返回错误。
长操作按 Host 更新进度，创建、删除和配对使用完整容器 ID。T3 签发凭据前后核对实例与真实的 Host 端口。普通删除保留持久数据。
Mac SSH 别名在 Control 启动时按配置写出，原生 SSH 严格检查受信 Host 登记的公钥。
Dashboard 额外核对登记的容器 ID 和已发布的 SSH 端口。

调整端口后替换 Control 并重建相应的 Workspace 或 Service，Podman 在创建容器时应用发布配置。

## Deployment

Mac 从 `~/workspace/codespace` 执行 `task control:rebuild`。该任务创建或启动 rootful Machine、拉取公共镜像，
按 Machine 所见 SSH 目录的 UID/GID 构建私有层，调用启动器并等待 Dashboard 首页响应。
修改镜像内配置或凭据后重新运行此任务。只调整认证挂载或离线重建已有私有镜像时，运行
`control/start-container.sh`。公共镜像可用 `podman build -t localhost/control-runtime:dev control` 本地构建。

使用 Kerberos 的 Mac 先执行 `macos/maintenance/home-links.sh` 装配配置，再用
`kinit` 签发票据。单独运行的续票程序若显式指定路径，也使用同一 FILE cache。


从目标 Mac 访问 `http://127.0.0.1:8003/`，用一台运行的 Workspace 验证 `ssh space-…` 和 Dashboard
的 T3 配对。替换 Control 容器后检查固定端口、SSH 别名是否恢复，并重新配对一次。

# Control Plane Design

## Image and network

[发布 workflow](../.github/workflows/publish-control-container-image.yaml) 在默认分支的镜像输入变化、
定时或手动触发时构建 `ghcr.io/curoky/codespace:control` 的 amd64 和 arm64 镜像。
[公共构建](Dockerfile) 以 `control/` 为 context，由 [.dockerignore](.dockerignore) 放行程序输入。
Mac 在本地用 [Dockerfile.private](Dockerfile.private) 加入 `control/config.yaml` 和
`tools/csecret/secrets.json`。构建末尾以用户 `x` 创建 Web 应用，校验配置和已声明 Git provider 的必需凭据。
失败时重建任务在替换运行容器前结束。这两个文件以明文保存在私有镜像及其本地构建缓存中，私有镜像只在本机使用。

[启动器](start-container.sh) 在 Mac 的 rootful Podman Machine 中运行一个容器。Web 以用户 `x` 启动，
通过专用 bridge 在 Mac 的 IPv4 loopback 同号发布 Dashboard、固定端口和动态池。
[镜像内的端口清单](image/ports.py) 与 Tunnel 读取同一份配置，池内固定端口只发布一次。
容器根文件系统只读，SSH socket 和票据工作副本位于 tmpfs 的 `/tmp/codespace/`。

## Mounts and file access

Control 只写回 Mac 上的 `~/.ssh/codespace/known_hosts.d/` 和 `~/.ssh/codespace/workspaces/`，
两者分别作为目录挂载。Web 在前者持久登记 Workspace host 公钥与完整容器 ID，Tunnel 在后者原子更新
别名。Mac 的 [SSH 配置](../macos/home/.ssh/config) 通过 Include 读取别名并校验公钥。
Mac 客户端从 `~/.ssh/codespace-client/` 读取登录私钥和 Git 信任文件。

远端 Host 的认证输入由启动器显式只读挂载，包括 SSH 主配置、实际存在的 Include 片段与 Host 信任文件。
按 Mac 与跳板上实际使用的 `IdentityFile` 在脚本中补充对应的只读挂载。所有源路径都需要对 Machine 可见。

[Home 装配](../macos/maintenance/home-links.sh) 将 Apple Heimdal 和 MIT Kerberos 的默认 FILE cache
设为当前 Mac 用户的 `~/.local/state/krb5/krb5_ccache`。启动器创建并只读挂载这个专用目录。首次
签发或续票替换文件后，Control 在下一次 SSH 握手时读取新票据，各 Host 用自己的工作副本完成 GSSAPI 认证。

## Tunnel lifecycle

每台 Host 有一条 OpenSSH master，同时承载 Host 命令、转至远端 `/run/podman/podman.sock` 的 Unix
socket 和 TCP 转发。Web 启动后每台 Host 立即进行首次扫描，每轮结束后等五秒再扫描。Dashboard 读取内存
快照。某台 Host 离线时，该 Host 的管理和转发一起中断。重连后从实际清单重建监听。

[Tunnel](src/control/tunnel/manager.py) 转发受管实例的已发布 TCP 端口、声明的 `tunnel_remote_ports`、
登记匹配的 Workspace SSH 和配对申请的端口。已发布端口使用 Host 实际绑定地址，其余使用当前容器 IP。
固定端口优先，动态选择排除所有固定端口。稳定的端点复用已有监听。断线后记住上次绑定的端口，
直到重连后重新绑定或确认端点已消失。实例消失或端点改变时先回收旧转发，
再绑定新目标。只有 SSH 监听成功且登记的 ID 匹配时，才向 Mac 写出别名。

创建 Workspace 从受信 Host 取得公钥、完成仓库初始化，再直接建立 SSH 路由。重建和删除先按旧 ID 停机，
同步回收监听再删除容器。T3 按同一实例确保 8040 转发，签发后再核对实例和端口。
容器替换会断开现有会话。持久登记保留，声明内的转发与别名自动重建，临时端口可再申请。

## Deployment

Mac 从 `~/workspace/codespace` 执行 `task control:rebuild`。该任务启动 Machine、拉取公共镜像，
按 Machine 所见 SSH 目录的 UID/GID 构建私有层，调用启动器并等待 Dashboard 首页响应。
修改镜像内配置或凭据后重新运行此任务。只调整认证挂载或离线重建已有私有镜像时，运行
`control/start-container.sh`。公共镜像可用 `podman build -t localhost/control-runtime:dev control` 本地构建。

首次使用新的 Kerberos 票据路径时，先执行 `macos/maintenance/home-links.sh` 装配配置，再用
`kinit` 签发票据。单独运行的续票程序若显式指定路径，也使用同一 FILE cache。

从目标 Mac 访问 `http://127.0.0.1:8003/`，用一台运行的 Workspace 验证 `ssh space-…` 和 Dashboard
的 T3 配对。替换 Control 容器后检查固定端口、SSH 别名是否恢复，并重新配对一次。新接管的已有 Workspace
可用 `POST /api/workspaces/{project}/{host}/enroll` 按原有公钥登记当前实例。

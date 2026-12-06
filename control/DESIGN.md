# Control Plane Design

修改 inventory、SSH 转发或应用连接凭据时读本设计。部署、删除和维护边界见
[控制面指南](AGENTS.md)；容器内协议见 [Workspace Agent](../remote/workspace/agent/AGENTS.md)。

## Inventory

[Web](src/control/web/app.py) 在启动、显式刷新和部署或删除结束（含失败）时向
[Inventory](src/control/inventory.py) 请求扫描；本机 HTTP readiness 不等待远端 discovery。
扫描请求共享一个 AnyIO 调度任务，繁忙期间合并为至多一轮待处理扫描。Host I/O 直接在带独立
并发限额的 worker 线程运行，不占普通 HTTP 工作的容量。断线检测不执行远端 I/O，跳过忙碌的 Host，
只重扫连接已断开或首次连接失败的 Host，不定时扫描健康 Host，也不在忙碌扫描后排队。
关闭时先拒绝新扫描、清除待处理请求并等待正在执行的 Host 调用，再关闭传输。

每个 Host 先发布容器 metadata，再依次发布 Host publication 转发、未 publish 的 Workspace SSH
转发和 image checks。已发布的应用端口不等待 Workspace SSH 或镜像检查。初次扫描尚未返回的 Host
显示 loading，查询失败发布错误而非空 inventory 或旧成功。Image freshness 只比较
Host 本地镜像，不查 registry 或另加 Web cache。Inventory 可按实际 metadata 刷新
[Workspace SSH route](src/control/workspaces/ssh.py)；route 存在不证明 bootstrap 已 ready。

## SSH & Port Forwarding

- [Transport](src/control/host/transport.py) 通过 [OpenSSH](src/control/host/ssh.py) 管理 Podman
  会话和转发归属，ProxyJump 由系统 SSH 配置拥有。[Access](src/control/access.py) 选择实际转发端点。
  运行中容器的所有 TCP publication（含 Workspace SSH）均经 Host SSH 转发到 Mac
  loopback，不判断 Host 是否可直连、不维护额外 allowlist。UDP 只显示，不转发。
- 对 application port 省略 published 时由 Podman 分配，实际映射只读 metadata，不回写
  配置。Workspace 的 `tunnel_remote_ports` 经容器 SSH 补充未 publish 的端口；Service 无容器
  SSH，部署时为缺少 publication 的 tunnel port 建立 loopback 随机 publication。
  已 publish 的端口优先，不重复转发，也不靠新配置补齐已部署的 publication。
- 初始 inventory、create/rebuild/apply 后的 inventory 刷新与按需访问建立 TCP 转发；
  本地 TCP 转发失败不阻断容器部署或 Agent bootstrap。Podman、Host
  命令、Agent socket 和 Host publication 复用一个 Host master。未 publish 的端口按
  Workspace 容器和 SSH 路由复用一个 Workspace master，经 Host master 代理，不同 Workspace
  不共用会话。每个 listener 独立 forward/cancel；最后一个 listener 回收后关闭 Workspace
  master，不关闭 Host master。终端与编辑器使用独立的持久 SSH route，不依赖控制面进程。
- Project 可用 `tunnel_local_ports` 将 `<published>@<host>` 映射到 Mac loopback 端口，
  不影响 `tunnel_remote_ports` 的继承。每个映射只能匹配该 Project 在该 Host 上的一个实际
  TCP publication；匹配的是 Host 端口而非容器 `target`。要跨重建保持地址，须在
  `container.ports` 中固定 `published`。映射有歧义或固定端口被占用时报错，不换号。
  其他转发仍从 `40000-40999` 随机分配，跳过所有已配置的固定端口。
- 同一进程内，同一 container ID、远端 endpoint 和 SSH options 重连保留本地端口；
  重连失败不释放 reservation。Host 各自持有会话和转发表；端口锁不跨 SSH I/O，只有新会话
  认证因 GSSAPI 跳板而串行。
- TCP 和 Agent Unix socket listener 均以 container ID 归属；remove/replacement 和成功 inventory
  清理不再运行的容器转发。
  Inventory、删除前的 Git 检查与 replacement 临界区互斥，inventory 失败不清理已有连接。
  Host master 更换时停止其旧 Workspace proxy，再按实际 inventory 重建；Agent 每次请求重新
  获取当前 master 的 socket 转发。关闭控制面释放全部转发。
  Web 显示实际地址与逐端口错误，单端口失败不隐藏 Host inventory。

## Desktop Connections

T3/Paseo 使用控制面返回的 Mac loopback 地址和实际本地端口，不使用 Host IP；控制面须
在连接期间运行。本地端口未固定时，重启或重建后须重新获取地址。两种凭据按需经本机同源
POST 返回、禁止缓存，不进入 dashboard、日志或持久配置，请求与 Workspace lifecycle 共用互斥。

- T3 Agent 调用原生 CLI 为已有 server 签发短期配对凭据，WebUI 组装 app link，不修改
  server 或客户端持久状态。Workspace spec 注入 `CODESPACE_SSH_ALIAS`，s6 启动入口从
  保存的环境导出 `T3CODE_ENVIRONMENT_LABEL`，不依赖 hostname。环境变化需 rebuild，
  启动入口变化须先更新 image。
- Paseo Agent 从 csecret 读取可重复使用的 daemon 密码，WebUI 生成原生 TCP Connection
  URI 供 App 手动导入，不启用 relay。更新 secret 后须按 Paseo 原生启动流程应用；
  读到新 secret 不代表运行中的 daemon 已更新。

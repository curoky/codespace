# Control Plane

## Scope

控制面只监听 macOS 本机 loopback，通过系统 OpenSSH 管理 Linux Host；只支持
single-process/single-worker，operation 不持久恢复或跨 worker 协调。
入口读 [control.py](control.py)，配置读 [config.py](config.py)
与 [示例](../../config.example.yaml)，使用项目 uv 环境。

## Key Contracts

- 不修改已加载配置，包括 frozen model 内嵌 collection；runtime 输入只进入最终 spec。
  [runtime/container.py](runtime/container.py) 是 podman-py 字段映射的唯一 owner。
- identity 统一从 Resource 派生，变化联动 names/labels/inventory/operation/API。写入先
  占用 operation；后台请求先同步 queue/校验再注册，删除错误仍向 HTTP 抛出，失败记录可查询。
- inventory 快照由控制面拥有，Web 只投影；读取 dashboard 不做远端查询，启动与显式刷新
  在后台执行，生命周期操作结束（含失败）也请求刷新；后台只检查本机已建立的 SSH
  进程，断线后请求刷新，不定时扫描健康 Host。同类请求合并为单个 worker 与至多一轮后续扫描；
  断线检测不在忙碌 worker 后持续排队，恢复失败按检测周期继续尝试。
  按 Host 逐步发布 metadata，再补齐 image checks/转发；未完成的 Host 显式 loading，
  查询失败不伪装成空 inventory 或保留旧成功。
  image freshness 只比较 Host 本地 image，不查 registry 或另加 Web cache。Podman DNS 是
  共享信任域，不代表隔离/ready；容忍 Service replacement 间隙。
- provider private key 只在 Workspace，控制面只接 public key；token 从 csecret 进入
  本机内存，缺失直接失败，不降级明文，不进入 Web/日志。更新 token 后重启控制面。
- Workspace SSH publication 只绑定 Host loopback；其他非 loopback publication 须显式
  配置认证/网络边界。Host socket 只授予 maintenance owner。
- 应用端口省略 published 时由 Podman 分配；实际映射只读 Podman metadata，重建后可变。
  配置不回写分配结果，Web 不以 desired port 或 SSH alias 推测可访问地址。
- 所有受管容器运行中的 TCP publication（含 Workspace SSH）统一通过 Host SSH 转发到
  macOS loopback，不判断 Host 可直连性，已 publish 的端口无需额外 allowlist；ProxyJump 由
  OpenSSH 配置拥有。Host publication 复用 Podman 所属 master，以 forward/cancel 单独管理
  listener，不为每个端口重复认证，也不因单个容器释放转发而关闭 Host 连接。
  tunnel_ports 继续补充未 publish 的 Workspace 端口，经容器 SSH 转发；
  Service 无容器 SSH，tunnel_ports 继续补 loopback 随机 publication。已 publish 的端口优先
  经 Host SSH，重叠声明不重复转发，配置不补齐或改写已部署 publication。
  启动后的后台 inventory、create/rebuild/apply 与 inventory 刷新自动建立转发；远端 discovery
  不阻塞本地 HTTP readiness，关闭时先等待后台线程结束再释放连接。本地端口仅在 40000–40099 内动态
  分配，跳过占用并对本地绑定冲突换端口重试，耗尽直接报错；Web 显示实际地址与逐端口错误，
  单个失败不隐藏 Host inventory。UDP 只显示 publication，不转发。
  转发以 container ID 归属，remove/replacement 和成功 inventory 清理不再运行的连接；
  inventory 与替换临界区互斥，inventory 失败不清理已有连接；关闭控制面释放全部转发。
  同一控制面进程内，同一 container ID、远端 endpoint 与 SSH options 重连保留本地端口；
  重连失败保留端口 reservation，占用冲突直接报错，不静默换端口。Host master 更换时
  一并停止其旧 Workspace proxy，再按 inventory 重建；端口不跨控制面重启持久化。
- T3 配对与 Paseo Connection URI 均使用控制面返回的 127.0.0.1 与本地 tunnel 端口，
  不读取 Host IP；使用期间须保持控制面运行，重启控制面或重建容器后须重新获取连接地址。
  T3 点击配对后由 Workspace Agent 调用原生 CLI 签发短期凭据，WebUI 组装 app link 配对已有 server；
  凭据不进 dashboard、日志或持久配置，响应禁止缓存；配对写操作与 Workspace lifecycle 共用互斥。
  最终 Workspace spec 以 CODESPACE_SSH_ALIAS 注入 SSH alias，不依赖容器 hostname；
  T3 启动入口从 s6 保存环境读取它并导出 T3CODE_ENVIRONMENT_LABEL。
  环境变更需 rebuild，启动入口变更须先更新 image；
  不在配对时修改 server 或客户端持久状态。
- Paseo Agent 按需从 csecret 读取 daemon 密码，
  WebUI 生成原生 TCP Connection URI 供 App 手动导入，不启用 relay。密码可重复使用，
  不进 dashboard、日志或持久配置；接口仅接受本机同源 POST，禁止缓存，并共用 Workspace 互斥。
  更新 secret 后须按 Paseo 原生启动流程应用，读取新 secret 不代表运行中的 daemon 已更新。

## Lifecycle & Side Effects

- Workspace create 拒绝已有实例；provider 注册完全部 repository 后放行 Agent checkout，
  ready 后才发布 SSH route。rebuild 先 pull/准备，再替换容器并复用 data、重新注册 key；
  source/encryption 变化要求 delete/create，失败不恢复旧容器。
- 删除检查全部已部署 checkout 的 Git 状态，不为检查启动停止实例。先解析全部 credential，
  再尽力撤销 deploy key；撤销失败仍可删除，因为唯一 private key 随容器销毁。
  Workspace remove 要求容器存在，Service remove 允许未部署；普通 remove 保留 data。
- maintenance 默认 dry-run，plan/apply 共用决策；全部 Host discovery 成功并输出计划后，
  显式 apply 才改资源。初次 SSH 握手串行以避免共享 GSSAPI 冲突；prune 只处理能证明
  受管且不再 active 的对象。discovery 也可能初始化 data root，不视为完全无写入。
- SSH route 由控制面维护，inventory 也可刷新；resource sync 会替换旧 payload，按实际
  pull digest 决策，payload/marker 同次发布。secret sync 会替换声明的 Host secret。

## Entry Points & Validation

[resources.py](resources.py)/[operations.py](operations.py) 拥有 identity、错误和互斥；
[workspaces](workspaces/)/[services.py](services.py) 拥有生命周期；[runtime](runtime/) 只提供
传输与容器能力；[web](web/) 只做接口投影；[maintenance](maintenance/) 拥有跨 Host 维护。

按影响选择 [tests](../../tests/)；schema/spec 联动示例与 runtime 映射，API 联动 client/
dashboard，Agent 协议联动 [服务端](../../platform/container/workspace/agent/AGENTS.md) 与双方
真实 socket/executable 验证。本地类型检查使用原生增量缓存，CI 保持无缓存检查；
维护 Task 参数放在 `--` 后。

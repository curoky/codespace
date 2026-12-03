# Control Plane

## Scope

从 Mac 管理声明的 Linux Host，负责 Workspace/Service 实例、实际 inventory、访问入口
与 Host maintenance，不装配 Mac Home 或构建镜像。使用项目 uv 环境，启动入口见
[cli.py](src/control/cli.py) 和 [Taskfile](../Taskfile.yaml)，部署声明见 [schema](src/control/config.py) 与
[示例](config.example.yaml)。

HTTP 只监听本机 loopback，只支持 single-process/single-worker。Operation、inventory
与本机转发属于当前进程，不持久恢复，也不跨 worker 或 Mac 协调。

## Key Contracts

- [Config](src/control/config.py) 解析部署 spec，不修改已加载配置，包括 frozen model 的内嵌 collection。
  Host 的运行期输入只进入最终 spec；底层不读应用配置，
  [host/container.py](src/control/host/container.py) 独占 podman-py 字段映射。
- [Resource](src/control/resources.py) 统一派生 identity；变更联动 names/labels/inventory/operation/API。
  写操作先占用 operation，后台请求先同步校验与 queue 再注册；删除错误向 HTTP 抛出，
  失败记录仍可查询。
- 控制面拥有 inventory，Web 只投影；dashboard 读取不做远端查询，故障不伪装成空列表或
  旧成功。Host discovery 不阻塞本地 HTTP readiness。
- provider deploy private key 留在 Workspace，控制面只接 public key。启动时
  [credentials.py](src/control/credentials.py) 通过 macOS 装配的 `~/.local/bin/csecret` 读取 provider token 到本机内存；缺失立即
  失败，不降级明文，不进 Web/日志。更新 token 后重启控制面。
- Workspace SSH publication 只绑定 Host loopback，其他非 loopback publication 须显式
  配置认证和网络边界。容器内的 Host socket 访问仅授予 maintenance owner。应用连接地址
  取自实际 publication 和本机转发，不以 desired port、Host IP 或 SSH alias 推测；
  跨容器 DNS 使用 Host 预建且启用 DNS 的命名网络，通过 `container.networks` 引用；
  控制面不创建网络。Podman DNS 是共享信任域，不代表隔离或 ready。
- [DESIGN.md](DESIGN.md) 拥有 inventory、SSH 转发、T3/Paseo 的细节；修改 discovery、
  publication、连接状态或配对时先读。Agent wire protocol 联动
  [Workspace Agent](../remote/workspace/agent/AGENTS.md)。

## Lifecycle & Side Effects

- Workspace create 不覆盖已有实例。provider 注册完全部 repository 后放行 Agent checkout；
  bootstrap 等待 ready 再写 SSH route。Rebuild 在替换前 pull/准备，复用 data、重新注册
  key；source/encryption 变化要求 delete/create，失败不恢复旧容器。Service apply 替换
  同名实例，不走 Agent bootstrap，消费者容忍 replacement 间隙。
- WebUI 删除确认前查询全部已部署 checkout 的 Git 状态；不为检查启动停止的实例。
  检查只提供提示，不是 DELETE API 的数据保护门禁。删除先解析全部 credential，再尽力
  撤销 deploy key；撤销失败仍可删除，因为唯一 private key 随容器销毁。
  Workspace remove 要求容器存在，Service remove 允许未部署；普通 remove 保留实例数据。
- maintenance 默认 dry-run，plan/apply 共用决策；全部 Host discovery 成功并输出计划后，
  显式 apply 才变更目标资源。初次 SSH 握手串行以避免共享 GSSAPI 冲突；prune 只处理
  能证明受管且不再 active 的对象。Discovery 也可能初始化 data root，不保证无写入。
- Toolpack sync 按实际 pull digest 决定是否替换旧 payload，payload 与 marker 同次
  写入；secret sync 可替换声明的 Host secret。跨 Host/资源操作不构成整套事务。

## Entry Points & Validation

[ControlPlane](src/control/plane.py) 编排资源操作；[workspaces](src/control/workspaces/) 封装 Workspace 协议和
bootstrap，[services.py](src/control/services.py) 定义 Service spec 与 inventory。读写底层见
[host](src/control/host/)，操作互斥见 [operations.py](src/control/operations.py)，接口见 [web](src/control/web/)，
跨 Host 维护见 [maintenance](src/control/maintenance/)。

按影响选择 [tests](tests/)；schema/spec 联动示例与 runtime 映射，API 联动 client/
dashboard，Agent 协议验证双方真实 socket/executable。本地类型检查使用原生增量缓存，
CI 保持无缓存检查；维护 Task 参数放在 `--` 后。

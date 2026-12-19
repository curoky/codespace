# Control Plane

## Scope

从 Mac 管理 Linux Host 上的 Workspace 与 Service。运行入口是 [Taskfile](../Taskfile.yaml)
的 `serve`，部署输入见 [schema](src/control/config.py) 与 [示例](config.example.yaml)。
HTTP 只监听 loopback；operation、inventory 和转发属于单进程，不持久恢复，也不跨 worker 或 Mac 协调。

## Key Contracts

- [Config](src/control/config.py) 将声明合并为部署 spec，不修改已加载数据；Host 输入只进入最终 spec。
  只读取本次 checkout 的 `control/config.yaml`，路径不依赖 cwd 或 Home，不调用解密脚本。
  明文不入 Git；启动前用 csecret 和 Workspace key 从同目录 `config.yaml.gpg` 解密，
  修改后重启，保存到 Git 前重新加密。
  [Resource](src/control/resources.py) 统一派生容器名、标签与 operation/API identity。
- [Operations](src/control/operations.py) 按资源互斥。后台工作先校验、占位；删除错误传回 HTTP，
  失败记录可查。Web 只投影最新 inventory，不实时查 Host 或把故障显示为空。
- 启动直接从本次 checkout 的 `tools/csecret/secrets.json` 读取 provider token，不依赖 csecret CLI；
  明文不入 Git，token 不进 Web 或日志，缺失或无效即失败，更新后须重启。Workspace deploy private key 不离开容器。
- Workspace 的 Host publication 仅用于 T3 Code `8040/tcp`。Workspace SSH、Agent 和公钥 HTTP
  服务经 Host SSH 连接 Podman inspect 返回的容器 IP。容器 loopback 上的应用端口经
  Workspace SSH 转发。应用地址取实际 publication 和转发。容器间按名称访问需共享开启 DNS 的 Podman 网络，
  可用默认 bridge 或预建命名网络；控制面不代建网络，也不把 DNS 可用视作隔离或服务 ready。
- 控制面负责 placement、挂载和凭据，镜像负责进程与内部依赖。Host rootful Podman socket
  只授予 [Image Maintenance](../remote/support/image-maintenance/rootfs/etc/supercronic/crontab)，
  不作为通用挂载。

## Lifecycle & Side Effects

- Workspace create 不覆盖实例；Agent 等待 provider 授权时，Control 从 rclone 读取 deploy 公钥，
  注册完成后放行 checkout。Agent ready 后从 rclone 读取 SSH host 公钥，登记后写 route。
  Rebuild 复用数据挂载，重新登记 host 公钥和 provider key；
  source（不含 checkout `args`）或加密模式变化需 delete/create。
  Service 在每台 Host 上每个名称只有一个实例，apply 替换同名实例，不走 Agent。
  两种替换均先校验依赖并准备镜像和目录，不回滚旧容器。
- 删除前的 Git 检查仅为 WebUI 提示，不启动容器，也不是 API 门禁。Workspace 删除先解析
  凭据，再尽力撤销 deploy key。Workspace remove 要求容器存在，Service remove 允许未部署；
  普通 remove 保留数据，只有显式 purge 才删除数据。
- [Maintenance](src/control/maintenance/) 默认 dry-run，先发现全部目标并输出计划，显式 apply 才执行；
  discovery 可能初始化 data root。Prune 只动可证实受管且不再 active 的对象。
  Toolpack sync 按实际 pull digest 更新 payload 与 marker。`task secrets:sync` 在有 Workspace
  声明挂载 `codespace_workspace_key` 时，从本次 checkout 的 `tools/csecret/secrets.json` 读取该值；
  其他待同步的 Host secret 仍在部署配置中声明。替换同名 Host secret 时先删再建。
  跨 Host 操作不构成事务。

## Architecture

- [Runtime](src/control/runtime.py) 只装配组件；[HTTP API](src/control/web/api.py) 负责输入、后台调度和输出。
  [Workspace](src/control/workspaces/lifecycle.py) 与 [Service](src/control/services.py) 各自编排部署和删除，
  通过进度回调报告步骤，不写 operation store。
- [Inventory](src/control/inventory.py) 拥有扫描与快照；[Access](src/control/access.py) 负责从实际容器获取
  转发端点与 T3 配对凭据。两者与生命周期共用 Host 临界区，修改这些链路先读
  [DESIGN.md](DESIGN.md)。
- [Host](src/control/host/) 封装 OpenSSH、Podman 和远端文件操作；[容器规格](src/control/host/spec.py)
  不依赖 Podman SDK，只有 [容器适配器](src/control/host/container.py) 将规格映射为 Podman 参数。

## Validation

运行 `uv run --project control --locked pytest control/tests`。改 wire protocol 联动
[Workspace Agent](../remote/workspace/agent/AGENTS.md)，用真实 HTTP 连接和 executable 验证。
部署 schema 变化同步示例与 Podman 映射，API 变化联动 [Web](src/control/web/)。

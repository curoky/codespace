---
name: doctor-workspace
description: 对当前 Workspace 容器做无症状、只读优先的系统环境体检。用户要求 doctor、全面检查开发环境或诊断系统是否存在问题，即使没有故障描述也直接检查；不用于 macOS 或远端 Host 体检。
---

# Workspace Doctor

无需用户提供症状，先做覆盖各类环境问题的低开销检查，再针对证据深入。诊断对象是当前
Workspace，不是当前 repository 的代码质量，也不是承载它的 Host。WSL 继承环境可检查，
但须按实际 boot、挂载和服务合同判断，不套用受管 Workspace 的启动预期。

要从 Codespace checkout 构建并验收候选镜像，用仓库级 `$test-workspace`；它可以在测试
容器内复用本 skill 的只读探针，但整套 s6 启动、功能与停机验收仍由镜像测试负责。

## Boundaries

- 默认只诊断，不安装/升级系统工具或 runtime，不修复、重启服务、修改配置/权限或清理
  数据；不调用被诊断项目的 build/test、启动脚本或安装 hooks。helper 依赖只安装到下节
  的临时 uv 环境；修复建议不是执行授权。
- 不读取 `csecret`、runtime secret、私钥、token 或 auth 文件内容，不完整输出 `env`、
  process arguments、container inspect 或日志。只取必要字段，日志片段先脱敏。
- 不提权、不 SSH 到 Host，不查询或操作 Host Podman。只查询当前用户可见的状态；
  权限不足、工具缺失或探测超时要记录，不因此中止其他检查。
- 检查应有界：网络和可能阻塞的命令设置超时，日志与目录扫描限定范围，不全盘遍历、
  扫描网段、跑 benchmark、下载模型/镜像或创建测试容器。
- 纯查询也可能初始化 cache/storage。未知 CLI 先确认查询的副作用；除准备 helper 的原生
  uv cache 外，默认不执行可能写入持久数据的探测。临时依赖环境不代表授权写入被检查的
  目录；确需写探测时另取得同意，限定自建目录并等待任务结束后清理。

## Baseline

体检分为两层，报告也分别呈现，不能只检查通用 Linux 指标而跳过镜像定制环境：

- **System**：系统身份、资源压力、容器限制、磁盘/inode、文件系统权限与基础网络。
- **Image**：当前镜像安装的软件、实际入口与 binding、profile/环境变量、s6 graph/状态/
  日志、本地端点及可选 payload。安装目录与 metadata 表达 actual state；仓库当前配方
  只能用于比较，不能补齐旧镜像的预期。未执行版本查询或加载测试就不宣称软件功能通过。

默认先运行一次快速基线，直接据此汇总；只补查异常或明确缺失的证据，不把覆盖表当作
需要逐项重新执行的命令清单。使用当前 skill 的真实
路径；镜像中的 canonical source 为 `$HOME/.codex/skills/doctor-workspace`：

```bash
bash "$HOME/.codex/skills/doctor-workspace/scripts/run.sh"
# 无外网：依赖也只使用已有 uv cache；cache 不完整会明确失败。
bash "$HOME/.codex/skills/doctor-workspace/scripts/run.sh" --offline
# 只有确需完整安装入口与 PATH 时才使用。
bash "$HOME/.codex/skills/doctor-workspace/scripts/run.sh" --details
```

[run.sh](scripts/run.sh) 按 [pyproject.toml](scripts/pyproject.toml) 与
[uv.lock](scripts/uv.lock) 在自建临时目录创建 uv 环境，不在镜像预装，不写入 skill 目录、
默认 Python 或全局 CLI。准备依赖可访问 package registry，并使用原生 uv cache；固定
绑定镜像默认 Python，不下载 runtime。一次准备后运行快速入口，失败或退出后
清理临时环境；不在清理前遗留运行中的子任务。

[baseline.py](scripts/workspace_doctor/baseline.py) 用固定并发数执行快照、日志、工具版本、
profile 对照、路由/listener、DNS/HTTPS、本地健康与 Toolpack/GPU 检查。版本只保留版本
token，HTTP 不回显 body/headers，DNS 使用限时子进程；不引入新常驻工具或额外依赖。
每个 probe 带状态与 `duration_ms`，整体带 `elapsed_seconds`；单项失败不掩盖其他结果。
默认将正常安装清单换成计数，保留断链、权限、缺失、日志采样/截断与全部检查状态。
Rust 的快速版本项是已安装 toolchain metadata，不代表 compiler 或项目 override 已验证。
外网 probe 最多两个已知公共源，`--offline` 不执行它们；本地健康从实际 service
definition 或固定 Unix socket 合同确定，不探测任意端口或发送凭据。

[snapshot.py](scripts/workspace_doctor/snapshot.py) 输出 `system` 与 `image`，只采集事实，
不执行版本命令、加载 profile、联网或写文件。资源/进程由 psutil 采集，挂载与 s6 使用
镜像原生查询工具，依赖声明与版本以 helper project/lock 为准。采集状态 `ok`
不是健康结论；`absent`、`not_on_path` 等仍须结合必需/可选能力判断。安装 inventory
只检查入口和断链，不证明完整 payload 或 runtime binding 正常；按实际 manager metadata
与 launcher 深入，不遍历整个 SDK/store。

[summarize_logs.py](scripts/workspace_doctor/summarize_logs.py) 默认读每个 s6 log 的最后 200 行，最多 256 KiB；
可指定 `s6.<service>.log` 路径和 `--lines`（最多 1000）。只输出级别、已知异常签名计数
及白名单 provider，不回显原始消息/嵌套 error。JSON 日志按真实 `level` 判定，不把 metrics
中名为 `error` 的字段当成报错。摘要有采样/截断边界，不能据此断言没有其他异常；需要
详情时只针对异常字段另做脱敏读取，不能把整个日志或 key 文本回显。
无显式级别的文本日志记为 `unclassified`，已知异常签名仍单独计数，不凭关键词推断级别。

先确认 `id`、`uname`、`/etc/os-release`、PID 1、时间、当前目录，以及 HOME、workspace
和 Toolpack 的实际位置。记录检查时间、容器/WSL 身份与当前权限边界，不收集机器唯一标识。

快速入口已记录调用环境的工具 resolution 与相关变量，并在独立 `bash --noprofile --norc`
中加载 `/etc/profile.d/app.sh`，仅返回变化的变量名，不改变调用方环境。子 Shell 仍继承环境，profile
不会重排已有 PATH，因此不能把该结果当作隔离后的默认环境；默认入口按 profile 的实际
声明核对，当前项目显式声明的 runtime 覆盖单独判断。缺 profile 本身是证据，不能用
临时 PATH 修补后报正常。
正常 resolution/版本结果不重复查询；缺工具、profile 变化或疑似 binding 异常时才深入。
工具先检查 resolution、symlink target 和 executable，再做已确认不会触发下载的版本查询。
默认版本与布局以已部署 profile、manager metadata 和文件为准，不另维护版本清单，
也不把“不是最新版本”当作故障。

对以下领域给出结论或明确的未检查原因；快速数据已覆盖的部分不重复执行。
深度验证只用于异常、用户明确要求或无法由基线判断的必需能力：

| Domain | 检查与判定依据 |
| --- | --- |
| CPU & Memory | `uptime`、`free -h`、`/proc/pressure/`；通过 `/proc/self/cgroup` 与 mount 信息定位可见 cgroup，读取 CPU/memory/pids 的 limit、current 与 events。容器限制优先于 Host 总量；重复采样区分持续压力与瞬时峰值，累计 OOM counter 不能证明当前仍在 OOM。 |
| Storage & Mounts | 对 HOME、workspace、`/tmp`、`/var/log`、`/dev/shm` 用 `df -hT`、`df -i`、`findmnt -T` 检查容量、inode、实际 filesystem 与读写属性；路径存在不等于预期挂载已就绪。受管 workspace 应核对 gocryptfs 状态；没有独立 HOME mount 不自动报错。只对异常目录做有界大小检查。 |
| Permissions | 用 `stat`、`namei -l` 和当前用户的 `test -r/-w/-x` 检查 HOME、workspace、临时目录、工具入口和 service socket 的 owner/mode/可访问性。系统与只读 Toolpack 内容不要求用户可写；不递归 chown。权限位检查不证明实际写入成功，未做写探测时明确说明。 |
| Shell & Toolchains | 对照 profile 检查 PATH、JAVA_HOME、RUSTUP_HOME 等相关非敏感变量以及 Python/uv、Node.js、Java、Rust、Go、Nix GCC 的真实入口与版本。区分未加载 profile、项目覆盖、断链、缺 payload 与固定 CLI runtime binding；Rust 查询禁止自动安装 toolchain。LLVM 来自可选 Toolpack，单个 `--version` 不能证明 C/C++ sysroot/linker 可用。 |
| s6 & Processes | 用 `ls /run/service`、`s6-svstat` 查看已装配 longrun 的 up/down、运行时长与 readiness；通过可读的运行期 s6 database/definition 判断 oneshot、依赖与期望状态。不能只看 PID 存在；重复观察疑似 restart loop，关联最近的有限日志。归档/未启用服务不是故障，one-shot 不出现在 service 目录也不是缺失。 |
| Network & TLS | 检查 interface、route、resolver、`/etc/hosts` 的相关条目和监听 socket，不探测未知服务。默认对 1~2 个公共软件源（如 `pypi.org`、`github.com`）做限时 DNS 与 HTTPS 请求，不发送凭据、不上传诊断数据；用户要求离线则跳过外网。区分 DNS、连接、TLS、代理与 HTTP 状态，不能用 `ping`、单个站点失败或 HTTP 401/403 推断整个网络故障。 |
| Local Endpoints | 从可读的当前配置与 service definition 确定 SSH、Workspace Agent、Podman 等实际启用的本地入口，核对 listener/socket 与 readiness。仅在 endpoint 明确且协议探测无副作用时做健康查询，不猜测端口或调用会启动工作负载的 API；绑定地址与配置冲突才报异常。 |
| Optional Payloads | 根据当前挂载、设备和已启用配置决定是否检查 Toolpack、CUDA/GPU、FUSE 与 secret mount；无声明/无设备时记为不适用，不报缺软件。已配置但缺 mount/device 是异常；凭据只核对必要路径的存在与访问性，不读取内容。GPU 查询不加载模型或运行计算任务。 |

## Focused Diagnosis

默认一轮基线后交付结论和验证边界，不因有 WARN 就自动追完所有根因。先区分正在失效的
必需能力、历史记录与未启用的可选能力；只有明确影响当前使用的异常才立即深入。
需要更完整的根因分析时，优先沿依赖链定位。例如 workspace 未挂载可能同时导致
Agent 和依赖服务失败；磁盘耗尽可能同时导致日志、socket 与 CLI 失败。不要把同一根因
造成的多个症状当成独立故障，也不要因一个组件正常而省略其他领域。

如果有两个以上复杂且相互独立的异常，且工具支持并已允许 delegation，可最多启动两个
agent 并行深入：按 System/Image 或具体异常分工，各自只补查负责范围。主 agent 将同一份
基线结果、异常和安全边界交给它们；不重复运行 helper、创建 uv 环境或做整套 baseline。
子 agent 返回证据、结论、置信度与未验证项，主 agent 合并共因并汇总。普通基线不默认
启动多个 agent；创建/传递上下文的开销通常高于这些原生命令。

- s6 的状态与日志查询见 [manage-services](../manage-services/SKILL.md)，这里只使用其
  只读查询，不执行启停操作。服务预期来自 actual graph/config，不从维护仓库当前声明
  推断已部署状态；仓库不可用也应能完成体检。
- `s6-svstat -o up,ready` 的 `false true` 表示已停止、可启动，不是运行就绪。没有
  `notification-fd` 的 service 不支持 readiness 通知，不能因 `ready=false` 判定失败。
  status 的权限不足记为 `UNKNOWN`，权限处理见下节。
- `/opt/podman/bin/podman` 是 Workspace 内用户级 rootless Podman 入口。先核对入口、
  本地 socket、服务状态与 connection target，确认未指向 Host 后才发只读 API 查询；
  不直接跑可能初始化 storage 的 local `podman info`，不拉取、创建或 prune。
- Toolpack 的可选链接允许悬空；只有当前启用能力明确需要该 payload 时才报告故障。
  LLVM 未做真实编译/链接就标明验证边界，不为证明可用而自行运行 build 或安装 sysroot。
- 排查 Chromium 时，在子 Shell 加载 `/etc/profile.d/app.sh`，核对
  `command -v chromium Xvfb xvfb-run`、`CHROME_PATH` 的可执行性和
  `timeout 10 "$CHROME_PATH" --version`。检查 `/etc/fonts/conf.d/99-reject-type1.conf` 与
  `/usr/local/share/fonts/truetype/DejaVuSerif.ttf` 是否可读。实际浏览器启动和字体渲染由
  Xvfb 下的项目测试或镜像验收确认。
- 疑似代理或 TLS 问题只核对相关配置和脱敏后的 proxy host/port；不关闭证书校验、
  绕过代理/访问控制或自动修改系统时间。kernel log 无权限就记录限制，不提权获取。
- 快速版本与健康查询不验证真实 LLM 授权、所有 CLI 功能、LLVM 编译链接或 GPU 工作负载，
  明确保留边界。

## s6 Read Access

Workspace 的 `rc.init` 在 `s6-rc-init` 完成后、启动 bundle 前，用原生
[s6-svperms](https://skarnet.org/software/s6/s6-svperms.html) 仅授权固定用户组 `5230`
读状态，保留原有控制权限。旧镜像或不同启动入口未必已授权；权限不足仍记为
`UNKNOWN`，不是服务故障。管理员可对当前 supervision tree 显式应用：

```bash
sudo /usr/local/bin/s6-svperms -g :5230 /run/service/*
s6-svstat -o up,ready /run/service/podman
```

这会修改当前容器权限，不属于默认 doctor；只有用户明确要求应用时才执行。不要使用
`-G`（同时开放控制）、递归 chmod/chown、公开 event 订阅或把用户加入 root 组。授权
不重启服务，且只作用于当前 supervision tree；启动授权属于 Workspace 的 `rc.init`，
不在 skill 查询时自动补权限，也不推广到 Service image 或 WSL boot。

## Report

先报告需要处理的问题，附最短的证据、影响、根因判断的置信度与建议的下一步；再用简短
覆盖表汇总体检领域。区分以下状态，不把未验证的能力算作通过：

- `FAIL`：有证据的必需能力失效或已启用配置不满足。
- `WARN`：可用但有风险或持续压力，注明判断口径，不用任意阈值宣称故障。
- `PASS`：在已说明的检查范围内通过。
- `SKIP`：不适用、未启用或用户排除。
- `UNKNOWN`：权限、工具、超时或预期信息不足，无法判断。

没有发现问题时写“本次检查范围内未发现异常”，同时说明未验证项和关键限制；不能宣称
系统绝对健康。诊断结束不自动转入修复。

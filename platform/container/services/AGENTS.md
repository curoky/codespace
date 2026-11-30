# Service Images

## Scope

提供 Host singleton daemon image；placement/mount/secret/device/publication/tunnel 属于
控制面，leaf 只拥有内部 runtime。

## Key Contracts

- [s6](s6/) 提供固定用户 `x`、init/日志/cron；上游无完整 aarch64-linux s6 stack，当前
  runtime/consumer 只发布 linux/amd64。Debian leaf 可继承 base，异构 leaf 只搬运
  `/usr/local`/skel/definition 并在自身 filesystem 编译 graph。
- leaf 不引入 Workspace SSH/deploy key/Agent/home profile/rootless Podman；专属 policy
  留在各自 rootfs，shared base 不增加 leaf policy。用户服务显式设置 HOME/cache。
- Service 的 [rc.init](s6/rootfs/etc/s6/skel/rc.init) 覆盖 Workspace 同名入口，
  不继承 Workspace 的 supervision 只读授权；其余 shutdown/runlevel skel 保持共享。
- [support](support/) 是唯一拥有 Host rootful Podman socket maintenance 职责的 leaf，
  不将 mount/权限推广给其他 Service。

### Leaf Build Constraints

- [Chatbox](chatbox/) revision/pnpm/renderer/patch 作为构建单元；patch 用 `--fuzz=0`，
  避免上游变化被模糊套用，配置测试见 [test_chatbox.py](../../../tests/test_chatbox.py)。
- [SGLang](sglang/) source/PyTorch/kernel/deep-gemm/toolkit/JIT 必须同一 CUDA stack，
  删除 resolver 带入的错误 major 并保留 import/compile smoke check。
- [vLLM](vllm/) revision/distribution/Python/PyTorch CUDA index 同步，安装后检查实际 import version。

### Validation

image 行为变化构建受影响 leaf；共享 s6/Workspace install-s6/skel/日志/cron 变化构建全部
直接或间接 consumer。Chatbox 变化运行对应测试，具体构建输入以 Dockerfile 为准。

## Main Flows

构建先准备 shared s6，再装配 leaf 的 rootfs 并编译静态 graph；发布入口见
[workflow](../../../.github/workflows/publish-services.yaml)。控制面根据配置部署 Service，
容器内 s6 启动 leaf 的 daemon/定时任务，服务运行不管理自身 placement 或 Host 挂载。

## Architecture

| 路径 / 入口 | 职责与阅读时机 |
| --- | --- |
| [s6](s6/) | Service init、用户、日志和 cron；复用 Workspace shutdown/runlevel skel 与 install-s6，变更需覆盖 consumer |
| [ASR](asr/AGENTS.md) | Scheduler/Models/Client；算法、模型部署和回归分别由该模块及下层文档拥有 |
| [support](support/) | 通过 Host socket 定时拉取和清理镜像；修改 Host maintenance 行为时读其脚本与 crontab |

其余 leaf 由各自 Dockerfile/rootfs 拥有依赖与 daemon，变更时遵循上文的构建约束。

## External Interactions & Side Effects

- **Build**：读取 shared s6 与 leaf 配方，从声明的 registry/软件源下载，写 image/cache；
  发布工作流上传 registry。leaf 的运行期输入由控制面注入，构建不等于部署。
- **Runtime**：s6 与 daemon 写容器日志、cache 和声明的数据挂载；服务监听及上游访问
  由 leaf 配置决定。ASR 的音频上传、权重下载及结果发布见其专属指南。
- **Host Maintenance**：[pull-images](support/rootfs/opt/support/pull-images.sh) 经挂载的
  Podman socket 请求 Host 拉取声明镜像；[prune-images](support/rootfs/opt/support/prune-images.sh)
  请求清理 Host 的 dangling images。触发时机由 [crontab](support/rootfs/etc/supercronic/crontab)
  拥有，影响 Host image store，不限于 support 容器的 filesystem。
- **Failure State**：support 任务尽力执行并记录错误，不回滚已完成的拉取或清理；脚本
  退出成功不能证明所有操作成功。其他 leaf 的就绪和失败语义由各自 daemon/指南拥有。

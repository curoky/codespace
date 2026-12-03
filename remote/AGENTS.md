# Remote

## Scope

这里维护运行于 Linux Host 的镜像及其共享 runtime。按开发活动区分以下入口：

- **主力开发**：[Workspace](workspace/AGENTS.md) 提供交互式开发、共享 Home 基线、Agent 和可选 Toolpack。
- **协同支撑**：[image-maintenance](support/image-maintenance/) 执行 Host 镜像维护；
  [credential-share](support/credential-share/) 提供凭据挂载。它们不属于 Workspace，也不承担控制面职责。
- **独立应用**：[Transcription](applications/transcription/AGENTS.md)、模型推理和 Chatbox
  各自封装运行环境与启动方式。
- **计算镜像**：[Compute](compute/AGENTS.md) 独立发布计算栈，不受控制面管理；
  应用是否使用它们以各自配方为准。

协同支撑和独立应用共用 `Service` 模型，每台 Host 上每个服务名至多一个实例。
Placement、持久挂载、凭据和 publication 归 [Control Plane](../control/AGENTS.md)，
进程和内部依赖归各镜像的 Dockerfile/rootfs。Service 发布见 [workflow](../.github/workflows/publish-services.yaml)。

## Key Contracts

- [s6](runtime/s6/) 提供共享 runtime。异构 leaf 只搬运 payload/skel/definition，在最终 filesystem
  编译 graph；上游缺完整 aarch64 stack，目前 consumer 只支持 linux/amd64。
- 共享 graph installer 由调用方显式传入 source；共享日志和 cron definition 由
  `runtime/s6/shared` 提供。Workspace 和 Service 分别拥有启动 graph 与 rc.init，
  不继承对方的业务依赖或 supervision 权限。
- leaf 不引入 Workspace SSH、deploy key、Agent、home profile 或 rootless Podman；
  专属 policy 不上提 shared base。用户服务显式设置 HOME/cache。
- s6 既有环境保留在 definition。共享 skel 变化须联动 Workspace 和 Service。
- [image-maintenance](support/image-maintenance/) 独占 Host rootful Podman socket maintenance 权限，其拉取/清理影响
  Host image store；不得推广给其他 leaf。任务尽力执行并记录错误，不以退出成功替代逐项结果。
- Chatbox revision/renderer/patch 整体更新，patch 不允许 fuzz；GPU leaf 的 framework、
  PyTorch、kernel 与 CUDA toolchain 保持同一 ABI 组合，不残留 resolver 带入的错误 CUDA major。

## Validation

image 变化构建受影响 leaf；shared s6/install/skel/日志/cron 变化覆盖全部 consumer。
GPU leaf 保留原生 import/compile 检查，Chatbox 验证实际 renderer/upstream。
ASR 的算法、部署与真实音频验证见 [ASR](applications/transcription/AGENTS.md)。构建不等于部署或服务 ready。

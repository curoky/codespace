# Service Images

## Scope

按 Host 独立部署的后台服务镜像。当前两种职责共用同一 Service 资源模型，按服务名在
每台目标 Host 上至多部署一个实例，不为职责差异另设实例机制。

- **协同支撑**：[support](support/) 执行 Host 镜像维护；[secret](secret/) 提供共享的
  凭据挂载服务。它们不是 Workspace 的一部分，也不承担控制面职责。
- **独立应用**：[ASR](asr/AGENTS.md)、模型推理、Chatbox 等各自封装运行环境、依赖和
  启动方式。计算栈以各自配方为准，不因同名推断依赖 [Framework](../frameworks/AGENTS.md) 镜像。

Placement、持久挂载、凭据和 publication 归 [Control Plane](../../../src/codespace/AGENTS.md)；
进程和内部依赖归各 leaf 的 Dockerfile/rootfs。发布见 [workflow](../../../.github/workflows/publish-services.yaml)。

## Key Contracts

- [s6](s6/) 提供共享 runtime。异构 leaf 只搬运 payload/skel/definition，在最终 filesystem
  编译 graph；上游缺完整 aarch64 stack，目前 consumer 只支持 linux/amd64。
- 共享 graph installer 由调用方显式传入 source；Service 保持自身扁平 definition，
  只从 Workspace 分组目录搬运所需服务，不继承 Workspace 的 source 分类或业务依赖。
- leaf 不引入 Workspace SSH、deploy key、Agent、home profile 或 rootless Podman；
  专属 policy 不上提 shared base。用户服务显式设置 HOME/cache。
- Service 使用独立 rc.init，不继承 Workspace supervision 授权；其余共享 skel 变化须
  联动 [Workspace](../workspace/AGENTS.md)。s6 既有环境保留在 definition。
- [support](support/) 独占 Host rootful Podman socket maintenance 权限，其拉取/清理影响
  Host image store；不得推广给其他 leaf。任务尽力执行并记录错误，不以退出成功替代逐项结果。
- Chatbox revision/renderer/patch 整体更新，patch 不允许 fuzz；GPU leaf 的 framework、
  PyTorch、kernel 与 CUDA toolchain 保持同一 ABI 组合，不残留 resolver 带入的错误 CUDA major。

## Validation

image 变化构建受影响 leaf；shared s6/install/skel/日志/cron 变化覆盖全部 consumer。
GPU leaf 保留原生 import/compile 检查，Chatbox 验证实际 renderer/upstream。
ASR 的算法、部署与真实音频验证见 [ASR](asr/AGENTS.md)。构建不等于部署或服务 ready。

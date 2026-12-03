# Remote

## Scope

维护 Linux 镜像与共享 runtime。[Workspace](workspace/AGENTS.md) 和
[Transcription](applications/transcription/AGENTS.md) 各自拥有项目合同。
[Support](support/) 和 [Applications](applications/) 作为 Service 发布；
placement、挂载、凭据和 publication 归 [Control Plane](../control/AGENTS.md)，
容器进程和依赖归各自配方。[Compute](compute/) 独立发布计算栈，不是受管实例，
也不暗示同名 Service 继承它。Service 发布见 [workflow](../.github/workflows/publish-service-container-images.yaml)。

## Key Contracts

- [s6](runtime/s6/) 共用 payload、skel 与日志/cron definition，当前只支持 linux/amd64。
  调用方显式传入 source 目录，在最终 filesystem 编译 graph；服务名全局唯一。
  Workspace 与 Service 各有 rc.init、业务依赖和权限，不把专属配置上提到 shared base。
  用户服务的环境留在 definition，不假定加载 Shell profile。
- [image-maintenance](support/image-maintenance/) 独占 Host rootful Podman socket 的维护权限；
  拉取或清理会改动 Host image store，逐项看结果，不能只看进程退出码。
- Compute 的 combo 同时是构建参数、Dockerfile 名和镜像 tag；增删须同步。
  GPU 镜像成组更新 framework、PyTorch、kernel 与 CUDA/cuDNN/compiler ABI，
  不保留 resolver 引入的错误 CUDA major。Chatbox revision、renderer 与 patch 同步，patch 不允许 fuzz。

## Validation

构建受影响的最终镜像。共享 s6 变化覆盖所有 consumer，计算栈变更覆盖受影响 variants 的
原生 import/compile；Chatbox 验证实际 renderer。构建不等于部署或服务 ready。

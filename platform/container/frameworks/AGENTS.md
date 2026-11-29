# Framework Images

## Scope

发布显式命名的 compute stack；combo 编码 framework/CUDA/cuDNN/compiler/Python，是
build input 与 image tag 的公共 identity。组合、配方与入口由各 framework 的 Dockerfile/
build.sh 拥有，不另维护版本/tag 清单。

## Key Contracts

- build 只接受安全 combo 名并选择同名 Dockerfile；增删/重命名同步入口与配方。
- 同 framework 的 CUDA variants 是维护单元，shared revision/toolchain/build flags 变化
  构建全部 variants；Dockerfile 完整可复现，不在启动时补装环境。

### ABI Constraints

- [PyTorch](pytorch/) 与 TorchVision/TorchAudio/CUDA/cuDNN/compiler 作为 ABI unit 更新，
  source build 与 smoke import 使用同一组合。
- [SGLang](sglang/) 与 PyTorch/kernel/deep-gemm/CUDA major 一致，CUDA 12 variant 不留
  resolver 带入的 CUDA 13 userspace package。
- [vLLM](vllm/) revision/wheel index/PyTorch CUDA wheel/build toolchain 同步。

### Validation

按对应 build.sh 构建全部受影响 combo，保留配方已有 compile/import smoke check；非行为
变化按根文档检查，不要求重建矩阵。

## Main Flows

对应 framework 的 build.sh 校验 combo 并选择同名 Dockerfile，以仓库为 context 构建
命名 image；配方内执行 compile/import smoke check。构建结果供运行环境选择，不在本模块
管理 Workspace/Service 实例。

## Architecture

[PyTorch](pytorch/)、[SGLang](sglang/) 与 [vLLM](vllm/) 各自拥有 combo 配方和构建入口；
目录内的 Dockerfile 是依赖与版本的来源。依赖升级先定位所属 framework，再按 ABI unit
核对全部受影响 variants。

## External Interactions & Side Effects

构建读取源码 context 与所选配方，访问配方声明的 base registry、源码及 package/wheel
源，在执行构建的容器引擎中写 image/tag 和 cache。构建命令不部署受管 Host 实例；失败
可保留已有 image 与构建 cache，成功只代表配方检查通过，不证明目标运行环境可用。

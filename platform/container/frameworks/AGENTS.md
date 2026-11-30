# Framework Images

## Scope

发布 compute stack，不管理实例。组合、版本与入口读
[PyTorch](pytorch/)、[SGLang](sglang/)、[vLLM](vllm/) 的 Dockerfile/build.sh。

## Key Contracts

- combo 同时是构建输入、Dockerfile 名与 image tag 的公共 identity；只接受安全名称，
  增删/重命名同步入口与配方，运行期不补装依赖。
- framework、相关 Python 包、CUDA/cuDNN/compiler 是 ABI 更新单元；source build 与
  smoke import 使用同一组合，不保留 resolver 带入的错误 CUDA major userspace 包。
- 同 framework 的 variants 是维护单元；共享 revision/toolchain/build flags 变化构建
  全部受影响 variants，保留配方 compile/import 检查。

构建只写所选引擎的 image/tag/cache，不部署 Host；构建成功不代表目标环境运行验证通过。

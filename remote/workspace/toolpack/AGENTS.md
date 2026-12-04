# Workspace Toolpack

## Scope

[独立构建的只读工具 payload](Dockerfile)，由 [Workspace](../AGENTS.md) 挂载，不独立运行服务。

## Key Contracts

- 产物 stage 按最终挂载布局填充 `/opt/toolpack`，汇总时只复制各 stage 声明的子目录，
  不搬迁 virtualenv 或改绑 runtime。构建工具从 `/out/bin` 交接，不随卷分发。
  Binman 的 launcher、store 与 profile 一起分发；[Java CLI](../../../tools/java-tool/AGENTS.md) 复用主镜像 JDK。
- LLVM 只分发原生 C++ 编译、调试和优化所需文件，不提供完整 LLVM SDK 或 sysroot。
  LLDB 的 CPython 共享库和标准库随 LLVM 独立分发，不复用 uv runtime；升级 LLVM 时同步核对
  LLDB 所需的 CPython ABI。编译验证使用兼容 sysroot/linker，不能用版本输出替代。

用 [build.sh](../build.sh) 的 `--toolpack` 构建，验证实际挂载、权限和绑定；仅 IPv6 构建给
Coursier 传 `--build-arg PREFER_IPV6=true`。发布入口见 [Toolpack workflow](../../../.github/workflows/publish-workspace-toolpack-image.yaml)。

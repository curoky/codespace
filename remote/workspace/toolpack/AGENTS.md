# Workspace Toolpack

## Scope

[独立构建的只读工具 payload](Dockerfile)，由 [Workspace](../AGENTS.md) 挂载，不独立运行服务。

## Key Contracts

- 在最终 `/opt/toolpack` 路径安装，不搬迁 virtualenv 或改绑 runtime；Binman 的 launcher、store
  与 profile 一起分发。[Java CLI](../../../tools/java-tool/AGENTS.md) 复用主镜像 JDK，不随卷分发 JDK。
- LLVM archive 不含 sysroot；编译验证使用兼容 sysroot/linker，不能用版本输出替代。

用 [build.sh](../build.sh) 的 `--toolpack` 构建，验证实际挂载、权限和绑定；仅 IPv6 构建给
Coursier 传 `--build-arg PREFER_IPV6=true`。发布入口见 [Toolpack workflow](../../../.github/workflows/publish-workspace-toolpack-image.yaml)。

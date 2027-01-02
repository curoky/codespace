---
name: test-workspace
description: 按改动范围验证 Workspace 镜像、s6 和受影响服务，按需用 rootless Podman 构建镜像或启动临时容器。不用于当前容器体检、WSL 导入或远端部署。
---

# Local Workspace Image Validation

从仓库根目录执行，先读 [Workspace](../../../remote/workspace/AGENTS.md)。根据改动和已有证据选择
足以确认结果的检查。文档和单项配置通常用格式检查、工具自带的校验器或现有环境的探针即可。
需要验证镜像装配或得到包含改动的测试镜像时才构建。需要验证容器内的启动、挂载或服务交互等行为时
才运行容器。用户明确指定验证范围时按其要求执行。

容器操作仅使用 `/opt/podman/bin/podman` 连接当前 Workspace 的 rootless Podman。

## 1. Build & Launch

### Build

构建前确认 Podman 为 rootless、架构为 `amd64`、storage 空间足够，且所需 registry 和下载站点可达。
检查 rootfs 源码权限，例如
`stat -c '%a %n' remote/workspace/rootfs/etc/profile.d/app.sh`。若本应可读的文件因 checkout
的 `umask` 变成 `0600`，在同一 Bash 会话先按 [Build Context](references/integration.md#build-context)
准备临时目录。

```bash
podman=/opt/podman/bin/podman
name="workspace-test-$(date +%s)-$$"
image="localhost/codespace-workspace:$name"
context=${staged_context:-.}
"$podman" info --format '{{.Host.Security.Rootless}} {{.Host.Arch}} {{.Store.GraphRoot}}'
"$podman" build --platform linux/amd64 --network=host --pull=missing \
  --file "$context/remote/workspace/Dockerfile" --target workspace \
  --build-arg BASE_IMAGE=docker.io/debian:13 --tag "$image" "$context"
```

构建完整的最终 target，不用中间 stage 或已发布镜像代替。上面的参数沿用
[build.sh](../../../remote/workspace/build.sh) 的本地构建方式，但不覆盖发布标签。
默认复用构建缓存；只有验证冷构建、排查缓存或明确要求时才加 `--no-cache`。
通常测试 Debian 13；跨发行版改动按 [Bake 矩阵](../../../remote/workspace/docker-bake.hcl)
选择受影响的 base 分别构建和启动，不运行会推送镜像的发布 target。
仅 IPv6 环境的 Coursier 下载需要时加 `--build-arg PREFER_IPV6=true`。
构建成功后记录 image ID；构建失败不要继续使用旧镜像。

### Launch

运行时使用包含待验证改动的镜像。验证基础启动时，用镜像原生 entrypoint 启动离线 smoke 容器，
不传 CMD、不挂 Toolpack、不注入凭据、不发布端口。
为 nested Podman 单独创建匿名卷（服务要求 `/opt/podman/data` 存在），不挂当前 checkout、
Home、Podman socket 或已有数据。`--privileged` 仅用于这个 rootless 测试容器。

```bash
"$podman" run --detach --pull=never --name "$name" --network=none \
  --privileged --pids-limit=-1 --volume /opt/podman/data \
  "$image"
target="$name"
```

要确认完整 `default` bundle，或验证 SSH、`/opt/codespace/bin/workspace`、加密挂载与 T3，从
[Credential-backed Boot](references/integration.md#credential-backed-boot) 另起具备所需输入的容器；
没有授权输入就记录阻塞，不把 smoke 当成整栈测试。Toolpack 按需[本地构建并只读挂载](references/integration.md#toolpack)，
不代替无 Toolpack 的主镜像启动。

## 2. Validate Usability

从 [Validation Checklist](references/validation.md) 选择与改动和验证目标相关的检查。

1. 验证完整 `default` 启动时，对照镜像中已编译的 s6 图和传递依赖，逐个核对 oneshot 是否成功，
   longrun 是否持续运行且达到自己的 readiness。
2. **验证实际能力**：复用测试容器内 [doctor-workspace](references/validation.md#doctor-baseline)
   已覆盖的只读环境检查；没有可用依赖时直接做最小探针。以 `x` 验证工作区写入和 HTTP 读回，
   再按服务清单补齐 doctor 未覆盖的验收和受影响服务的行为测试。浏览器和字体改动按
   [Chromium and Xvfb](references/validation.md#chromium-and-xvfb) 验证。
3. **看必要的日志**：先看容器启动总日志。对异常、重启、受影响的 job，或不能仅凭状态/探针
   确认结果的 job，单独查日志或产物；状态稳定且功能已通过的 job 不逐份翻日志。
   离线模式的缺凭据、缺网络和依赖阻塞要有证据，不能当作通过。
4. **停机与报告**：确认正常停止并清理本次资源。分别报告 smoke、各受影响能力和完整 bundle 的
   结论；只有全部预期 job 状态及相应探针都通过，才称 `default` 整栈可用。

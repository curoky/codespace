# Workspace Launch Variants

沿用 [Build](../SKILL.md#build) 的 `podman`、`name`、`image`、`context`。
按场景补充运行输入，保持未修改的镜像、原生 entrypoint 和独立测试状态。

## Build Context

`COPY` 会保留源文件权限。不要临时修改 checkout 或在测试容器里补 chmod；
在临时 context 恢复 Git 的常规模式（文件 `0644`，可执行文件和目录 `0755`）。
以下 Bash 命令保留未提交的改动与 symlink，排除 Git 忽略的未跟踪文件和已删除文件，
构建时仍由 `.dockerignore` 筛选：

```bash
staged_context=$(mktemp -d)
(
  set -o pipefail
  git ls-files -z --cached --others --exclude-standard --deduplicate |
    while IFS= read -r -d '' path; do
      if [[ -f $path || -L $path ]]; then printf '%s\0' "$path"; fi
    done |
    tar -c --null --no-recursion --mode='u=rwX,go=rX' -T - |
    (umask 022; tar -x -C "$staged_context")
)
```

仅在复制成功后使用 `context="$staged_context"` 构建；不再需要时删除该临时目录。

## Credential-backed Boot

此模式需要已获授权的 Workspace key 和外部服务访问。注入 key 会触发
`default` 中的登录、同步及私有初始化脚本，不是无外部副作用的冒烟测试。
按 [凭据约定](../../../../tools/csecret/AGENTS.md) 使用授权输入，不从在线 Workspace 复制
持久状态，不把密钥内容放进环境参数、命令日志、构建上下文或镜像。
下面的 `key_file` 指向已获授权的 key 文件；也可使用已授权的独立测试 secret，
此时跳过创建并且不删除它。

```bash
network="$name-net"
share="$name-credential-share"
full="$name-full"
secret="$name-key"
"$podman" secret create "$secret" - < "$key_file"
"$podman" network create "$network"
"$podman" run --detach --pull=missing --name "$share" --network "$network" \
  --network-alias codespace-service-credential-share \
  ghcr.io/curoky/codespace:service-credential-share
"$podman" run --detach --pull=never --name "$full" --network "$network" \
  --privileged --pids-limit=-1 --device /dev/fuse --volume /opt/podman/data \
  --secret "$secret,target=codespace_workspace_key,uid=5230,gid=5230,mode=0400" \
  "$image"
target="$full"
```

Credential Share 使用独立的空 WebDAV 目录，不发布端口；它足够验证 `secret-mount`
与 `/opt/codespace/bin/workspace ready` 路径，不证明真实凭据文件可用。
若修改了 Credential Share 或共享 s6，用本地构建的受影响镜像替换引用。

需要从外部测 SSH 时，启动时加 `--publish 127.0.0.1::22`，用 `podman port` 查实际端口；
客户端私钥留在客户端。验证受管挂载时另起容器，使用独立可写的 `/workspace.plain` 和
`/workspace.enc`，分别传入 `--env CODESPACE_WORKSPACE_ENCRYPT=false` 和
`--env CODESPACE_WORKSPACE_ENCRYPT=true`。确认明文模式只写明文目录，加密模式下
`/workspace` 是 FUSE 挂载，明文目录未被写入，两种模式均可重启读回。
启动后按 [Validation Checklist](validation.md) 检查。

## Toolpack

只在无 Toolpack 的基础启动通过后加测。构建完整的 `toolpack` target，其中包含 payload
检查；不运行发布任务或使用控制面的共享 `codespace-toolpack` 卷。
仅 IPv6 环境按主镜像方式给 Coursier 传 `--build-arg PREFER_IPV6=true`。

```bash
toolpack="localhost/codespace-toolpack:$name"
volume="$name-toolpack"
"$podman" build --platform linux/amd64 --network=host --pull=missing \
  --file "$context/remote/workspace/toolpack/Dockerfile" --target toolpack --tag "$toolpack" "$context"
"$podman" volume create "$volume"
"$podman" run --rm --pull=never --network=none -v "$volume:/dst" "$toolpack" \
  cp -a /opt/toolpack/. /dst/
```

用新的容器名重复 [Launch](../SKILL.md#launch)，添加 `-v "$volume:/opt/toolpack:ro"`，
将 `target` 指向新容器，再做 [Toolpack 检查](validation.md#toolpack)。

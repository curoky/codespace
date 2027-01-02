# Validation Checklist

沿用启动步骤设置的 `target`；测试多个容器时，每轮先确认名称与所选场景一致。两种模式均先查
完整 s6 图，再跑功能探针。以容器内编译图为服务清单；下表是当前 job 的验收方法，不是
第二份 bundle 声明。

## s6 Audit

先看 `"$podman" logs --tail 120 "$target"`，确认 stage 2 进入 `default`。当前 `rc.init`
仅在 `s6-rc change default` 成功后打印 `rc.init: services up`。完整启动必须有此证据；
离线 smoke 可能没有，逐项解释失败而不是只看容器的 running 状态。

以下命令限时等待启动事务释放锁，列出 bundle 及传递依赖的实际状态。90 秒是 smoke 示例；
完整启动按依赖链的 `timeout-up` 和实际任务耗时设有界等待，不能超时后换用上一次状态。

```bash
"$podman" exec "$target" timeout 90 bash -ec '
  db=/etc/s6/db
  expected=$(s6-rc-db -c "$db" -u all-dependencies default)
  active=$(s6-rc -b -a list)
  while IFS= read -r job; do
    lifecycle=$(s6-rc-db -c "$db" type "$job")
    state=inactive
    if grep -Fxq -- "$job" <<< "$active"; then state=active; fi
    printf "%s %s %s" "$job" "$lifecycle" "$state"
    if [[ $lifecycle == longrun ]]; then
      service="/run/service/$job"
      probe=process-only
      if [[ -f $service/notification-fd ]]; then probe=notify; fi
      printf " %s " "$probe"
      if status=$(s6-svstat -o up,ready,pid,updownfor "$service" 2>/dev/null); then
        printf "%s\n" "$status"
      else
        printf "unavailable\n"
      fi
    else
      printf "\n"
    fi
  done <<< "$expected"
'
```

- **Oneshot**：应为 active，表明这次启动事务已成功执行；它不应有长期 PID。若无 active，
  从启动日志确认是自身失败还是前置未完成。若改动影响其实际结果，检查对应产物。
- **Longrun**：完整启动应为 active，且带 `notification-fd` 的为 `true true`；无通知的
  要求 `up=true`，结合下方的功能探针，不要求 `ready=true`。探针前后复核 PID 与运行时长，
  排除看似 active 但进程反复退出的情况。`unavailable` 表示状态证据缺失，需诊断该 job，
  不影响继续枚举其他 job。内部 `s6rc-oneshot-runner` 无用户功能探针。
- **离线预期**：`sshd` 应生成实例密钥并就绪。解密型 oneshot、外部登录及其依赖可能被阻塞。
  `secret-mount` 无 Credential Share，`nixcache` 可能因无法访问 GHCR 反复重启。用第一处
  失败的日志核实原因，再沿依赖解释未启动的 job；独立失败不能只用另一个 job 的日志推断。
  已知缺输入记为阻塞，不算通过；离线也应正常工作的 job 失败则是 smoke 失败。

## Doctor Baseline

[doctor-workspace](../../../../remote/workspace/rootfs/home/x/.codex/skills/doctor-workspace/SKILL.md)
负责通用的只读快照：profile、工具入口和版本、挂载、s6 longrun 状态、脱敏日志摘要及部分
端点。在启动事务结束后，需看这些证据时优先使用被测镜像自带的 helper。用 `x` 在
`$target` 内运行，不在外层 Workspace 执行 doctor 后把结果归给新镜像，也不把外层的
Home、uv cache 或 helper 注入被测容器。

```bash
# 离线 smoke 保留 --offline；仅允许依赖下载和公共网络探测时才设为 ()。
doctor_args=(--offline)
"$podman" exec --user x --workdir /home/x "$target" env HOME=/home/x \
  bash --noprofile --norc -ec '
    source /etc/profile.d/app.sh
    exec bash "$HOME/.codex/skills/doctor-workspace/scripts/run.sh" "$@"
  ' _ "${doctor_args[@]}"
```

新容器通常没有 doctor 的完整离线依赖缓存。`--offline` 同时禁止依赖下载和公共 DNS/HTTPS
探针；缓存不全时记录 doctor 未完成并继续原生检查，不为此改变容器网络或安装全局依赖。
若镜像自带的 helper 缺失或异常退出，另查路径、权限与实际错误，不将其一律归因于缓存。
若改动本身涉及 doctor，则另用允许的依赖来源实测 helper。

复用可比证据，不重复跑相同查询：例如 `version_*`、`health_agent` 的 HTTP 200 与
`state=ready`，以及 `health_nixcache` 的 HTTP 200；检查 probe 实际值而非仅看采集成功。
日志可先读 `logs` 摘要，再定位未解释的异常。按所选启动场景解释缺凭据、网络或可选挂载，
不能照搬 doctor 的一般体检口径。

doctor 的 longrun 快照不证明 `default` 整个事务与 oneshot 成功；Podman `_ping` 不证明
rootless API 能力。仍需执行 [s6 Audit](#s6-audit)、实际读写、专属功能探针与停机验收。

## Developer Smoke

以 `x` 执行，确认 profile 可读、工作区可写，并走真实 HTTP 服务读回。仅输出合成测试内容。

```bash
"$podman" exec --user x "$target" env HOME=/home/x bash -e -o pipefail -c '
  source /etc/profile.d/app.sh
  test "$(id -un):$(id -u):$(id -g)" = x:5230:5230
  test -w "$HOME"
  probe=$(mktemp /workspace/.smoke.XXXXXX)
  cleanup() { rm -f -- "$probe"; }
  trap cleanup EXIT
  printf "%s\n" workspace-smoke > "$probe"
  curl --noproxy "*" -fsS --max-time 5 "http://127.0.0.1:8007/workspace/${probe##*/}" |
    grep -Fx workspace-smoke
  git --version
  rustc --version
'
```

Rust 这里验证实际 compiler，不以 doctor 的 toolchain metadata 代替。
若 doctor 没有同一容器的 Python、Node、Go、Java 版本证据，补做对应的快速检查：

```bash
"$podman" exec --user x "$target" env HOME=/home/x bash -ec '
  source /etc/profile.d/app.sh
  python3 --version
  node --version
  GOTOOLCHAIN=local go version
  java -XX:-UsePerfData -version
'
```

以 `x` 检查 `git var GIT_AUTHOR_IDENT` 可解析镜像声明的身份，无需输出姓名和邮箱。验证派生镜像时，
用 `git config --global --includes --get` 核对 `user.name` 和 `user.email` 都采用覆盖后的值。

## Chromium and Xvfb

在离线 smoke 容器中以 `x` 加载 `/etc/profile.d/app.sh`。检查 `CHROME_PATH` 可执行，
确认 Nix profile 提供 `chromium`、`Xvfb` 和 `xvfb-run`，并检查 `bm` 安装的
DejaVu 字体能从 `/usr/local/share/fonts` 读取。

用 `mktemp -d` 创建独立浏览器 profile。调用方保持 `FONTCONFIG_FILE` 未设置，执行
`xvfb-run -a "$CHROME_PATH" --user-data-dir="$profile" --remote-debugging-port=0 about:blank`。
限时等待 profile 内的 `DevToolsActivePort`，读取首行端口并查询回环地址上的 `/json/version`。
验证字体改动时，确认 Fontconfig 加载了 `/etc/fonts/conf.d/99-reject-type1.conf`，
并在本地测试页的 DevTools Rendered Fonts 面板核对实际渲染的 DejaVu 字体。
结束后停止浏览器并清理 profile。

## Per-job Evidence

**不是每个 job 都要单独读日志，但每个预期 job 都要有判定。** 启动日志和状态用于全覆盖；
对异常、反复重启、改动涉及的 job，或状态/探针不足以证明结果的 job，先用 doctor 的
日志摘要（如可用），再按需单独读取有限日志。
日志通常是 `/var/log/s6.<job>.log`（先核对 `run` 或 `up` 的实际重定向）；缺日志不等于成功，
也可能是依赖未就绪所以未执行。优先报告脱敏后的失败原因和结果，不输出凭据、原始认证响应、
解密内容或日志目录清单。状态稳定且已有明确结果的 job 不需要再逐份翻日志。

| Job | 验收证据与额外检查 |
| --- | --- |
| `data-init` | Smoke。oneshot 成功；以 `x` 检查 Home 应用目录链接到可写的 `/data`，其中的 `skills` 等相对链接有效。改动时挂独立 `/data` 卷，确认重启保留容器内修改，同卷重建后镜像配置覆盖旧文件、其他数据保留。 |
| `ssh-deploy-key-init` | Smoke。oneshot 成功，测试容器内生成部署密钥对，核对存在和私钥权限，不读取或输出私钥。 |
| `gocryptfs-workspace` | Smoke 检查 ready 和 `x` 读写；加密场景再用 `findmnt -T /workspace` 确认实际 FUSE 挂载，写读测试文件并验证停机。 |
| `rclone-http`、`rclone-webdav` | Smoke。HTTP 读回见上；对 `127.0.0.1:8004/workspace/` 做 `PROPFIND`（`Depth: 0`），应返回 207。 |
| `miniserve-logs` | Smoke。请求 `127.0.0.1:8008/` 检查 HTTP 成功，丢弃响应正文。 |
| `atop` | Smoke。进程稳定、`/var/log/atop/atop_YYYYMMDD` 已生成且 `x` 可通过 `atop -r` / `atopsar` 读取，未启用内核 `acct`。 |
| `supercronic` | Smoke。进程稳定且 crontab 可解析（`supercronic -test /etc/supercronic/crontab`）。改定时任务时另证实目标任务实际运行且成功，daemon 启动不代表任务执行。 |
| `podman` | 本地探针：ready 后以 `x` 执行 `/opt/podman/bin/podman info --format '{{.Host.Security.Rootless}}'` 应为 `true`。运行相关改动再实际启停内层容器。若 `newuidmap` / `newgidmap` 报权限错误，核对 `/proc/1/{uid_map,gid_map}` 与 `/etc/sub{uid,gid}`，确认外层映射不足则记为环境阻塞，不改镜像 UID/GID 或改用 Host Podman。 |
| `nixcache` | 需要 registry 可达。探测 `127.0.0.1:8009/nix-cache-info`，同时确认进程稳定；若启动失败，查 registry/DNS 与初始索引加载日志。 |
| `hosts-init` | 有 key 时检查 `/etc/hosts.bk` 和追加结果，确认原条目保留；不展示 hosts 内容。 |
| `extra-init` | 有 key 时检查其预期产物。如仅凭 oneshot active 无法证明私有脚本子步骤成功，单独看有限、脱敏的日志。 |
| `gh-login`、`atuin-login`、`atuin-daemon` | 有授权输入时查登录/同步结果，如 `gh auth status`、`atuin status` 或脱敏日志。查询不向报告转发原始输出；daemon up 不替代登录或同步成功。 |
| `antigravity-login` | 有 key 时以 `x` 确认 `~/.gemini/antigravity-cli/antigravity-oauth-token` 权限为 `0600` 且非空，不打印文件；联网验证运行 `agy usage`。 |
| `colab-login` | 有授权输入时以 `x` 确认 `~/.local/share/python_keyring/keyring_pass.cfg` 权限为 `0600` 且非空，日志无凭据输出；联网验证可运行 `colab sessions` / `colab whoami` 检查实际 scope 与可用性。 |
| `codex-llmbox-init` | 有 key 时以 `x` 确认消费者需要的 `~/.codex/llmbox.config.toml` 和 `llmbox.auth.json` 非空可读，不打印文件；模型授权另做实际调用。 |
| `secret-mount` | 有 Credential Share 时确认 ready、`/opt/secret` 实为 FUSE 挂载、`x` 能限时访问挂载视图；空 WebDAV 只能证明挂载链路，不能证明真实凭据可用。 |
| `sshd` | Smoke。验证 SSH 握手公钥与实例生成的公钥一致，重启容器指纹一致，新建容器指纹不同。用授权测试客户端密钥和受信任主机公钥真实登录为 `x`，确认 `s6.sshd.log` 记录来源地址和公钥指纹、服务重启继续追加。 |
| `sudo` | 用测试凭据通过 PTY 执行无害命令；以 root 确认 `/var/log/sudo/sudo.log` 含命令和会话 ID，并用 `sudoreplay -d /var/log/sudo/sudo-io` 列出和回放会话。直接以 `x` 读取，以及经 `8008`、`8007` 和 `8004` 请求审计文件，均不得成功。 |
| `/opt/codespace/bin/workspace` | Smoke。以 `x` 执行 `/opt/codespace/bin/workspace ready`，校验返回合法的 `ssh_host_key` 与 `deploy_key` JSON。改 checkout/T3 行为时另用实际测试仓库或账号验证 `checkout` / `pair-t3`。 |
| `t3code` | 请求 `127.0.0.1:8040/`。HTTP 成功不表示登录、配对、模型权限或 PTY 可用；改到的能力用授权测试账号实测。 |

## Toolpack

同样完成 s6 和 developer smoke；另外确认 `/opt/toolpack` 实际只读挂载，以 `x`
加载 profile，验证新增工具可执行、runtime 绑定正确且基础工具仍来自主镜像。
LLVM 改动要用兼容 sysroot/linker 实际编译，不以 `--version` 替代。

## Stop & Report

完成 s6 检查、确认启动事务已释放锁后，再停机验收；否则 readiness timeout 可能让停机等锁。

```bash
"$podman" stop --time 30 "$target"
"$podman" inspect --format '{{.State.Status}} {{.State.ExitCode}}' "$target"
```

检查正常退出（`exited 0`），不要把超时强杀算作通过；异常时先收集停机证据。再用
`"$podman" rm --volumes "$target"` 移除本次测试容器及匿名卷，之后才清理
仅为本次创建的网络、命名卷、secret、临时 context 和本地标签，不 prune 共享存储。
汇报 base、image ID、所选场景、s6 清单和功能探针的通过/失败/阻塞结果及停机结果；
对同一根因阻塞的 job 可以分组，不把未测试的路径计为通过。

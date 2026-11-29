# Config Surfaces

维护现有工具默认值时的能力边界。配置来源拥有实际值，本文件只记录映射与限制；工具
升级或新增设置仍须核实当前原生能力。Workspace home 指
`platform/container/workspace/rootfs/home/x`，macOS home 指
`platform/macos/rootfs/Users/x`。WSL 继承 Workspace，不另维护共享副本。
工具环境共用 Workspace `rootfs/etc/profile.d/app.sh`；macOS home-links 将该 source 以
`0644` 链接到 `.config/codespace/app.sh`。profile 只维护共享工具默认值与 PATH，不设置
XDG/TMPDIR，不创建目录、不重排已有 PATH。两端 `.zshrc` 拥有整组 XDG/TMPDIR 设置与
目录创建；macOS 另拥有 Homebrew/Nix 初始化。PATH 只补齐缺失的受管目录，保留继承的
工具链路径顺序，不清空 PATH、收集第二份列表或增加 profile 运行模式。
相同路径/值用通用 `add_path`/`export`，仅平台专属项用带后缀的函数；保留原有工具分组，
共享 PATH 次序统一，不把容器路径带到 macOS。

## Existing Environment Sources

这些普通工具设置已有环境入口，原生支持时补文件并维护一致性；s6/LaunchAgent 专属
启动设置和会写入凭据/本机状态的用户文件不机械补齐，也不将其他文件设置反向导出。

| 工具 / 设置 | 配置文件与环境入口 | 消费约束 |
| --- | --- | --- |
| npm cache | `NPM_CONFIG_CACHE` | `.npmrc` 会由 npm login/config 写入凭据/用户状态，不补 cache 文件副本；prefix 仍由原有文件拥有 |
| Ruff、mypy cache | 共享 `.config/ruff/ruff.toml`、`.config/mypy/config`；`RUFF_CACHE_DIR`、`MYPY_CACHE_DIR` | 环境覆盖文件；项目选择不同 cache 时同时覆盖项目环境 |
| Conda ToS plugin | Workspace `.config/conda/condarc`；`CONDA_PLUGINS_AUTO_ACCEPT_TOS` | plugin 设置由 Conda plugin context 解析；测试只读设置，不触发 ToS 操作 |
| Nix search path | Workspace 用户 `.config/nix/nix.conf`；`NIX_PATH` | Nix search path 不展开 `~`，固定 rootfs 用户用绝对路径；其余 Nix 默认值只维护原生文件 |
| Kerberos cache name | Workspace `/etc/krb5.conf`、macOS `Library/Preferences/edu.mit.Kerberos`；`KRB5CCNAME` | MIT 用 `default_ccache_name`，Apple Heimdal 用 `default_cc_name`；两端均指定 `FILE:` 类型，不复制 cache 内容 |
| Go proxy | 原生默认值、用户配置或调用方 `GOPROXY` | profile 中的 macOS 默认 proxy 保留为注释，不强制覆盖；不分发用户 env 文件或设置 `GOENV=off`，用户可通过 `go env -w` 写本机状态 |
| uv system certs | macOS `.config/uv/uv.toml`；`UV_SYSTEM_CERTS` | 原生 key `system-certs`；Workspace 未声明此平台默认值，不机械增加 |
| Trae seed relay | 共享 `.trae/traecli.toml`；`TRAE_SEED_SUPER_RELAY_ENABLED` | 当前 CLI 使用带 `TRAE_` 前缀的变量；`.trae-cn` 复用共享 source |

## Service Startup Sources

s6/LaunchAgent 专属的参数和环境由启动入口拥有，不另外维护同值配置文件或分发到 home。
Atuin Server 的 `ATUIN_HOST`、`ATUIN_PORT`、`ATUIN_OPEN_REGISTRATION` 留在归档 s6
definition 与可选 plist，DB URI 仍是凭据输入；配置维护不启用归档或可选服务。

已有必要的原生文件（如 rclone remotes、Paseo 结构化配置）和同时供 CLI/daemon 消费的
共享工具配置（如 Atuin client）不因此迁移到启动环境；本例外仅排除额外补文件。

## File Sources

已有文件设置不反向增加环境变量，即使工具支持对应环境 key。让消费者发现原生文件，
避免环境优先遮蔽项目覆盖、GUI 写入与热加载；文件 selector 或更广作用域的变量不算补齐。

| 当前文件设置 | 保留文件的原因 |
| --- | --- |
| npm prefix、bat theme、Conda auto_activate | 已分别在共享 `.npmrc`、`.config/bat/config`、Workspace `.config/conda/condarc` 声明，不添加对应环境覆盖；macOS `.npmrc` 仅在缺失时安装独立副本，已有内容不覆盖，symlink/非文件直接失败 |
| Atuin client settings | 共享 `.config/atuin/config.toml` 由 Shell client、s6 daemon 与 macOS daemon 原生读取；不复制 scalar/array 到 profile 或 plist，保留文件 watcher 的修改入口 |
| Nix CLI 默认值 | Workspace `/etc/nix/nix.conf`、macOS `.config/nix/nix.conf` 拥有设置，不反向生成 `NIX_CONFIG` |
| Paseo daemon / features | Workspace `.paseo/config.json` 拥有默认值；不加 `PASEO_LISTEN` 或 feature/relay 环境覆盖，Web UI 保持原生修改能力；密码仍是凭据输入 |
| rclone remotes | Workspace `/etc/rclone.conf` 由两个 serve definition 的原生 `--config` 读取，不复制 `RCLONE_CONFIG_<REMOTE>_<OPTION>` |
| Git `.gitconfig`、身份 include、global ignore | `GIT_CONFIG_COUNT/KEY/VALUE` 是 command scope，会压过 repository config；不能将所有 global defaults 升格成命令覆盖。现有 pull/LFS/ignore/log/useConfigOnly/safe 设置无等价 global-default 环境入口 |
| Starship format/module settings | `STARSHIP_CONFIG` 只选择文件，`STARSHIP_SHELL/SESSION_KEY` 属于运行状态，不表达这些设置 |
| Vim、tmux options、Bazel JVM startup | 原生文件配置；`TMUX_CONF_LOCAL` 只选择文件，通用 Java 环境会影响所有 JVM，不等价 Bazel startup scope；macOS 分发共享 `.bazelrc` |
| Codex / Trae model、permission、features、editor rules 等 | CLI `-c` 是显式覆盖，不存在可编造的 `CODEX_MODEL` 等通用环境 key；按当前 schema 保留文件。Trae telemetry 文件和多条 sink env 并非逐项等价，不能据此虚构文件字段 |
| VS Code / Trae editor settings、keybindings、snippets，Warp、Snipaste、mpv | 原生 GUI/user 配置，Shell 变量不表达这些选项；editor 模板不是已生效的 runtime config |
| SSH client/server、Nginx、sudo、sysctl、FUSE、cron | 专属文件/definition 合同；环境不能等价替代现有安全、连接、服务规则 |
| Podman containers/storage/registries/policy/mounts | `CONTAINERS_*_CONF` 是 selector；`STORAGE_DRIVER` 会忽略文件中的 storage options，不能为补齐配置破坏 storage 合同 |
| Nixpkgs `config.nix` 的包集合设置 | Nix evaluation 配置，不是 Nix CLI scalar settings；如 allowUnfree 的环境入口需要 evaluation 显式 impure，与持久 evaluation 默认不等价 |

## Environment-Only Boundaries

uv 的 tool/runtime 安装目录由 `UV_TOOL_DIR`、`UV_TOOL_BIN_DIR`、
`UV_PYTHON_INSTALL_DIR`、`UV_PYTHON_BIN_DIR` 控制，当前 uv settings/schema 没有文件等价
key。`CARGO_HOME`、`RUSTUP_HOME`、`JAVA_HOME`、`CUDA_HOME`、`LD_LIBRARY_PATH`、
`PATH`、XDG、`HOME`、临时目录与 Workspace/session/proxy 是发现或进程环境合同，不
编造对应配置文件。Homebrew analytics/auto-update 开关和 Buildah isolation 同样保留
原生环境入口。Trae 独立 trace/feedback sink 变量在两端同步，没有已核实文件 key 的项
保持 env-only；不能把多个 sink 合并为一个 endpoint 并声称等价。

token、password、Atuin DB URI、动态 auth/session 文件按凭据流程维护，不因补文件把 secret
存入受管明文。Artifact manifests、lock、schema、AI rules/skills、安装参数和显式服务
command arguments 不属于用户工具默认值的镜像配置，不机械为每个字段增加环境变量。

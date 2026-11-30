# Config Surfaces

维护现有工具默认值时的能力边界。配置来源拥有实际值，本文件只记录映射与限制；工具
升级或新增设置仍须核实当前原生能力。设置类型的选择流程见 [Skill](../SKILL.md)。Workspace home 指
`platform/container/workspace/rootfs/home/x`，macOS home 指
`platform/macos/rootfs/Users/x`。WSL 继承 Workspace，不另维护共享副本。
工具环境来自共享 [app.sh](../../../../platform/container/workspace/rootfs/etc/profile.d/app.sh)；
Shell 职责见 [Workspace](../../../../platform/container/workspace/AGENTS.md)，
装配与 copy 例外见 [macOS](../../../../platform/macos/AGENTS.md)。

## macOS Native Paths

仓库固定在 `~/workspace/codespace`；下表 source 均直接读取最终文件/目录。必要 Home
发现入口由 home-links 维护，环境 selector 只在消费者入口覆盖完整时替代分发。

| 消费者 | 当前读取方式与保留边界 |
| --- | --- |
| Zsh / completion | `.zshrc` 保留原生入口；source 直读共享 app.sh 与 zsh 定义，fpath 直指 Workspace site-functions，不装配中转文件 |
| Homebrew | `.config/homebrew/brew.env` 与 `.homebrew/brew.env` 两个 Home 发现入口直接 link 同一 macOS source，覆盖有/无 `XDG_CONFIG_HOME` 的调用；不向 Shell 导出文件中的开关 |
| Starship | 保留 `~/.config/starship.toml` 直指 Workspace 最终 source 的 link，使用原生默认发现路径；不设置 `STARSHIP_CONFIG`，不移动 cache |
| Git | macOS `.gitconfig` 保留默认入口，原生 include Workspace `.gitconfig`，`core.excludesFile` 直指共享 ignore；身份继续由 repository 配置，不安装无消费者的 user.gitconfig |
| SSH | macOS `.ssh/config` 统一拥有 Codespace 与其他主机的静态策略，Home 保留默认入口，控制面 `-F` 直读该最终来源；Include 读取 Home 动态 routes，IdentityFile 直读共享 key。Codespace、GitHub、GitLab 公钥统一由 Workspace `.ssh/known_hosts` 拥有，macOS 直接读取；socket 和其他可写 known_hosts 留在 Home |
| Atuin | 保留 `~/.config/atuin/config.toml` 直指 Workspace 最终 source 的 link，使 Shell、daemon、登录脚本共用原生发现入口；不设置 `ATUIN_CONFIG_DIR`，key/session/DB/socket 不改址。config set/enable/disable 会修改共享 source；不把 secret 写进 extra_headers |
| tmux | macOS 主配置保留 Home 发现入口，插件 payload 用本机 binman 布局，局部配置直读 Workspace 最终 source；`TMUX_CONF`/`TMUX_CONF_LOCAL` 仅在 tmux server 环境中由原生配置设置，不向全局 Shell 导出。插件仍按软件声明选择安装 |
| IINA / mpv | 保留 `~/.config/mpv/mpv.conf` 直指 macOS source 的 link；IINA 需在高级设置启用自定义配置目录并选择 `~/.config/mpv`，装配不修改其应用偏好。独立 mpv CLI 使用原生默认发现路径；IINA 是否读取须从 GUI 验证 |
| Editor / Trae sandbox | 保留原生发现入口；Code、Trae、Trae CN 直接 link Code 最终 source，两个 sandbox 目标直接 link Workspace `.trae/sandbox.json`，不经过仓库内中转链接 |
| Atuin LaunchAgent | Home 标准 LaunchAgents 目录保留直指仓库 plist 的 link，保证登录发现；bootstrap 仓库路径本身不能替代下次登录的发现入口。plist 用绝对路径，不作 Shell 展开 |

bat 的 `BAT_CONFIG_PATH`、Nix 的 `NIX_USER_CONF_FILES`/`NIXPKGS_CONFIG` 和新版 Bazel
的 `BAZELRC` 尚不能保证覆盖所有脚本、GUI/IDE 入口，继续保留默认文件；Nixpkgs selector
还依赖 impure evaluation。Ruff/mypy/uv 的显式配置选择会改变项目配置发现或合并，不能
机械替代用户默认文件。Kerberos、Vim、tmux 的原生发现入口同样保留；Linux 的
`KRB5CCNAME` 只选择凭据 cache，不是主配置 selector。
不将 `XDG_CONFIG_HOME`、`CODEX_HOME`、`TRAE_HOME`、`T3CODE_HOME` 整体指向仓库；
AI rules/skills 保留逐项发现入口，避免将容器专属内容和可写安装目录一起引入 macOS。

## Tool Default Sources

| 工具 / 设置 | 配置文件与环境入口 | 消费约束 |
| --- | --- | --- |
| npm cache / prefix | 共享 `.npmrc` | 原生展开 `${HOME}`；项目 `.npmrc`、调用方环境与 CLI 按原生优先级覆盖，显式 `--userconfig` 会替换用户文件；macOS 独立 copy 隔离 npm login/config 写入的凭据与用户状态 |
| Homebrew analytics / auto-update | macOS `.config/homebrew/brew.env` | 原生文件使用 `NAME=value`，不支持 Shell 展开；按 system、prefix、user 顺序读取并覆盖已有环境，system priority 开关可让系统文件最后覆盖，见 [原生说明](https://docs.brew.sh/Manpage#environment) |
| Ruff、mypy cache | 共享 `.config/ruff/ruff.toml`、`.config/mypy/config` | 用户文件不自动与项目配置合并：无项目配置时使用 Home cache；有项目配置时由项目决定，未声明 cache 时使用项目默认目录。不给项目强加环境覆盖或配置继承 |
| Conda ToS plugin | Workspace `.config/conda/condarc` | plugin 设置由 Conda plugin context 解析；用户文件只作用于受管用户，不为 root 增加设置；验证只读配置，不触发 ToS 操作 |
| Nix search path | Workspace 用户 `.config/nix/nix.conf` | Nix search path 不展开 `~`，固定 rootfs 用户用绝对路径；用户文件不影响 root 或 macOS 的默认值；不设置 `NIX_PATH` 覆盖原生搜索路径 |
| Kerberos cache name | Workspace `/etc/krb5.conf` 与 Linux `KRB5CCNAME`；macOS `Library/Preferences/edu.mit.Kerberos` | Host 可挂载并遮蔽 Workspace 的系统配置，Shell/Agent/cron 因而保留 secret cache 选择；镜像文件供未被挂载覆盖的消费者使用。macOS 两种实现均读取该用户文件，分别使用 MIT 的 `default_ccache_name` 与 Apple Heimdal 的 `default_cc_name`，无需 Shell 覆盖；不复制 cache 内容 |
| Go proxy | 原生默认值、用户配置或调用方 `GOPROXY` | 不强制默认 proxy；不分发用户 env 文件或设置 `GOENV=off`，用户可通过 `go env -w` 写本机状态 |
| uv system certs | macOS `.config/uv/uv.toml` | 原生 key `system-certs`；项目配置可覆盖用户默认值，`--no-config` 或显式 `--config-file` 可跳过用户文件；Workspace 未声明此平台默认值，不机械增加 |
| Trae seed relay | 共享 `.trae/traecli.toml` 的 `seed_super_relay_enabled` 与 profile 中的 `TRAE_SEED_SUPER_RELAY_ENABLED=true` | 按项目明确要求保留环境声明，作为普通默认值迁移的例外；`.trae-cn` 复用共享 source |

## Service Startup Sources

Service 镜像不参与普通工具环境变量迁移。s6/LaunchAgent 既有环境变量继续由所属
definition 管理，不迁入配置文件，也不在安装或启动脚本中生成配置。

Atuin Server 的 `ATUIN_HOST`、`ATUIN_PORT`、`ATUIN_OPEN_REGISTRATION` 留在归档 s6
definition 与可选 plist，DB URI 仍是凭据输入；不新增 server.toml 或启用归档/可选服务。
pyannote 的 `PYANNOTE_METRICS_ENABLED` 保留在模型运行入口，不修改包内配置或安装流程。

rclone remotes、Paseo 结构化配置与共享 Atuin client 文件继续由原生消费者读取，见下表。

## File Sources

| 当前文件设置 | 保留文件的原因 |
| --- | --- |
| SSH login cwd | Workspace `.zlogin` 在 SSH 交互式登录时读取 s6 保存的 `CODESPACE_OPEN_PATH`，复用已部署的项目打开路径；不放入共享 profile 或 macOS home 分发 |
| bat theme、Conda auto_activate | 分别由共享 `.config/bat/config`、Workspace `.config/conda/condarc` 拥有；不添加环境覆盖 |
| Atuin client settings | 共享 `.config/atuin/config.toml` 由 Shell client、s6 daemon 与 macOS daemon 原生读取；macOS 保留默认路径的单文件 link，不复制 scalar/array 到 profile 或 plist，保留文件 watcher 的修改入口 |
| Nix CLI 默认值 | Workspace `/etc/nix/nix.conf`、macOS `.config/nix/nix.conf` 拥有设置，不反向生成 `NIX_CONFIG` |
| Paseo daemon / features | Workspace `.paseo/config.json` 拥有默认值；不加 `PASEO_LISTEN` 或 feature/relay 环境覆盖，Web UI 保持原生修改能力；密码仍是凭据输入 |
| T3 Code server / provider defaults | Workspace `/etc/t3code/policy.json` 原生固定受管 Codex 入口，提供可覆盖的 model/browser/worktree 默认值，禁止 telemetry 与自更新；不复制到环境。s6 拥有监听与日志输入，控制面 bind 持久化原生 `~/.t3`；与 Paseo 共用 `.codex-profile-llmbox` 的 profile/rules/skills 链接和 Codex 状态，该目录不随 `~/.t3` 持久化。macOS 专属 `.t3/userdata/settings.json` 原生选择 Homebrew Codex 与 `~/workspace/codespace/platform/macos/rootfs/Users/x/.codex-profile-llmbox`，T3 0.1.13 原生展开 `~/`；该目录预先链接本机 LLMBox config、macOS rules 与已安装的 `~/.codex/skills`，skills 不直接链接仓库目录，避免 Codex 安装 `.system` 时写回 source。子目录 `.gitignore` 仅允许声明链接和自身入 Git，排除凭据、会话、数据库及未来运行状态。home-links 仅装配 T3 配置，不额外装配 home profile、不复制凭据或迁移旧 Codex home。Codex 0.172.0 app-server 不接受 `-p`，不能用 T3 的 `launchArgs` 选择 CLI profile；helper 仍读取真实 HOME 的凭据 |
| T3 Code desktop preferences / keybindings | macOS 专属 `.t3/userdata/settings.json` 与 `keybindings.json` 单文件 link；原生读写与 watcher 跟随 symlink target，GUI 偏好修改会写回仓库。`client-settings.json` 独立 copy，原生保存会写入设备和 onboarding 状态，不能链接回 source。0.1.13 没有独立文件 selector，`--base-dir`/`T3CODE_HOME` 会连同凭据和数据库一起改址，不能指向仓库，见 [provider 文档](https://github.com/pingdotgg/t3code/blob/v0.1.13/docs/user/providers-codex.md)。source 只保留偏好和快捷键，不纳入 onboarding、麦克风设备、窗口状态、连接目录、凭据、cache 或会话数据库；新增 provider 的 API key/env secret 不回存来源 |
| rclone remotes | Workspace `/etc/rclone.conf` 由两个 serve definition 的原生 `--config` 读取，不复制 `RCLONE_CONFIG_<REMOTE>_<OPTION>` |
| Git `.gitconfig`、global ignore | macOS 原生入口 include 共享最终来源；`GIT_CONFIG_GLOBAL` 只覆盖继承环境的消费者，`GIT_CONFIG_COUNT/KEY/VALUE` 是 command scope，会压过 repository config，不能将 global defaults 升格成命令覆盖 |
| Starship format/module settings | `STARSHIP_CONFIG` 只选择文件，`STARSHIP_SHELL/SESSION_KEY` 属于运行状态，不表达这些设置 |
| Vim、tmux options、Bazel JVM startup | 原生文件配置；tmux 的插件路径与局部覆盖由自己的配置拥有，通用 Java 环境会影响所有 JVM，不等价 Bazel startup scope；macOS 分发共享 `.bazelrc` |
| Codex / Trae model、permission、features、editor rules 等 | CLI `-c` 是显式覆盖，不存在可编造的 `CODEX_MODEL` 等通用环境 key；按当前 schema 保留文件。Trae telemetry 文件和多条 sink env 并非逐项等价，不能据此虚构文件字段 |
| Codex config / MCP / plugins | `.codex/config.toml` 统一由 Workspace 来源维护，含 CLI 默认值、容器 trust 与 Desktop 偏好；macOS 强制 copy，服务 profile 独立。MCP、插件及额外来源用同文件的 `mcp_servers`、`plugins`、`marketplaces`；不回存凭据、Desktop 注入的运行环境路径和安装记录，见 [schema](https://developers.openai.com/codex/config-schema.json) |
| Codex LLMBox profile / auth | `-p llmbox` 原生读取独立的 `.codex/llmbox.config.toml`；共享模板由 Workspace custom-job 与 [macOS 维护](../../../../platform/macos/maintenance/codex-llmbox.sh) 消费，后者设置当前用户 helper 路径。profile/auth 从 csecret 生成，不作为 home-links 默认配置分发 |
| Trae CLI / customizations | `.trae/traecli.toml` 统一由 Workspace 来源维护，`.trae-cn` 相对链接复用；macOS 两个目标分别强制 copy，`sandbox.json` 共享。`plugin-config.json`、`skill-config.json` 保留区域用户偏好和原生空集合；plugin 只记录 `user_enabled`，不回存派生的 `app_origin_enabled` 或安装/删除记录 |
| Antigravity preferences / MCP | 共享 `.gemini/antigravity-cli/settings.json`、`.gemini/config/config.json` 和 `mcp_config.json` 由 CLI 原生读写；`trustedWorkspaces`、`sidecars`、迁移标记与凭据不回存来源。`--settings` 是会话覆盖，见 [官方说明](https://antigravity.google/docs/cli/settings) |
| Antigravity plugins / manifests | 原生 plugin 目录为 `.gemini/config/plugins/`，以 `plugin.json` 为标记；`plugins.json`、`skills.json` 的 `entries`/`inherits` 只用于额外来源，不创建空清单或复制安装产物，见 [官方说明](https://antigravity.google/docs/plugins?tab=cli#cli-filesystem-location) |
| VS Code / Trae editor settings、keybindings、snippets，Warp、Snipaste | 原生 GUI/user 配置；不以整套 user-data-dir 重定向替代文件入口。editor/Warp UI 可修改 source，Snipaste 独立 copy 隔离本机状态；editor 模板不是已生效的 runtime config。macOS `go.alternateTools.gopls` 是用户选择的 editor command，不属于受管 CLI；headless CI 只核对声明，命令可用性须在 editor 环境验证 |
| SSH client/server、Nginx、sudo、sysctl、FUSE、cron | 专属文件/definition 合同；环境不能等价替代现有安全、连接、服务规则 |
| zsh SSH completion | Workspace home 的 `_ssh_hosts` 由用户 `site-functions` 优先加载，macOS fpath 直指仓库最终目录；复用 Zsh 原生解析流程，以内存拆分替代逐行 here-string，不缓存 Host 列表。两端 `.zshrc` 用零元素 `hosts` style 避免通用主机匹配后提前返回；远程目标只补全 `hosts`，不枚举本机 `user@`，显式 `user@host` 和 `-l` 仍可用。其他命令的主机补全不受影响 |
| Podman containers/storage/registries/policy/mounts | `CONTAINERS_*_CONF` 是 selector；`STORAGE_DRIVER` 会忽略文件中的 storage options，不能为补齐配置破坏 storage 合同 |
| Nixpkgs `config.nix` 的包集合设置 | Nix evaluation 配置，不是 Nix CLI scalar settings；如 allowUnfree 的环境入口需要 evaluation 显式 impure，与持久 evaluation 默认不等价 |

### macOS Copy Exceptions

以下 case 经逐项 review 保留 copy，每次维护覆盖目标；其他配置优先原生直读，必要
Home 发现入口直接 link 最终来源。copy 隔离 source 写入，不代表重新装配会保留副本状态。

| 声明目标 | copy 必要性 |
| --- | --- |
| `.npmrc` | npm login/config 会写入 registry token，不能写回 source |
| `.snipaste/config.ini` | 同文件保存 last_save_folder、first_run、read_tips 等本机状态；原生 --config 也会修改所选文件，不能直指 source |
| `.gemini/antigravity-cli/settings.json` | agy 写入本机 `trustedWorkspaces` |
| `.gemini/config/config.json` | `agy plugin enable/disable` 原子替换文件，会把 symlink 换成普通文件，且运行期会写入本机 `sidecars` 状态与迁移标记 |
| `.gemini/config/mcp_config.json` | `agy mcp add` 可写入认证 headers |
| `.codex/config.toml` | `codex mcp add` 可写入凭据，信任目录与 Desktop 安装状态也在同文件 |
| `.t3/userdata/client-settings.json` | T3 Desktop 原生保存完整 client settings，包含 onboarding 标记和本机麦克风设备，不能回写仓库来源 |
| `.trae/traecli.toml`、`.trae-cn/traecli.toml` | CLI 将本机项目 trust 与 MCP 配置写入同文件 |
| `.trae/plugin-config.json`、`.trae-cn/plugin-config.json` | 原生插件管理写入本机派生的 `app_origin_enabled` |
| `.trae/skill-config.json`、`.trae-cn/skill-config.json` | 原生 skill 管理写入 `managedSkills`、`deletedSkills` 安装/删除状态 |

## Environment-Only Boundaries

uv 的 tool/runtime 安装目录由 `UV_TOOL_DIR`、`UV_TOOL_BIN_DIR`、
`UV_PYTHON_INSTALL_DIR`、`UV_PYTHON_BIN_DIR` 控制，当前 uv settings/schema 没有文件等价
key。`CARGO_HOME`、`RUSTUP_HOME`、`JAVA_HOME`、`CUDA_HOME`、`LD_LIBRARY_PATH`、
`PATH`、XDG、`HOME`、临时目录与 Workspace/session/proxy 是发现或进程环境合同，不
编造对应配置文件。Buildah isolation 保留原生环境入口。
Trae 独立 trace/feedback sink 变量在两端同步，没有已核实文件 key 的项
保持 env-only；不能把多个 sink 合并为一个 endpoint 并声称等价。

token、password、Atuin DB URI、动态 auth/session 文件按凭据流程维护，不因补文件把 secret
存入受管明文。Artifact manifests、lock、schema、AI rules/skills、安装参数和显式服务
command arguments 不属于用户工具默认值的镜像配置，不机械为每个字段增加环境变量。

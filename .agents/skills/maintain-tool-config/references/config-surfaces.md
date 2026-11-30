# Config Surfaces

维护现有工具默认值时的能力边界。配置来源拥有实际值，本文件只记录映射与限制；工具
升级或新增设置仍须核实当前原生能力。设置类型的选择流程见 [Skill](../SKILL.md)。Workspace home 指
`platform/container/workspace/rootfs/home/x`，macOS home 指
`platform/macos/rootfs/Users/x`。WSL 继承 Workspace，不另维护共享副本。
工具环境来自共享 [app.sh](../../../../platform/container/workspace/rootfs/etc/profile.d/app.sh)；
Shell 职责见 [Workspace](../../../../platform/container/workspace/AGENTS.md)，
装配与 copy 例外见 [macOS](../../../../platform/macos/AGENTS.md)。

## Existing Environment Sources

| 工具 / 设置 | 配置文件与环境入口 | 消费约束 |
| --- | --- | --- |
| npm cache | `NPM_CONFIG_CACHE` | `.npmrc` 会由 npm login/config 写入凭据/用户状态，不补 cache 文件副本；prefix 仍由原有文件拥有 |
| Ruff、mypy cache | 共享 `.config/ruff/ruff.toml`、`.config/mypy/config`；`RUFF_CACHE_DIR`、`MYPY_CACHE_DIR` | 环境覆盖文件；项目选择不同 cache 时同时覆盖项目环境 |
| Conda ToS plugin | Workspace `.config/conda/condarc`；`CONDA_PLUGINS_AUTO_ACCEPT_TOS` | plugin 设置由 Conda plugin context 解析；测试只读设置，不触发 ToS 操作 |
| Nix search path | Workspace 用户 `.config/nix/nix.conf`；`NIX_PATH` | Nix search path 不展开 `~`，固定 rootfs 用户用绝对路径；其余 Nix 默认值只维护原生文件 |
| Kerberos cache name | Workspace `/etc/krb5.conf`、macOS `Library/Preferences/edu.mit.Kerberos`；`KRB5CCNAME` | MIT 用 `default_ccache_name`，Apple Heimdal 用 `default_cc_name`；两端均指定 `FILE:` 类型，不复制 cache 内容 |
| Go proxy | 原生默认值、用户配置或调用方 `GOPROXY` | 不强制默认 proxy；不分发用户 env 文件或设置 `GOENV=off`，用户可通过 `go env -w` 写本机状态 |
| uv system certs | macOS `.config/uv/uv.toml`；`UV_SYSTEM_CERTS` | 原生 key `system-certs`；Workspace 未声明此平台默认值，不机械增加 |
| Trae seed relay | 共享 `.trae/traecli.toml`；`TRAE_SEED_SUPER_RELAY_ENABLED` | 当前 CLI 使用带 `TRAE_` 前缀的变量；`.trae-cn` 复用共享 source |

## Service Startup Sources

Atuin Server 的 `ATUIN_HOST`、`ATUIN_PORT`、`ATUIN_OPEN_REGISTRATION` 留在归档 s6
definition 与可选 plist，DB URI 仍是凭据输入；配置维护不启用归档或可选服务。

rclone remotes、Paseo 结构化配置与共享 Atuin client 文件继续由原生消费者读取，见下表。

## File Sources

| 当前文件设置 | 保留文件的原因 |
| --- | --- |
| SSH login cwd | Workspace `.zlogin` 在 SSH 交互式登录时读取 s6 保存的 `CODESPACE_OPEN_PATH`，复用已部署的项目打开路径；不放入共享 profile 或 macOS home 分发 |
| npm prefix、bat theme、Conda auto_activate | 分别由共享 `.npmrc`、`.config/bat/config`、Workspace `.config/conda/condarc` 拥有；不添加环境覆盖；macOS `.npmrc` 按平台指南安装独立副本 |
| Atuin client settings | 共享 `.config/atuin/config.toml` 由 Shell client、s6 daemon 与 macOS daemon 原生读取；不复制 scalar/array 到 profile 或 plist，保留文件 watcher 的修改入口 |
| Nix CLI 默认值 | Workspace `/etc/nix/nix.conf`、macOS `.config/nix/nix.conf` 拥有设置，不反向生成 `NIX_CONFIG` |
| Paseo daemon / features | Workspace `.paseo/config.json` 拥有默认值；不加 `PASEO_LISTEN` 或 feature/relay 环境覆盖，Web UI 保持原生修改能力；密码仍是凭据输入 |
| T3 Code server / provider defaults | Workspace `/etc/t3code/policy.json` 原生固定受管 Codex 入口，提供可覆盖的 model/browser/worktree 默认值，禁止 telemetry 与自更新；不复制到环境。s6 拥有监听与日志输入，控制面 bind 持久化原生 `~/.t3`；与 Paseo 共用 `.codex-profile-llmbox` 的 profile/rules/skills 链接和 Codex 状态，该目录不随 `~/.t3` 持久化。macOS 专属 `.t3/userdata/settings.json` 原生选择 Homebrew Codex 与 `~/workspace/codespace/platform/macos/rootfs/Users/x/.codex-profile-llmbox`，T3 0.1.13 原生展开 `~/`；该目录预先链接本机 LLMBox config、macOS rules 与已安装的 `~/.codex/skills`，skills 不直接链接仓库目录，避免 Codex 安装 `.system` 时写回 source。子目录 `.gitignore` 仅允许声明链接和自身入 Git，排除凭据、会话、数据库及未来运行状态。home-links 仅装配 T3 配置，不额外装配 home profile、不复制凭据或迁移旧 Codex home。Codex 0.172.0 app-server 不接受 `-p`，不能用 T3 的 `launchArgs` 选择 CLI profile；helper 仍读取真实 HOME 的凭据 |
| T3 Code desktop preferences / keybindings | macOS 专属 `.t3/userdata/settings.json` 与 `keybindings.json` 单文件 link；原生读写与 watcher 跟随 symlink target，GUI 偏好修改会写回仓库。`client-settings.json` 独立 copy，原生保存会写入设备和 onboarding 状态，不能链接回 source。0.1.13 没有独立文件 selector，`--base-dir`/`T3CODE_HOME` 会连同凭据和数据库一起改址，不能指向仓库，见 [provider 文档](https://github.com/pingdotgg/t3code/blob/v0.1.13/docs/user/providers-codex.md)。source 只保留偏好和快捷键，不纳入 onboarding、麦克风设备、窗口状态、连接目录、凭据、cache 或会话数据库；新增 provider 的 API key/env secret 不回存来源 |
| rclone remotes | Workspace `/etc/rclone.conf` 由两个 serve definition 的原生 `--config` 读取，不复制 `RCLONE_CONFIG_<REMOTE>_<OPTION>` |
| Git `.gitconfig`、身份 include、global ignore | `GIT_CONFIG_COUNT/KEY/VALUE` 是 command scope，会压过 repository config；不能将所有 global defaults 升格成命令覆盖。现有 pull/LFS/ignore/log/useConfigOnly/safe 设置无等价 global-default 环境入口 |
| Starship format/module settings | `STARSHIP_CONFIG` 只选择文件，`STARSHIP_SHELL/SESSION_KEY` 属于运行状态，不表达这些设置 |
| Vim、tmux options、Bazel JVM startup | 原生文件配置；`TMUX_CONF_LOCAL` 只选择文件，通用 Java 环境会影响所有 JVM，不等价 Bazel startup scope；macOS 分发共享 `.bazelrc` |
| Codex / Trae model、permission、features、editor rules 等 | CLI `-c` 是显式覆盖，不存在可编造的 `CODEX_MODEL` 等通用环境 key；按当前 schema 保留文件。Trae telemetry 文件和多条 sink env 并非逐项等价，不能据此虚构文件字段 |
| Codex config / MCP / plugins | `.codex/config.toml` 统一由 Workspace 来源维护，含 CLI 默认值、容器 trust 与 Desktop 偏好；macOS 强制 copy，服务 profile 独立。MCP、插件及额外来源用同文件的 `mcp_servers`、`plugins`、`marketplaces`；不回存凭据、Desktop 注入的运行环境路径和安装记录，见 [schema](https://developers.openai.com/codex/config-schema.json) |
| Codex LLMBox profile / auth | `-p llmbox` 原生读取独立的 `.codex/llmbox.config.toml`；共享模板由 Workspace custom-job 与 [macOS 维护](../../../../platform/macos/maintenance/codex-llmbox.sh) 消费，后者设置当前用户 helper 路径。profile/auth 从 csecret 生成，不作为 home-links 默认配置分发 |
| Trae CLI / customizations | `.trae/traecli.toml` 统一由 Workspace 来源维护，`.trae-cn` 相对链接复用；macOS 两个目标分别强制 copy，`sandbox.json` 共享。`plugin-config.json`、`skill-config.json` 保留区域用户偏好和原生空集合；plugin 只记录 `user_enabled`，不回存派生的 `app_origin_enabled` 或安装/删除记录 |
| Antigravity preferences / MCP | 共享 `.gemini/antigravity-cli/settings.json`、`.gemini/config/config.json` 和 `mcp_config.json` 由 CLI 原生读写；`trustedWorkspaces`、`sidecars`、迁移标记与凭据不回存来源。`--settings` 是会话覆盖，见 [官方说明](https://antigravity.google/docs/cli/settings) |
| Antigravity plugins / manifests | 原生 plugin 目录为 `.gemini/config/plugins/`，以 `plugin.json` 为标记；`plugins.json`、`skills.json` 的 `entries`/`inherits` 只用于额外来源，不创建空清单或复制安装产物，见 [官方说明](https://antigravity.google/docs/plugins?tab=cli#cli-filesystem-location) |
| VS Code / Trae editor settings、keybindings、snippets，Warp、Snipaste、mpv | 原生 GUI/user 配置，Shell 变量不表达这些选项；editor 模板不是已生效的 runtime config。macOS `go.alternateTools.gopls` 是用户选择的 editor command，不属于受管 CLI；headless CI 只核对声明，命令可用性须在 editor 环境验证 |
| SSH client/server、Nginx、sudo、sysctl、FUSE、cron | 专属文件/definition 合同；环境不能等价替代现有安全、连接、服务规则 |
| zsh SSH completion | Workspace home 的 `_ssh_hosts` 由两端用户 `site-functions` 优先加载，macOS 单文件 link；复用 Zsh 原生解析流程，以内存拆分替代逐行 here-string，不缓存 Host 列表。两端 `.zshrc` 用零元素 `hosts` style 避免通用主机匹配后提前返回；远程目标只补全 `hosts`，不枚举本机 `user@`，显式 `user@host` 和 `-l` 仍可用。其他命令的主机补全不受影响 |
| Podman containers/storage/registries/policy/mounts | `CONTAINERS_*_CONF` 是 selector；`STORAGE_DRIVER` 会忽略文件中的 storage options，不能为补齐配置破坏 storage 合同 |
| Nixpkgs `config.nix` 的包集合设置 | Nix evaluation 配置，不是 Nix CLI scalar settings；如 allowUnfree 的环境入口需要 evaluation 显式 impure，与持久 evaluation 默认不等价 |

### macOS Copy Exceptions

以下 case 经逐项 review 保留 copy，每次维护覆盖目标；其余 home 配置默认 link。

| 声明目标 | copy 必要性 |
| --- | --- |
| `.npmrc` | npm login/config 会写入 registry token，不能写回 source |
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
编造对应配置文件。Homebrew analytics/auto-update 开关和 Buildah isolation 同样保留
原生环境入口。Trae 独立 trace/feedback sink 变量在两端同步，没有已核实文件 key 的项
保持 env-only；不能把多个 sink 合并为一个 endpoint 并声称等价。

token、password、Atuin DB URI、动态 auth/session 文件按凭据流程维护，不因补文件把 secret
存入受管明文。Artifact manifests、lock、schema、AI rules/skills、安装参数和显式服务
command arguments 不属于用户工具默认值的镜像配置，不机械为每个字段增加环境变量。

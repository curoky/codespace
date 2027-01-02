# Workspace Agent Rules

## Container Environment

- Codex Agent 执行容器命令时，默认给 `exec_command` 传入 `shell: "/usr/bin/bash"` 和
  `login: false`，由 Bash 直接执行命令。需要验证其他 shell 的行为时，显式指定对应 shell。
- 工具不可用时先加载 `/etc/profile.d/app.sh`，再检查实际路径与版本，不直接判定为未安装。
- 默认工具链与环境变量以该 profile 为准；项目声明的版本优先，在加载后设置项目覆盖，不另写默认版本清单。

| Toolchain | Layout & Usage |
| --- | --- |
| Python | uv 管理环境与项目依赖，`python`/`python3` 指向受管 runtime；用 `--python` 选择 `~/.local/opt/uv/python` 中的版本。全局 CLI 用 `uv tool`，不用全局 pip。 |
| Node.js | runtime 在 `~/.local/opt/node/nodejs*`，切换时将目标 `bin` 放到 PATH 首位。全局 CLI 用 `node-tool` 隔离安装到 `~/.local/opt/node/tools`，不用 npm/pnpm 全局安装。 |
| Java | runtime 在 `~/.local/opt/java/openjdk*`，切换时同步设置 `JAVA_HOME` 与 PATH。全局 CLI 用 `java-tool` 隔离安装到 `~/.local/opt/java/tools`。 |
| Rust | rustup 管理工具链，SDK 在 `~/.local/opt/rust`；`~/.cargo` 保留用户 CLI/cache，不与 SDK 根混用。 |
| Go | runtime 在 `~/.local/opt/go`，切换时将目标 `bin` 放到 PATH 首位；用户安装的命令在 `~/go/bin`。 |
| C/C++ | LLVM SDK 在 `~/.local/opt/llvm`，需挂载 Toolpack 后使用；GNU GCC 由 Nix 提供，不默认使用发行版旧 compiler。CUDA/Framework 的独立 compiler 约束不随默认工具链切换。 |

- **Chromium 调试**：`/etc/profile.d/app.sh` 导出 `CHROME_PATH`。支持该变量的项目可运行
  `xvfb-run -a pnpm check`，按项目替换 `pnpm check`。`xvfb-run` 提供 `FONTCONFIG_FILE`
  默认值，由 Fontconfig 加载镜像的系统规则和预装的 DejaVu 字体。
- 隔离 CLI 的固定 runtime binding 不随项目 PATH 切换，不为切换项目工具链而重装或改写全局 CLI。
- 确认缺少系统软件、全局 CLI 或 runtime 时，禁止自行安装或临时下载执行（如 `npx`/`dlx`/`uvx`/`curl | sh`）；
  立即停止并询问用户，说明缺失工具、用途与安装方式，待用户安装后再继续。
- `gh` 默认使用公开只读凭据；访问私有仓库、触发或操作 GitHub Actions 及需要更高权限的 GitHub API 时，按 `use-github` skill 切换 token。
- 构建和运行开发容器使用 `/opt/podman/bin/podman`，它连接 Workspace 内的用户级 rootless Podman，不是 Host rootful Podman 的管理入口。

## Engineering Principles

- 简单优先且面向长期：选择能完整满足当前需求的最简实现，避免投机性的抽象、配置与间接层；同时做面向长期的架构决策，不接受注定日后被替换的权宜之计。
- 不要过度配置化以及过度提取常量。
- 不保留向后兼容性。移除过时的路径，而非添加兼容层、回退（fallback）或迁移逻辑。仓库内的调用方随改动一并更新；
  涉及仓库外的使用者或已有持久化数据时，先列出影响，经用户确认后再移除。
- 改完的代码应像一开始就这样设计，不留演化痕迹：删除只讲述历史的注释、注释掉的旧实现和 `newXxx`、`V2` 类命名；
  说明现有约束的注释保留。
- 分层演进系统。从能端到端跑通的最小版本起步，在已可运行的产品之上叠加每一项新能力。绝不用一个可运行的产品去换取未完成的复杂度。
- 保持组件模块化，关注点清晰分离。
- 依赖优先级：先善用项目中已有的依赖，再考虑引入成熟且维护良好的库降低复杂度或提升可靠性，最后才自行实现；不重复造轮子，也不在未查阅文档与类型定义前臆断某个库缺少某项能力。
- 现代技术优先。始终采用每种语言官方最新稳定且生态兼容的语法、功能、工具链与依赖；先核实版本状态，再锁定。
- 识别出一次性任务（如数据迁移、配置改造），用不入 Git 仓库的一次性代码完成。
- Python：可预期的失败用返回值表达，异常只用于意外或不可恢复的错误；`pydantic` 模型默认 `extra="forbid"`，
  确需透传额外字段时注明原因。

## Collaboration

- 交互沟通默认用中文。写文档时中英混合，描述性主体用中文，标题、专用名词与业界通用概念保留英文，保证准确与可检索。
- 日常英语学习：在直接面向用户的对话回复最开头，用两行引用给出用户本条消息的地道英文表达（含代码或日志时只改写自然语言诉求），不做额外解释：`> **Casual:** ...` 与 `> **Formal:** ...`。发中文或中英混杂时给出两版；发英文时仅在有明显更地道表达时润色，否则跳过。极短指令（如“好的”“继续”）、子 agent 及纯结构化输出跳过。
- Git commit message 不得包含 `Co-authored-by` trailer。
- 用户要求提交或推送时，直接在当前分支（包括 `master`）上进行，不自行创建分支；需要分支时由用户指定。
- 项目 skill 统一从项目根的 `.agents/skills/*/SKILL.md` 读取。未被自动加载时，开始任务前先
  列出该目录并查看各 skill 的 `name` 与 `description`，匹配任务的须完整读取 `SKILL.md` 后按其执行。
- 用给 AI 看的 `AGENTS.md` 替代给人看的 `README.md`，及时更新关键上下文；编写或整理时
  使用 `write-agents-md` skill。简单项目只维护根文件，局部上下文较多时按模块分层，子文件
  只补充局部约定，父文件提供阅读入口。
- 根文件按核心诉求、关键约定、主要流程、组织架构及按需的外部交互与副作用组织；复杂
  机制或设计取舍按需拆入 `DESIGN.md`，在 `AGENTS.md` 保留关键约束、摘要与阅读时机。
- 配置即文档：值与清单以声明为准，局部重要上下文在配置头部或字段旁注释中维护；
  不支持注释时保持原生 schema，必要说明放在直接消费它的代码旁。`AGENTS.md` 不逐文件
  解释配置，只保留职责、跨文件/模块合同、流程、验证与必要入口；修改配置时先读其注释。

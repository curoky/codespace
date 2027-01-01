---
name: "upgrade-toolchain"
description: "把指定项目的工具链（编译器与 runtime 版本、包管理与构建、format、lint、类型检查、测试、漏洞扫描、git hook、任务入口）升级到统一的现代化规范，或为新项目初始化工具链。当用户搭建新项目、初始化工具链，要求升级、统一、替换或现代化项目工具链，或查询某语言该用什么工具时调用；不用于重构业务代码、选择或升级业务依赖。"
---

# Upgrade Toolchain

下表是各语言工具链选型的唯一来源，只列默认值；命中[语言场景](#语言场景)时以场景说明为准。

表中的版本核实于 2027-01，只写到 minor，落地时锁定其最新 patch。执行前到官方发布页核实：已有更新的稳定版
（Node.js、Java 看 LTS）时采用新版，并提示用户更新本表。C++ 标准不随新标准发布自动提升，由用户决定。工具本身同样取最新稳定版，不凭记忆填写。

## 选型表

| 语言 | 编译器 / Runtime 与标准 | 版本锁定 | 包管理 / 构建 | Format | Lint | 类型 / 静态分析 | 测试 | 漏洞扫描 | 被替换的旧工具 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Python | CPython 3.15 | `.python-version` | `uv` + `uv_build`，`uv.lock` | `ruff format` | `ruff check` | `ty check --error-on-warning` | `pytest` | `uv audit` | pip-audit、pip / poetry / pipenv / conda、setup.py、black、isort、flake8、pylint、mypy、pyright |
| JS / TS | Node.js 26（Active LTS），TypeScript 7.1，ESM | `.nvmrc` + `packageManager` | `pnpm`，`pnpm-lock.yaml`；应用用 `vite` 或框架自带构建，库用 `tsdown` | `oxfmt` | `oxlint --type-aware`（配 `oxlint-tsgolint`） | `tsc --noEmit`，`strict` | `vitest` | `pnpm audit` | npm / yarn、prettier、eslint、jest、webpack、tsup、ts-node / tsx（改用 Node 原生运行 TS） |
| Go | Go 1.27 | `go.mod` 的 `go` + `toolchain` | `go mod`，开发工具用 `tool` directive | `golangci-lint fmt`（`goimports`） | `golangci-lint` v2 | `go vet` | `go test -race` | `govulncheck` | dep / vendor、`tools.go`、golint、独立 staticcheck |
| Rust | Rust 1.101，edition 2024 | `rust-toolchain.toml` | `cargo`，`Cargo.lock` | `cargo fmt` | `cargo clippy -- -D warnings` | 编译器 | `cargo nextest run` + `cargo test --doc` | `cargo deny check` | cargo-audit |
| C++ | C++23；Clang 23 或 GCC 16 | `.bazelversion` + 固定 compiler toolchain | `Bazel` bzlmod，`MODULE.bazel.lock` | `clang-format` | `clang-tidy` | `-Wall -Wextra -Wpedantic`，ASan / UBSan / TSan config | `Catch2`，`bazel test` | — | Makefile、Bazel WORKSPACE、cpplint |
| Swift | Swift 6.4，language mode 6 | `.swift-version` + `swift-tools-version` | `SwiftPM`，`Package.resolved` | `swift format` | `SwiftLint` | Swift 6 mode，strict concurrency | Swift Testing | — | CocoaPods、Carthage、SwiftFormat、XCTest |
| Java | Java 25（LTS） | `maven.compiler.release` + Maven wrapper | `Maven` | `Spotless`（google-java-format） | `Error Prone` | `NullAway` | `JUnit` | `osv-scanner` | Checkstyle、PMD、JUnit 4 |
| Shell | Bash 5.3 | shebang 声明 dialect | — | `shfmt -i 2 -ci` | `shellcheck -x` | — | `bats` | — | — |
| Markdown | — | — | — | `rumdl fmt` | `rumdl check` | — | — | — | markdownlint、markdownlint-cli2、prettier |

跨语言统一：

| 用途 | 工具 | 被替换的旧工具 |
| --- | --- | --- |
| 任务入口 | `go-task`（`Taskfile.yaml`），提供 `format`、`check`、`test` | Makefile、`scripts/*.sh` 包装、`just` |
| Git hook | `lefthook`，`pre-commit` 只对暂存文件跑 format 与 lint | husky、lint-staged、pre-commit |
| CI | 直接调用 `task` 入口，不另写一套命令 | workflow 内重复的检查命令 |

## 语言场景

通用：对外发布的库按承诺的支持范围声明最低版本，并在 CI 验证该版本；表中版本只用于开发与构建。
关键依赖尚不支持表中版本时，用它支持的最新版本，并在版本配置旁注明阻塞原因。

### Python

- **conda 包**：依赖只在 conda 提供的包时用 `pixi`，提交 `pixi.lock`，不用 conda / mamba。
- **原生扩展**：`uv_build` 只支持纯 Python；Rust 扩展用 `maturin`，C++ 扩展用 `scikit-build-core`。
- **PyTorch / CUDA**：在 `pyproject.toml` 用 `tool.uv.index` 与 `tool.uv.sources` 绑定对应 CUDA 的 index，
  不靠安装命令的参数。
- **单文件脚本**：用 PEP 723 inline metadata 声明依赖，以 `uv run` 执行，不建项目。
- **mypy 插件**：项目依赖插件时，先确认 `ty` 能覆盖，否则保留 mypy。

### JS / TS

- **Vite+**：已用 `vp` 的项目沿用，它集成的就是表中这些工具，不拆回独立安装。
- **ESLint 自定义插件**：无法迁移时保留 ESLint；TypeScript 停在 typescript-eslint 支持的最新版本。
- **既有 Biome 或 Bun 项目**：沿用，不为统一而迁移。
- **Vue / Svelte / Astro**：`tsc` 不检查单文件组件，改用 `vue-tsc`、`svelte-check`、`astro check`；
  它们跟进 TypeScript 较慢，TypeScript 停在检查器支持的最新版本（核实时 `astro check` 只到 6.x）。
- **直接运行 TS**：Node.js 只支持可擦除语法，开启 `erasableSyntaxOnly`；用到 `enum`、`namespace` 的代码
  改写前继续用 `tsx`。
- **零依赖 Node 库**：测试可用内置 `node:test`。

### Go

- **库**：`go.mod` 的 `go` 写最低支持版本，不随表升级。
- **静态二进制**：用 `CGO_ENABLED=0` 构建；`go test -race` 需要 cgo，两者分开执行。
- **多平台发布**：用 `goreleaser`。
- **代码生成**：生成器用 `tool` directive 锁定，CI 重新生成并检查无 diff。

### Rust

- **库**：用 `rust-version` 声明 MSRV。
- **Workspace**：版本、依赖与 lint 集中在 `[workspace.package]`、`[workspace.dependencies]`、`[workspace.lints]`。
- **Nightly**：确有必要时在 `rust-toolchain.toml` 锁定日期，并注明依赖的特性。
- **`unsafe`**：含非平凡 `unsafe` 的 crate 用 Miri 跑相关测试。

### C++

- **既有 CMake 项目**：默认保留，改用 CMakePresets + Ninja；迁移 Bazel 须先确认。
- **既有 GoogleTest 项目**：沿用，不迁移到 Catch2。
- **CUDA**：host compiler 与 C++ 标准以所用 CUDA Toolkit 的支持范围为准，不随表升级。
- **Apple 平台**：用 Xcode 自带 Clang。
- **MSVC**：警告选项用 `/W4`。
- **旧 glibc**：用目标最低版本的 sysroot 构建，不依赖构建机的系统库。
- **Sanitizer**：ASan 与 TSan 不能同时启用，分成独立 config。

### Swift

- **Apple app**：用 `xcodebuild`；大型多 target 工程可用 `Tuist` 生成项目。
- **单文件工具**：直接用 `swiftc -swift-version 6 -strict-concurrency=complete`，不为此建 Package。
- **并发设置**：SwiftPM 没有总开关，在 target 的 `swiftSettings` 逐项配置。UI 与可执行 target 用
  `.defaultIsolation(MainActor.self)`；另外启用 `NonisolatedNonsendingByDefault` 与 `InferIsolatedConformances`
  两个 upcoming feature。需要离开当前 actor 并行执行的函数标 `@concurrent`。
- **性能与 UI 测试**：继续用 XCTest。
- **仅支持 CocoaPods 的依赖**：没有 SwiftPM 替代前保留，并注明原因。

### Java

- **既有 Gradle 与 Android 项目**：沿用 Gradle，统一到 Kotlin DSL、wrapper、version catalog 和 `gradle.lockfile`。
- **旧版运行环境**：用较新的 JDK 构建，以 `maven.compiler.release` 指定目标版本。
- **Error Prone**：须运行在 JDK 21 以上，所需的 `--add-exports` 写入 `.mvn/jvm.config`。

### Shell

- **无法保证 Bash 版本**：macOS 自带 Bash 3.2，精简容器可能只有 `sh`；这类脚本用 POSIX `sh`。
- **无扩展名脚本**：按扩展名匹配会漏掉，在 `Taskfile.yaml` 和 hook 中显式列出。
- **Zsh**：`shellcheck` 不支持，用 `zsh -n` 检查语法，format 用 `shfmt -ln zsh`。

### Markdown

- **既有 markdownlint 配置**：用 `rumdl import` 转换。
- **中文文档**：默认 80 字符行宽误报多，在 `.rumdl.toml` 关闭 MD013。
- **生成的文档**：排除在 format 和 lint 之外。

## 流程

1. **盘点**：查 manifest、lock、工具配置、Git hook、CI、Dockerfile、编辑器配置和文档，
   列出项目实际涉及的语言与各维度现状。
2. **对照**：只处理项目涉及的语言，给出「现状 → 目标」差距。表中没有的语言或维度沿用项目现状，
   不为填满表格而加工具；项目已写明理由的例外予以保留。
3. **确认**：替换构建系统（如 CMake → Bazel）、迁移测试框架、跨版本升级 runtime 或语言标准、提升对外支持的
   最低版本，成本高或影响部署与使用者，先与用户对齐。其余直接做。
4. **替换**：逐个维度进行，每步保持项目可用。新工具接入时同步删除旧工具的依赖、配置、lock、
   忽略注释，并更新 hook、CI 和文档，不留两套并行。迁移仍有意义的旧规则，其余用工具默认值。
5. **验证**：从干净安装开始跑通 `check` 与 `test`，并搜索旧工具名确认无残留。

## 约束

- 不改业务行为。新工具报出的问题，机械性的直接修；会影响行为的列出并交用户决定。
- 除场景说明列出的规则外，不靠全局关闭规则或批量 ignore 换取通过；必要的忽略限定到具体规则和位置并写明原因。
- 全仓格式化的改动与配置改动分开，便于 review。

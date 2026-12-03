# Shared Tools

## Scope

维护 Workspace 与 macOS 共用的 CLI。平台负责选版本、安装路径与启用；
这里维护工具本身的接口、数据和失败语义。

## CLI Installers

- [node-tool](node-tool/) 和 [java-tool](java-tool/) 拥有隔离布局与 launcher，
  pnpm/Coursier 负责解析、下载和 cache。payload 可搬迁，固定 runtime 路径必须仍可用；
  不随项目 PATH 切换，不写 profile 或安装 runtime。包名/命令冲突即失败，不覆盖或并发写入；
  发布前失败保留旧安装，发布后 launcher 失败可能留下不完整安装。
- Node 从安装结果的 `package.json#bin` 发现命令，保留 scoped 布局。
  pnpm lifecycle scripts 按包授权，其副作用不限于安装目录。
- Java 保留 Coursier 排序的完整 classpath，不依赖运行期 cache；显式 URL 校验 SHA-256，
  解包拒绝路径逃逸、链接和特殊 entry。固定 JDK 与 inherit-java 互斥；Toolpack 复用主镜像 JDK。

## Credentials

- [Csecret](csecret/csecret.sh) 离线读取平铺字符串对象；`get` 只输出值，不落地明文。
  key 仅经内存/stdin 传给 GPG；显式 decrypt 写明文，encrypt 不删除明文。
  同目录 staging 成功才替换目标；明文和 key 不入 Git 或镜像。
  更新按 [use-secrets](../remote/workspace/rootfs/home/x/.codex/skills/use-secrets/SKILL.md) 显式分发。
- [Codex LLMBox](codex-llmbox/) 只负责 OAuth、离线 token helper 与模型目录。
  helper 不续期，显式 login 原子发布凭据，不改 secret store。login/helper 使用同一真实 HOME，
  不跟随 CODEX_HOME/XDG；平台负责 [profile](../remote/workspace/rootfs/home/x/.codex/llmbox.config.toml.template) 初始化。
  token 只到 stdout，日志和错误不得包含原始凭据。

## Validation

Go 工具运行 `go -C tools test -race ./...`。安装器变更用原生 resolver 验证安装、binding、
搬迁与冲突，覆盖受影响的 macOS/Workspace/Toolpack 入口。Csecret 用非敏感临时数据验证
真实 GPG/CLI；LLMBox fixture 不证明真实授权或模型权限，平台入口变更覆盖原生 token 消费。

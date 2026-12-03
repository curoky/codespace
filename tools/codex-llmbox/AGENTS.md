# Codex LLMBox

## Scope

为原生 Codex 提供 OAuth、离线 token helper 与模型目录；入口读 [main.go](main.go)/
[Taskfile](Taskfile.yaml)。不生成/解密 profile、不启动 Codex/浏览器、不代发推理。

## Key Contracts

- 工具与 Codex 读取同一 [profile](../../remote/workspace/rootfs/home/x/.codex/llmbox.config.toml.template)，
  初始化由平台消费者拥有。login/helper 使用同一真实 HOME，不跟随 CODEX_HOME/XDG 改址。
- token helper 完全离线，不续期；过期前显式 login。独立 app-server 使用自身配置，
  登录成功不代表模型权限，不添加通用归一化/校验层。
- OAuth 原子发布私有凭据，失败保留旧文件；提示/错误到 stderr，token 到 stdout，
  不泄露原始响应或凭据，不修改 secret store，发布后的输出失败不 rollback。

HTTP/TLS fixture 只证明协议/文件/输出，不证明真实授权或模型权限；image 变化验证
codex-llmbox-init 直接写入、profile 和原生 token helper 消费。

# Codex LLMBox

## Scope

为原生 Codex 提供 OAuth Device Flow 登录和离线 token helper；由平台装配
[profile](../../remote/workspace/rootfs/home/x/.codex/llmbox.config.toml.template)。
模型目录由 Codex 原生读取，可用
`CODEX_HOME="$HOME/.codex-profile-llmbox" codex debug models` 检查。

## Key Contracts

- login/helper 使用同一真实 HOME，不随 CODEX_HOME/XDG 重定位。helper 不续期，须显式 login。
- OAuth issuer 和 client ID 仅由 login 从 `csecret` 读取；Codex profile 不携带登录参数，
  token helper 不调用 `csecret`。
- login 原子发布凭据，不改 secret store；原始 token 只到 stdout，日志和错误不输出原始凭据。

运行 `go -C tools test -race ./codex-llmbox`。Fixture 不证明真实授权或模型权限；平台入口变化
验证原生 token 消费，不以登录成功代替推理验证。

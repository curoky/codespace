# Rust

| 场景 | 默认 | 何时换用 | 已过时 |
| --- | --- | --- | --- |
| CLI | `clap`（derive） | | `structopt` |
| 错误 | 应用用 `anyhow`，库用 `thiserror` | | `failure`、`error-chain` |
| 异步 runtime | `tokio` | | `async-std` |
| 数据并行 | `rayon` | | |
| 序列化 | `serde` + `serde_json` | | |
| TOML | `toml` | 需要保留格式回写时用 `toml_edit` | |
| YAML | `serde-saphyr` | | `serde_yaml` 及其 fork |
| HTTP 客户端 | `reqwest` | 同步小工具用 `ureq` | |
| Web 框架 | `axum` + `tower-http` | | |
| 日志与追踪 | `tracing` + `tracing-subscriber` | 无 async 的小型库用 `log` | |
| 可观测性 | `opentelemetry` | | |
| 数据库 | `sqlx` | 需要完整 ORM 时用 `sea-orm` | |
| SQLite | `rusqlite` | 已用 `sqlx` 时沿用 | |
| gRPC | `tonic` + `prost` | | `grpcio` |
| Redis | `redis` | | |
| 日期时间 | `jiff` | 依赖库的接口要求时用 `chrono` 或 `time` | |
| UUID | `uuid` | | |
| 随机数 | `rand` | | |
| 配置 | `figment` | | |
| 延迟初始化 | `std::sync::LazyLock` / `OnceLock` | | `lazy_static`、`once_cell` |
| 缓存 | `moka` | | |
| 并发 Map | `dashmap` | 低竞争场景用 `Mutex<HashMap>` | |
| 重试 | `backon` | | `backoff` |
| Builder | `bon` | | |
| 校验 | 用类型构造函数校验 | 外部输入字段多时用 `garde` | |
| JSON Schema | `schemars` | | |
| 进度条 | `indicatif` | | |
| CLI 交互 | `dialoguer` | | |
| TUI | `ratatui` | | `tui` |
| 文件遍历 | `ignore` | | |
| 文件监听 | `notify` | | |
| 临时文件 | `tempfile` | | `tempdir` |
| TLS | `rustls` | 必须使用系统证书与策略时用 `native-tls` | |
| 密码哈希 | `argon2` | | |
| 敏感值 | `secrecy` | | |
| Python / Node 绑定 | `pyo3` / `napi` | | |
| 快照测试 | `insta` | | |
| 属性测试 | `proptest` | | |
| Mock | 手写 fake | 需要校验调用时用 `mockall`；HTTP 用 `wiremock` | |
| Benchmark | `criterion` | | |

# Swift

优先 Apple 平台框架与 `swiftlang`、`apple`、`swift-server`、Point-Free 维护的库。

| 场景 | 默认 | 何时换用 | 已过时 |
| --- | --- | --- | --- |
| CLI | `swift-argument-parser` | | |
| 子进程 | `swift-subprocess` | | `Foundation.Process` |
| 日志 | Apple app 用 `os.Logger`，服务端与 CLI 用 `swift-log` | | |
| 配置 | `swift-configuration` | | |
| JSON | `Codable` | | |
| YAML | `Yams` | | |
| HTTP 客户端 | `URLSession` | 服务端高并发用 `async-http-client` | |
| HTTP 服务 | `Hummingbird` 2 | 需要 ORM、认证等全套能力时用 `Vapor` | |
| 底层网络 | `swift-nio` | | |
| gRPC | `grpc-swift-2` | | `grpc-swift` v1 |
| Apple app 持久化 | `SwiftData` | 需要直接控制 SQL 或性能时用 `GRDB` | Core Data |
| SQLite | `GRDB` | | |
| PostgreSQL | `postgres-nio` | 用 Vapor 时用 `Fluent` | |
| Redis / Valkey | `valkey-swift` | 已用 `RediStack` 的项目沿用 | |
| 集合与算法 | `swift-collections`、`swift-algorithms` | | |
| 异步序列 | `swift-async-algorithms` | | |
| 加密 | `CryptoKit` | Linux 用 `swift-crypto` | |
| UI | `SwiftUI` + `Observation` | SwiftUI 未覆盖的能力用 AppKit / UIKit | `ObservableObject` |
| 图片加载 | `AsyncImage` | 需要缓存和预取时用 `Nuke` | |
| 依赖注入 | 构造函数手动注入 | 大型 app 用 `swift-dependencies` | |
| macOS 自动更新 | `Sparkle` | | |
| 快照测试 | `swift-snapshot-testing` | | |

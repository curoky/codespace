# Go

| 场景 | 默认 | 何时换用 | 已过时 |
| --- | --- | --- | --- |
| HTTP 服务 | `net/http` | 需要路由分组和中间件时用 `go-chi/chi`；需要由代码生成 OpenAPI 时用 `danielgtaylor/huma` | `gorilla/mux` |
| HTTP 客户端 | `net/http` | 需要自动重试时用 `hashicorp/go-retryablehttp` | |
| 重试 | `cenkalti/backoff` | | |
| CLI | `spf13/cobra` | 单层参数用 `flag` | |
| 终端界面 | `charmbracelet/lipgloss`、`huh` | 全屏 TUI 用 `charmbracelet/bubbletea` | `survey` |
| 进度条 | `schollz/progressbar` | 多条并发用 `charmbracelet/bubbles` 的 progress | `vbauerd/mpb` |
| 配置 | `caarlos0/env` | 多来源合并或热加载用 `spf13/viper` | |
| 日志 | `log/slog` | 确认是性能热点时用 `uber-go/zap` | |
| 错误 | `errors` + `%w` | | `pkg/errors` |
| 集合操作 | `slices`、`maps` | | `golang.org/x/exp/slices`、`maps` |
| JSON | `encoding/json/v2` | | `json-iterator` |
| YAML | `go.yaml.in/yaml` | 需要精确报错位置时用 `goccy/go-yaml` | `gopkg.in/yaml` |
| UUID | `uuid`（Go 1.27 标准库） | 项目仍需兼容更早的 Go 时用 `google/uuid` | |
| 校验 | 显式校验 | 字段多且规则重复时用 `go-playground/validator` | |
| SQL | `sqlc` | 需要完整 ORM 时用 `gorm` | `sqlx` |
| PostgreSQL 驱动 | `jackc/pgx` | | `lib/pq` |
| SQLite 驱动 | `modernc.org/sqlite`（无 cgo） | 写入性能是瓶颈时用 `mattn/go-sqlite3` | |
| 迁移 | `golang-migrate` | | |
| Redis | `redis/go-redis` | | |
| Kafka | `twmb/franz-go` | 已用 `segmentio/kafka-go` 的项目沿用 | |
| 任务队列 | `riverqueue/river`（PostgreSQL） | | |
| RPC | `connectrpc/connect-go` | 依赖完整 gRPC 特性或纯 gRPC 环境时用 `grpc-go` | |
| 并发 | `sync.WaitGroup`、`errgroup` | | |
| 限流 | `golang.org/x/time/rate` | | |
| 密码哈希 | `golang.org/x/crypto/argon2` | | |
| 依赖注入 | 构造函数手动注入 | | `google/wire` |
| 原子写文件 | `google/renameio` | | |
| 可观测性 | `opentelemetry-go` | | |
| 测试断言 | `testing` + `google/go-cmp` | 断言样板多时用 `testify/require` | `testify/suite` |
| Mock | 手写 fake | 接口大或需要校验调用时用 `uber-go/mock` | `golang/mock` |
| 并发与时间测试 | `testing/synctest` | | |
| 集成测试 | `testcontainers-go` | | |

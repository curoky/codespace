# Go 重构参考（详细·确定性）

> 写/改/重构/评审 Go,或起步(0→1)选型时加载。本文件是 Go 的完整规范:起步基线(§0)+「旧惯用法 → 现代惯用法」改写映射 + 风格/类型/错误/并发/测试/安全。冲突时以 `../SKILL.md` 的重构判据为准。工具链见 `../../upgrade-toolchain/SKILL.md`，库选型见 `../../choose-library/languages/go.md`。

## 0. 基线

- 标准库优先(`net/http`、`encoding/json/v2`、`log/slog`、`slices`/`maps`、`cmp`、`errors`、`context`、`time`),够用不引三方。
- 现代语法/标准库优先:泛型、`slices`/`maps`/`cmp`、`min`/`max` 内建、`for range n`、`errors.Is`/`As` + `fmt.Errorf("...: %w", err)`、`log/slog`;用 `go fix` modernizers 升级旧惯用法,可读性优先。

## 现代化改写映射（旧 → 新）

- `ioutil.ReadFile`/`ReadAll`/`WriteFile` → `os`/`io` 对应函数。
- 手写 min/max/包含/排序循环 → `min`/`max` 内建、`slices`、`maps`、`cmp`。
- `for i := 0; i < n; i++`（仅计数） → `for range n`。
- `golang.org/x/exp/slices`、`golang.org/x/exp/maps` → 标准库 `slices`/`maps`。
- `github.com/pkg/errors` 的 `Wrap`/`Cause` → `fmt.Errorf("...: %w", err)` + `errors.Is/As`。
- 手写 log 前缀/字段拼接 → `log/slog` 结构化键值。
- 用 `go fix` modernizers 批量升级旧惯用法后人工复核。

## 1. 风格与模块

- 标识符用 `MixedCaps`/`mixedCaps`；导出靠首字母大小写；包名短小写，避免 `util`/`common`；缩写统一如 `HTTPServer`、`userID`。
- 布尔用 `is`/`has` 前缀；魔法值提取为 `const` 块和 `iota`。
- 函数超过一屏、出现阶段性注释、或名称需用 `and` 描述时拆分。
- 参数超过 3 个用 config struct 或 functional options；避免布尔陷阱参数。
- 公共 API 靠导出控制；`internal/` 限制可见性。
- 在使用方定义小接口，由实现方隐式满足，外部注入实现；尽早分层避免循环依赖。

## 2. 类型、错误、资源

- 避免空 `interface{}`/`any`；仅在边界且无法静态描述时局部使用并注明原因。
- 外部输入显式校验后转为内部类型；字段多且规则重复时用 `go-playground/validator`。
- 非法状态用具名类型、`const`/`iota` 枚举、小接口约束。
- 可能缺失用 `(T, bool)`、`(T, error)` 或指针表达；注意 nil 解引用。
- 可预期失败以最后一个返回值 `error` 表达；定义哨兵错误或自定义 error 类型；`panic` 只用于不可恢复错误。
- 禁止忽略 `error`；`_ = fn()` 必须有理由并注明；禁止空 `if err != nil {}`。
- 包装错误用 `%w`，判别用 `errors.Is/As`；资源释放用 `defer`。

## 3. 并发

- goroutine 必须有退出条件；不留泄漏 goroutine。
- 独立任务用 `errgroup`；批量并发用带缓冲 channel 信号量或 `errgroup.SetLimit`。
- `context.Context` 贯穿调用链，用 `WithCancel`/`WithTimeout` 支持取消与超时。
- goroutine 内 panic 要 recover 并上报。
- 共享状态优先通过 channel 协调；必要时用 `sync.Mutex`；用 `go test -race` 检测竞态。
- 性能确认用 `go test -bench` 和 `pprof`；需要时预分配切片、复用对象。

## 4. 注释与测试

- 注释写意图、约束、权衡、坑；不复述代码。导出标识符用 doc 注释，紧贴声明并以标识符名开头。
- 改代码同步改注释；删死代码；`TODO`/`FIXME`/`HACK` 附负责人或 issue。
- 测试用标准库 `testing`，表驱动 + `t.Run`。
- 测公共行为和边界，不测私有实现；外部依赖用接口 + 手写 fake，接口大或需要校验调用时用 `uber-go/mock`。
- 可并行测试用 `t.Parallel()`；CI 跑 `-race`；修 bug 先写复现用例。

## 5. 安全与日志

- HTML 输出用 `html/template`，不用 `text/template`。
- SQL 用占位符参数 + `sqlc`；禁止拼接 SQL。
- 子进程用 `exec.Command(name, args...)`，不经 shell。
- 密码用 `argon2`；随机数用 `crypto/rand`，不用 `math/rand`。
- 日志用标准库 `log/slog` 结构化输出；`fmt.Println` 只作临时调试，提交前清理。
- 级别：`debug`/`info`/`warn`/`error`；生产默认 `info`。日志字段用 `slog` 键值属性。
- 热路径避免高频 `info`；错误日志带原始错误；禁止记录口令、令牌、隐私数据。

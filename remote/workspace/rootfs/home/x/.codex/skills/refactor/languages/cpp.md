# C++ 重构参考（详细·确定性）

> 写/改/重构/评审 C++,或起步(0→1)选型时加载。本文件是 C++ 的完整规范:起步基线(§0)+「旧惯用法 → 现代惯用法」改写映射 + 风格/类型/错误/并发/测试/安全。冲突时以 `../SKILL.md` 的重构判据为准。工具链见 `../../upgrade-toolchain/SKILL.md`，库选型见 `../../choose-library/languages/cpp.md`。

## 0. 基线

- **标准**:新项目基线 C++23(C++20 仅用于明确的存量兼容目标);`.bazelrc` 固定 `build --cxxopt=-std=c++23` 或 per-target `copts`。
- 优先 RAII、值语义、移动语义,避免手动资源管理;标准库够用时不引三方,新依赖只引用到的子库。

## 现代化改写映射（旧 → 新）

- 裸 `new`/`delete`、owning 裸指针 → `std::unique_ptr`/`std::shared_ptr`、RAII。
- C 风格强转 `(T)x` → `static_cast`/`reinterpret_cast`/`const_cast`。
- 裸数组 + 长度参数 → `std::span`；C 字符串 → `std::string_view`。
- `strcpy`/`sprintf`/`gets` → 边界安全 API、`fmt::format`。
- `printf`/`std::cout` 格式化 → `fmt::format`/`fmt::print`。
- 输出参数 + 错误码 int 返回 → `std::expected<T, E>`（C++23）/`tl::expected`（C++20）。
- 可能为空的指针返回 → `std::optional<T>`。
- 手写 typedef 枚举/宏常量 → `enum class`、`constexpr`。
- 裸 `std::thread` 忘记 join → `std::jthread`。
- `std::rand` → `libsodium`/OS CSPRNG；`system()` → `posix_spawn`/参数数组。

## 1. 风格与模块

- 类型/类 `PascalCase`；函数/变量跟随既有项目（常见 `snake_case` 或 `camelCase`）；常量/`enum class` 枚举值 `PascalCase` 或 `kCamelCase`；宏 `UPPER_SNAKE_CASE`；成员变量统一后缀/前缀；命名空间小写。
- 布尔用 `is`/`has` 前缀；魔法值提取为 `constexpr` 或 `enum class`。
- 函数超过一屏、出现阶段性注释、或名称需用 `and` 描述时拆分。
- 参数超过 3 个用 config struct + 聚合初始化；只读入参用 `const&`/`std::string_view`/`std::span`，转移所有权用值 + `std::move`；避免布尔陷阱参数。
- 头文件只暴露公共声明；实现细节放 `.cpp`、`detail` 或匿名命名空间；类成员默认 `private`；接口优先 C++20 modules 的 `export`。
- 依赖倒置用抽象基类/纯虚接口，或模板 + Concepts；由外部注入实现。

## 2. 类型、错误、资源

- 避免 `void*`、无约束模板、`std::any`；用具体类型、`std::variant`、Concepts。
- 外部输入显式校验后转强类型领域对象；缓冲区/索引做边界检查。
- 非法状态用 `enum class`、`std::variant` + `std::visit`、强类型包装裸标量。
- 可能缺失用 `std::optional<T>`；必然存在用引用或 `gsl::not_null`。
- 可预期失败用 `std::expected<T, E>`；C++20 用 `tl::expected`；真正不可恢复才 `throw`。
- 捕获具体异常并按 `const&`；不 `catch(...)` 后吞掉；析构函数 `noexcept` 且不抛。
- 重抛保因由：`std::nested_exception`/`std::throw_with_nested` 或 error 类型字段。
- 资源全部由 RAII 管理；优先标准容器、`std::unique_ptr`、`std::shared_ptr`；遵循 Rule of Zero；锁用 `std::lock_guard`/`std::scoped_lock`。

## 3. 并发

- 用 `std::jthread`、线程池、`std::async`/`std::future`；复杂异步用协程或 Asio；避免裸 `std::thread` 后忘记 join/detach。
- 批量任务提交后汇聚 `future`，或用 `std::execution::par`；并发度用固定线程池或 `std::counting_semaphore`。
- `future` 必须取结果以传播异常；线程函数内捕获并上报异常。
- 用 `std::stop_token`/`std::stop_source` 协作式取消。
- 共享状态用 `std::mutex` + `std::scoped_lock` 或 `std::atomic`；用 TSan/ASan 检测。
- 性能确认用 `google/benchmark`、`perf`、`valgrind --tool=callgrind`、编译器优化报告；需要时 `reserve()`、移动语义、视图传参、关注缓存局部性。

## 4. 注释与测试

- 注释写意图、约束、权衡、坑；不复述代码。公共头文件用 Doxygen 风格注释，说明前置/后置条件和所有权语义。
- 改代码同步改注释；删死代码；`TODO`/`FIXME`/`HACK` 附负责人或 issue。
- 用 `GENERATE`/`SECTION` 覆盖多组用例。
- 测公共行为和边界，不测私有实现；mock 用 `trompeloeil` 或接口/模板 fake。
- 测试在 ASan/UBSan/TSan 下运行；修 bug 先写复现用例。

## 5. 安全与日志

- SQL 用 prepared statement 绑定参数；禁止拼接 SQL。
- 子进程用 `posix_spawn` 或参数数组；禁止 `system()`。
- 随机数用 `libsodium` 或操作系统 CSPRNG；不用 `std::rand`。
- 内存安全：用边界安全容器、`std::span`、`at()`；避免裸指针运算和 `strcpy`/`sprintf`/`gets`；CI 跑 ASan/UBSan 与 `clang-tidy` 的 `cppcoreguidelines`/`bugprone`。
- 日志用 `spdlog`（基于 `fmt`）；`std::cout` 只作临时调试，提交前清理。
- 级别：`debug`/`info`/`warn`/`error`；生产默认 `info`。日志带请求 ID、用户 ID、模块名等字段。
- 热路径避免高频 `info`；错误日志带因由；禁止记录口令、令牌、隐私数据。

# C++

新依赖须支持 C++23，并能通过项目现有的构建系统引入；Boost、Abseil、Folly 只引用到的子库。

| 场景 | 默认 | 何时换用 | 已过时 |
| --- | --- | --- | --- |
| 格式化与输出 | `fmt` | 所有目标平台的标准库都支持时用 `std::format` / `std::print` | |
| 日志 | `spdlog` | | `glog` |
| CLI | `CLI11` | | |
| JSON | `nlohmann/json` | 结构已知且是瓶颈时用 `glaze`；只解析大文件用 `simdjson` | `rapidjson` |
| TOML / YAML | `toml++` / `yaml-cpp` | | |
| 错误结果 | `std::expected` | C++20 项目用 `tl::expected` | `int` 返回值加输出参数 |
| HTTP 客户端 | `cpr` | 需要完整控制时直接用 `libcurl` | `cpprestsdk` |
| HTTP 服务 | `Drogon` | 内嵌的小型服务用 `cpp-httplib` | |
| 异步 I/O 与协程 | `Boost.Asio` | | `cppcoro` |
| 并行计算 | `oneTBB` | | |
| RPC | `grpc` | 既有 Thrift 生态用 `fbthrift` | |
| SQLite | `SQLiteCpp` | 需要由 struct 映射表时用 `sqlite_orm` | |
| PostgreSQL | `libpqxx` | | |
| 哈希容器 | `std::unordered_map` | 是瓶颈时用 `absl::flat_hash_map`；不想引入 Abseil 用 `unordered_dense` | |
| 标准库补充 | `abseil` | 高并发服务确需其能力时用 `folly`，网络层配 `wangle` | |
| 内存分配器 | 系统默认 | 压测证明有收益时用 `mimalloc` | |
| 加密 | `libsodium` | TLS、X.509 用 `OpenSSL` | |
| 线性代数 | `Eigen` | | |
| Mock | 手写 fake | 用 Catch2 时用 `trompeloeil`，用 GoogleTest 时用 GoogleMock | |
| Benchmark | `google/benchmark` | | |

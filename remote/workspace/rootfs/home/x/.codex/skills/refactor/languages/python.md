# Python 重构参考（详细·确定性）

> 写/改/重构/评审 Python,或起步(0→1)选型时加载。本文件是 Python 的完整规范:起步基线(§0)+「旧惯用法 → 现代惯用法」改写映射 + 风格/类型/错误/并发/测试/安全。冲突时以 `../SKILL.md` 的重构判据为准。工具链见 `../../upgrade-toolchain/SKILL.md`，库选型见 `../../choose-library/languages/python.md`。

## 0. 基线

- 标准库优先(`pathlib`、`zoneinfo`、`subprocess`、`logging`、`secrets`、`json`、`asyncio`),够用不引三方。

## 现代化改写映射（旧 → 新）

- `typing.List`/`Dict`/`Optional`/`Union` → `list`/`dict`/`X | None`/`X | Y`。
- `os.path.join`/`os.path.exists` → `pathlib.Path`。
- `%`/`.format()` 字符串拼接 → f-string。
- 长 `if/elif` 类型分派 → `match`/`case`。
- 裸 `except:`/`except Exception` 吞错 → 捕获具体异常；`raise X from e`。
- 可变默认参数（`def f(x=[])`） → `None` 哨兵 + 函数内初始化。
- `random` 令牌用途 → `secrets`；手写 SQL 拼接 → 参数化/`sqlalchemy`。
- `print` 日志 → `loguru`（应用）/`logging`（库）。
- 手写校验/`__init__` 样板 → `pydantic` 模型。

## 1. 风格与模块

- 命名：变量/函数/模块 `snake_case`，类 `PascalCase`，常量 `UPPER_SNAKE_CASE`；布尔用 `is`/`has` 前缀。
- 魔法值提取为有名常量或 `Enum`。
- 函数超过一屏、出现阶段性注释、或名称需用 `and` 描述时拆分。
- 参数超过 3 个用关键字参数加 `pydantic` 模型；轻量无校验场景可用 `dataclass`；避免布尔陷阱参数。
- 公共 API 用 `__all__` 或下划线前缀标记私有。
- 高层逻辑依赖 `Protocol`/ABC 并由外部注入实现；避免循环依赖。

## 2. 类型、错误、资源

- 裸 `Any` 禁止；用具体类型、`Protocol` 或泛型。
- API 响应、用户输入、配置、环境变量等边界用 `pydantic` 校验。
- `pydantic` 模型默认 `model_config = ConfigDict(extra="forbid")`；确需透传额外字段时注明原因。
- 互斥状态用 `Literal` + `match`；可能缺失写成 `T | None`。
- 可预期失败用返回值表达，不用异常做控制流；不引入 `Result`/`Either` 三方库。
- 结果形态：结构化 `pydantic`/`dataclass`（如 `ok`/`code`/`error`/`value`）、`T | None`、或 `(value, error)`。
- 异常只表示不可恢复/意外错误；捕获具体异常；边界统一转换为返回值形态。
- 重抛用 `raise X from e`；资源释放用 `with`。

## 3. 异步与并发

- 统一 `asyncio`；异步代码中不调用阻塞 I/O。
- IO 密集用 `asyncio`/线程；CPU 密集默认 `ProcessPoolExecutor`，解释器隔离适用时用 `InterpreterPoolExecutor`。free-threaded CPython 仅在依赖兼容且 benchmark 证明有收益时采用。
- 独立任务用 `asyncio.gather` 或 `TaskGroup`；批量并发用 `asyncio.Semaphore`。
- Task 失败必须被处理；长任务用 `asyncio.timeout` 和取消。
- 大批量数值/表格计算优先 `numpy`/`polars` 向量化。

## 4. 注释与测试

- 注释写意图、约束、权衡、坑；不复述代码。公共 API 用 docstring，配合类型注解，不重复类型。
- 改代码同步改注释；删被注释掉的死代码；`TODO`/`FIXME`/`HACK` 附负责人或 issue。
- 测公共行为和边界，不测私有实现；外部依赖 mock/stub/fake，时间用可注入时钟。
- 修 bug 先写复现用例；覆盖率是参考，不是目标。

## 5. 安全与日志

- 外部输入先用 `pydantic`/validator 校验，按输出上下文转义。
- SQL 用参数化或 `sqlalchemy`；子进程用 `subprocess` 参数列表；禁止 `shell=True`。
- 密码用 `argon2`/`bcrypt`；随机数/令牌用 `secrets`，不用 `random`。
- 应用/脚本日志用 `loguru`；被 import 的库用标准 `logging`。
- `print` 只作临时调试，提交前清理。级别：`debug`/`info`/`warn`/`error`；生产默认 `info`。
- 日志带请求 ID、用户 ID、模块名等字段；热路径避免高频 `info`；错误日志带原始错误/堆栈；禁止记录口令、令牌、隐私数据。

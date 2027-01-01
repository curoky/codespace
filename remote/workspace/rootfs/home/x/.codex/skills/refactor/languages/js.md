# JavaScript / TypeScript 重构参考（详细·确定性）

> 写/改/重构/评审 JS/TS,或起步(0→1)选型时加载。本文件是 JS/TS 的完整规范:起步基线(§0)+「旧惯用法 → 现代惯用法」改写映射 + 风格/类型/错误/异步/测试/安全。冲突时以 `../SKILL.md` 的重构判据为准。工具链见 `../../upgrade-toolchain/SKILL.md`，库选型见 `../../choose-library/languages/js.md`。

## 0. 基线

- **编译选项**:`strict: true`、ESM(`package.json` 写 `"type": "module"`)。建议开 `noUncheckedIndexedAccess`,`target` 取当前稳定 ES 版本、`module: esnext`。
- 新文件用 `.ts`/`.tsx`;模块统一 ESM(`import`/`export`)。
- 平台能力够用时不引库(内置 `fetch`、`crypto.randomUUID()`、`--env-file`)。

## 现代化改写映射（旧 → 新）

- `var` → `const`/`let`。
- `require`/`module.exports` → ESM `import`/`export`。
- `==`/`!=` → `===`/`!==`。
- `enum` → `as const` 联合类型。
- `namespace` → ESM 模块。
- 手写 `try/catch` 控制流 → `neverthrow` 的 `Result`（希望错误进类型系统时）。
- 回调/裸 `.then` 链 → `async`/`await`。
- `Math.random` 密码学用途 → `node:crypto`。
- default export → 具名导出。

## 1. 风格与模块

- 命名：变量/函数 `camelCase`，类型/类 `PascalCase`，常量 `UPPER_SNAKE_CASE`，文件 `kebab-case`；布尔用 `is`/`has` 前缀。
- 魔法值提取为有名常量或 `as const` 联合类型。
- 函数超过一屏、出现阶段性注释、或名称需用 `and` 描述时拆分。
- 参数超过 3 个用 options 对象；避免布尔陷阱参数，改用枚举或拆函数。
- 公共 API 用具名导出，避免 default export；只暴露必要接口。
- 高层逻辑依赖 `interface` 并由外部注入实现；避免深处直接 `new` 具体依赖和循环依赖。

## 2. 类型、错误、资源

- 禁止 `any`；外部未知值用 `unknown` 加类型收窄。
- API 响应、用户输入、配置、环境变量等边界用 `zod` 校验后进入内部类型。
- 互斥状态用 discriminated union；可能缺失写成 `T | undefined` 并就近处理。
- 可预期失败（找不到、校验失败、外部调用失败）需要进入类型系统时用 `neverthrow` 的 `Result`，否则用 `try/catch` 并保留 `cause`；不可恢复异常才 `throw`。
- `catch` 必须恢复、转换、上报或带上下文重抛；禁止吞错或只 `console.log` 后继续。
- 重抛用 `new Error(message, { cause })`；资源释放用 `try/finally` 或 `using`/`await using`。

## 3. 异步与并发

- 统一 `async`/`await`；不混用回调和裸 `.then` 链。
- IO 密集用 Promise 并发；CPU 密集用 `worker_threads`，不阻塞事件循环。
- 独立任务用 `Promise.all`/`Promise.allSettled`；批量并发用 `p-limit`。
- Promise 拒绝必须被处理；长任务用 `AbortController`/`AbortSignal` 支持取消和超时。
- `useMemo`/`memo` 仅在 profiler 证明昂贵或引用稳定性影响下游渲染时使用。

## 4. 注释与测试

- 注释写意图、约束、权衡、坑；不复述代码。公共导出用 TSDoc。
- 改代码同步改注释；删被注释掉的死代码；`TODO`/`FIXME`/`HACK` 附负责人或 issue。
- 测公共行为和边界，不测私有实现；外部依赖 mock/stub，时间用可注入时钟。
- 修 bug 先写复现用例；覆盖率是参考，不是目标。

## 5. 安全与日志

- 外部输入先校验，按 HTML/SQL/Shell/URL 输出上下文转义。
- SQL 用参数化或 `drizzle-orm` 占位符；子进程用 `execa` 参数数组；不拼 SQL/命令行。
- 密码用 `argon2`/`bcrypt`；随机数用 `node:crypto`，不用 `Math.random`。
- 正式日志用 `pino` 结构化 JSON；`console.log` 只作临时调试，提交前清理。
- 级别：`debug`/`info`/`warn`/`error`；生产默认 `info`。日志带请求 ID、用户 ID、模块名等字段。
- 热路径避免高频 `info`；错误日志带原始错误/堆栈；禁止记录口令、令牌、隐私数据。

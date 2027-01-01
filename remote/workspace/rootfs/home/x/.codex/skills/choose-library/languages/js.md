# JS / TS

默认值以 Node.js 26 为准；浏览器代码按目标浏览器确认平台能力。

| 场景 | 默认 | 何时换用 | 已过时 |
| --- | --- | --- | --- |
| HTTP 客户端 | 内置 `fetch` | 需要自动重试、拦截和错误处理时用 `ofetch` | `request`、`node-fetch` |
| Schema 校验 | `zod` 4 | 前端 bundle 是硬约束时用 `valibot` | `yup` |
| 日期时间 | 内置 `Temporal` | 目标浏览器不支持时加 `temporal-polyfill`；只做格式化用 `date-fns` | `moment` |
| 工具函数 | 平台能力 | 确有多处需要时用 `es-toolkit` | `lodash` |
| 错误处理 | `try/catch` + `cause` | 需要把错误放进类型系统时用 `neverthrow`；项目整体采用时用 `effect` | |
| 模式匹配 | `switch` + `never` 穷尽检查 | 多字段组合匹配用 `ts-pattern` | |
| CLI 参数 | `commander` | 一两个参数用 `util.parseArgs` | |
| CLI 交互 | `@clack/prompts` | | |
| 终端颜色 | `util.styleText` | | |
| 环境变量 | `--env-file` + `zod` | | |
| 子进程 | `execa` | 单条简单命令用 `node:child_process` | |
| 文件匹配 | `fs.glob` | 需要兼容旧 Node.js 或复杂忽略规则时用 `tinyglobby` | `glob`、`fast-glob` |
| 路径 | `node:path` | 需要跨运行时统一分隔符时用 `pathe` | |
| ID | `crypto.randomUUID()` / `randomUUIDv7()` | 需要短 ID 时用 `nanoid` | |
| 密码哈希 | `crypto.argon2` | | |
| 日志 | `pino` | | |
| 并发限制 | `p-limit` | | |
| Web 框架 | `hono` | 依赖 Fastify 插件生态时用 `fastify` | `express` |
| 数据库 | `drizzle-orm` + `drizzle-kit` | 只要类型安全的 query builder 时用 `kysely` | |
| 任务队列 | `bullmq` | | `bull` |
| WebSocket | 服务端 `ws`，客户端用内置 `WebSocket` | 需要房间、重连和降级时用 `socket.io` | |
| 登录认证 | `better-auth` | | `lucia`、`passport` |
| React 框架 | `vite` + `@tanstack/react-router` | 需要 SSR / RSC 时用 `next` | `create-react-app` |
| React 组件 | `shadcn/ui`（Base UI） | 已用 Radix 的项目沿用 Radix | `@radix-ui/themes` |
| 样式 | `tailwindcss` 4 | | |
| 服务端状态 | `@tanstack/react-query` | | |
| 客户端状态 | `zustand` | 大型应用需要严格的事件流时用 `@reduxjs/toolkit` | `recoil` |
| 表单 | `react-hook-form` | | `formik` |
| 图表 | `recharts` | | |
| LLM 应用 | `ai` | 只用单一厂商时用其官方 SDK | |
| API mock | `msw` | | |
| E2E 测试 | `@playwright/test` | | |

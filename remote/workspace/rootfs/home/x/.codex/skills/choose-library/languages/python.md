# Python

| 场景 | 默认 | 何时换用 | 已过时 |
| --- | --- | --- | --- |
| CLI | `typer` | 一两个参数的脚本用 `argparse` | `docopt` |
| 数据模型与校验 | `pydantic` v2 | 无校验的内部结构用 `dataclass`；编解码是瓶颈时用 `msgspec` | |
| 配置 | `pydantic-settings` | | |
| HTTP 客户端 | `httpx2` | | `requests`、`httpx`、`aiohttp` |
| Web API | `fastapi` + `uvicorn` | 需要 HTTP/2 或压测证明有收益时用 `granian` | |
| 重试 | `tenacity` | | `retrying`、`backoff` |
| 日志 | 应用用 `loguru`，库用 `logging` | 以结构化字段为核心时用 `structlog` | |
| 终端输出 | `rich` | 全屏 TUI 用 `textual` | |
| CLI 交互 | `questionary` | | `InquirerPy` |
| 日期时间 | `datetime` + `zoneinfo` | 需要自然语言区间、时长运算时用 `pendulum` | `pytz` |
| ID | `uuid`（含 `uuid7`） | | |
| 数据库 | `sqlalchemy` 2 + `alembic` | 复用 FastAPI 模型时用 `sqlmodel`；单文件小工具直接用 `sqlite3` | |
| PostgreSQL 驱动 | `psycopg` 3 | 纯 async 且驱动是瓶颈时用 `asyncpg` | `psycopg2` |
| Redis | `redis` | | `aioredis` |
| 任务队列 | `celery` | 全 async 的中小项目用 `taskiq` | `arq` |
| DataFrame | `polars` | 依赖库只接受 pandas 时用 `pandas` | |
| 本地分析 SQL | `duckdb` | | |
| JSON | `json` | 序列化是瓶颈时用 `orjson` | |
| YAML | `PyYAML`（`safe_load`） | 需要保留注释回写时用 `ruamel.yaml` | |
| 模板 | `jinja2` | | |
| 缓存 | `functools.cache` / `lru_cache` | 需要 TTL 或容量策略时用 `cachetools` | |
| 异步 | `asyncio` | 编写需兼容 Trio 的库时用 `anyio` | |
| 密码哈希 | `argon2-cffi` | | `passlib` |
| 加密 | `cryptography` | | `pycrypto` |
| HTML 解析 | `beautifulsoup4` | 大批量解析用 `selectolax` | |
| 浏览器自动化 | `playwright` | | |
| HTTP mock | `pytest-httpx2` | 仍在用 `httpx` 的项目用 `respx` | |
| 属性测试 | `hypothesis` | | |

# Java

Spring Boot 项目优先使用其 BOM 管理的库与版本，不单独指定。

| 场景 | 默认 | 何时换用 | 已过时 |
| --- | --- | --- | --- |
| 应用框架 | `Spring Boot` 4 | 启动时间与内存是硬约束时用 `Quarkus`；极简 HTTP 服务用 `Javalin` | |
| 数据类 | `record` | JPA 实体等可变类用 `Lombok` | |
| 对象映射 | 手写 | 大量 DTO 转换用 `MapStruct` | `Dozer` |
| JSON | `Jackson` 3（`tools.jackson`） | 依赖仍要求 2.x 时用 `Jackson` 2 | `fastjson` |
| HTTP 客户端 | `java.net.http.HttpClient` | Spring 用 `RestClient`；需要拦截器和连接控制时用 `OkHttp` | |
| 日志 | `SLF4J` 2 + `Logback` | | Log4j 1.x |
| CLI | `picocli` | | |
| 日期时间 | `java.time` | | `Joda-Time` |
| 并发 | 虚拟线程 | 需要背压的流式处理用 `Reactor` | |
| 数据库访问 | `jOOQ` | 以实体关系和 CRUD 为主时用 Spring Data JPA；已用 `MyBatis` 的项目沿用 | |
| 连接池 | `HikariCP` | | |
| 迁移 | `Flyway` | 需要同时支持多种数据库时用 `Liquibase` | |
| Redis | `Lettuce` | 需要分布式锁等高层结构时用 `Redisson` | |
| 缓存 | `Caffeine` | | |
| 重试与熔断 | `Resilience4j` | | `Hystrix` |
| 工具函数 | JDK | 确有多处需要时用 `Guava` | |
| 空值标注 | `JSpecify` | | `javax.annotation.Nullable` |
| 依赖注入 | 构造函数手动注入，Spring 项目用 Spring | Android 用 `Dagger` / Hilt | |
| gRPC | `grpc-java` | | |
| 加密 | JCA | JCA 缺少算法时用 `Bouncy Castle` | |
| 可观测性 | `Micrometer` | 不用 Spring 时用 `opentelemetry-java` | |
| 测试断言 | `AssertJ` | | |
| Mock | `Mockito` | HTTP 用 `WireMock` | `PowerMock` |
| 异步测试 | `Awaitility` | | |
| 集成测试 | `Testcontainers` 2 | | |
| Benchmark | `JMH` | | |

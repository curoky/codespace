# java-tool

## Scope

隔离 Java CLI installer，只拥有布局、launcher 与 binding；Coursier 拥有解析/下载/cache。
入口与实现读 [main.go](main.go)、[install.go](install.go)、[fetch.go](fetch.go)。

## Key Contracts

- payload 可搬迁，固定 JDK binding 保留声明路径且必须可用；inherit-java 与显式 JDK
  互斥。Toolpack 用主 image JDK，临时安装/校验环境不进入 payload。
- 完整复制 resolver 排序的 JAR/classpath，不依赖运行期 cache；显式 URL 必须校验
  SHA-256，archive 拒绝路径逃逸、symbolic/hard link 和特殊 entry。
- tools root 解析真实路径；package/公开命令冲突即失败，不做 overwrite/upgrade/rollback/
  并发写入。准备失败保留旧安装，发布后 launcher 失败可能留下不完整安装。
- 不注册系统 JDK 或修改 profile；已安装发行包的运行副作用不属于安装期保障。

[payload_test.go](payload_test.go) 验证自有解包、checksum 和 classpath 数据保护；冲突、binding
与搬迁用原生 Coursier 和真实 payload 验证，不伪造 resolver。行为变化覆盖主 image、
Toolpack、macOS 的受影响路径，仅预装 artifact 变化验证所属 image。

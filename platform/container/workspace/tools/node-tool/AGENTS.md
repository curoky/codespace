# node-tool

## Scope

隔离 Node CLI installer，只拥有布局、命令发现与 binding；pnpm 拥有解析/registry/store。
参数与实现读 [main.go](main.go)/[install.go](install.go)，不管理 runtime 或 package catalog。

## Key Contracts

- environment 保留原始 package 名及 scoped 层级，命令从安装结果 `package.json#bin` 发现。
  payload 可搬迁，固定 Node binding 必须仍可用；CLI/子进程不随项目环境切换 runtime。
- pnpm 使用调用方环境，lifecycle scripts 按 package 显式授权；其副作用不限于安装根。
- package/公开命令冲突即失败，不做 overwrite/upgrade/rollback/并发写入。准备失败
  保留旧安装，environment 发布后 launcher 失败可能留下不完整安装。
- executable 自包含，不依赖外部模板、Python 或运行期 compiler；launcher 正确引用路径，
  不修改 profile/runtime。

[payload_test.go](payload_test.go) 验证发布冲突不覆盖已有数据；binding 和搬迁用原生 pnpm
与真实 payload 验证，不伪造安装器。行为变化覆盖受影响的
Workspace/macOS 预装与运行期入口。image 验证使用最终 target，不能用中间 stage 替代。

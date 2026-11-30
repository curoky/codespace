---
name: maintain-tool-config
description: 维护 Workspace/macOS/WSL 工具默认配置及分发，核实原生入口后去除重复环境声明；不负责软件安装、secret 或 Service 镜像。
---

# Maintain Tool Config

先读根与受影响平台的 `AGENTS.md`，从配置及其消费者定位修改，不维护工具映射总表。

## 修改

1. 核实声明版本的原生字段、发现路径、展开能力、项目合并与覆盖优先级，并追踪实际
   Shell、GUI、服务和维护入口；有疑点查官方资料或做一次隔离原生验证。
2. 普通持久默认值只由原生文件拥有：已有等价设置就删环境声明，缺少时先迁入文件。
   保留无等价入口、必要运行输入及声明旁明确要求的例外；不反向导出文件设置，
   不因 Home 装配时序保留兜底，不把用户文件存在当成等价证明。
3. s6/LaunchAgent 既有环境留在所属 definition，不迁入文件或配置生成脚本；不修改
   Service 镜像。凭据、本机状态和会话不作为受管默认值补齐。
4. Workspace/macOS 保持语义与相对布局一致，WSL 继承共享来源。macOS 原生 selector/
   include/source 优先直读最终来源；必要 Home 分发按 [平台约定](../../../platform/macos/AGENTS.md)。
   不整体重定向 XDG、AI home 或数据根，不增加 wrapper、生成器或兼容层。
5. 值与例外原因写在配置或直接消费者旁；删除旧分发时只清理确认仍指向旧来源的 link，
   不删除用户替换的文件或目录。

## 验证与应用

按根指南 review diff，明确优先级和行为变化；不增加第三方配置测试矩阵。原生消费语义
不确定时，在隔离 HOME、仓库外工作目录去掉相关环境/项目配置后验证实际值。

配置修改不隐含安装、登录、重启或部署。请求包含应用时，macOS 按
[manage-macos-environment](../manage-macos-environment/SKILL.md)，其他平台按所属指南。
报告区分声明变更、已应用内容与实际验证；未验证的 GUI/服务/WSL 入口如实说明。

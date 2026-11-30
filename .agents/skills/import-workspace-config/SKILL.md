---
name: import-workspace-config
description: 从当前 Workspace 容器盘点实际配置，与本仓库 rootfs、历史基线及消费者对照，筛选配置写回并挖掘新增纳管入口；用于系统配置回收，不用于环境体检、安装或部署。
---

# Import Workspace Config

将实际环境中有意保留的配置收敛到仓库声明，不把运行 filesystem 当作新的 rootfs 快照。
先读根与 [Workspace 指南](../../../platform/container/workspace/AGENTS.md)。本 skill 属于
项目维护流程，不分发到用户 Home、macOS 或镜像。

## Scope

- 用户仅要求分析或先挖掘时保持只读；明确要求写回或纳管时才修改仓库。写回不包含
  应用配置、安装、登录、服务启停、部署、提交或操作 Host。
- 记录当前工作树改动，保留用户编辑。检查当前容器的身份与权限，不把 Workspace 内
  rootless Podman 当作 Host 管理入口；无权限的路径标为未检查，不为盘点提权。
- 文件内容读取前先排除凭据和状态：私钥、token/auth、cookie、keyring、secret mount、
  登录 session、会话数据库、日志等只取必要存在性与权限信息。不运行 `csecret`，
  不完整输出环境、进程参数或 container inspect；混写文件只读取已确认安全的字段。

## Discovery

1. 从 Dockerfile、rootfs、构建脚本与 Home/s6 初始化入口追踪实际发布路径。用
   `git ls-files -z` 获取受管文件和 symlink，另核对用户新增的 rootfs 文件；不把 cache、
   编译产物或临时文件当作声明。实际环境和仓库分别记录来源，不能用当前配方补齐
   旧镜像预期。
2. 用 `findmnt`、`stat`、`readlink` 核对配置及其父目录的挂载、owner/mode 和链接目标。
   区分 image 文件、Host bind、持久数据挂载、Resource 与生成内容。比较 symlink
   本身，不无条件递归跟随；构建期权限调整不作为内容漂移直接写回。
3. 对已筛选的非敏感文件做内容比较，保留来源注释；JSON/TOML/YAML 等按需要检查语义
   差异。先区分用户修改、原生工具重写、启动初始化与版本差异，再决定是否保留。
4. 大量缺失、服务改名或布局变化时查 Git 历史，按旧路径与内容复核已部署配置基线。
   不把旧 s6 定义、installer 或默认值覆盖回新版声明；历史匹配只证明该配置的基线，
   不证明整个 OCI image 版本、软件功能或当前生效状态。无法确定的来源保留不确定性。
5. 从实际工具及消费者扩展检查用户配置根、Home dotfiles、AI 工具和 editor 配置入口，
   并补查相关系统配置目录。先做有界 metadata 盘点，再读候选文件；不全盘遍历 SDK、
   package store、cache、会话或挂载数据，不仅按扩展名判断配置。
6. 核实候选配置是否由发行版、package manager、installer 或现有脚本拥有。空目录、
   自动生成的完整默认清单和没有实际偏好的工具，不构成新增纳管需求。

## Selection

按来源、实际改动、最终 owner、候选目标与风险给出取舍：

- **Import**：有意保留、非敏感且可复现的实际配置改动。固定默认值虽由初始化脚本
  写入，也可以收敛到原生文件，但必须同步移除重复 owner 并核对其他平台的行为变化。
- **Manage**：尚未纳管的稳定偏好、alias 或必要配置入口；仅声明有意义的字段，不复制
  整份工具默认值。SSH host key 作为信任配置须核实来源与 fingerprint，不直接接收
  自动累积的 `known_hosts` 条目。
- **Keep**：仓库已有较新的有意声明、布局或修复，保留仓库版本，不因实际容器较旧回退。
- **Exclude**：凭据、运行状态、设备/项目 ID、迁移标记、重复 PATH 等安装器副作用、
  版本检查记录、缓存与第三方 payload。Host 挂载配置归其 owner，不写入 Workspace image。
- **Unknown**：来源、敏感性、消费语义或预期不明；说明缺少的证据，不能当作已确认
  可导入内容。有歧义的取舍请求用户确认，不阻止其他已明确且获授权的仓库修改。

## Write Back

配置字段、发现路径、覆盖优先级与跨平台分发按
[maintain-tool-config](../maintain-tool-config/SKILL.md) 核实，不在这里维护工具映射清单。

- 修改最终声明来源，保留必要注释并剔除状态。混写文件使用安全字段白名单提取，
  不先全量复制进工作树再删除凭据；一次性提取代码留在仓库外，不添加通用同步器。
- 新增文件必须同时确认原生消费者和分发入口。父目录被持久 bind 遮蔽时，单独添加
  rootfs 文件不会生效；优先用原生 policy/selector/include，确需分发时明确装配边界，
  不把整个数据 home 链接到仓库，不自动迁移或清理已有持久状态。
- Workspace 共享配置核对 macOS include/link/copy 与 WSL overlay；修改共享文件不能
  无意改变其他平台的默认身份、认证、GUI 或服务行为。平台专属值留在所属来源。
- 只验证本次变更：普通声明 review diff、目标引用和敏感信息边界；消费语义不确定才
  做隔离原生验证。artifact 与自有逻辑变化按所属指南验证，不为配置盘点运行整套
  安装、构建或真实数据操作，不新增配置快照或清单比对测试。

## Report

先报告可写回改动与纳管缺口，再说明保留、排除和未知项。附必要路径、证据、owner、
建议目标与分发影响，不输出凭据或长篇默认清单。区分仓库声明已修改、当前容器已应用
和原生消费已验证；列出权限、挂载及未检查边界，不把静态对照当作运行期验证。
